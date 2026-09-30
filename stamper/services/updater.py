"""Actualizaciones automáticas desde las Releases privadas de GitHub.

El token nunca se guarda en los ajustes ni se incluye en el ejecutable. En
macOS vive en el Llavero y solo se mantiene en memoria durante la petición. El
paquete descargado se acepta únicamente si coinciden su SHA-256, bundle ID,
versión, arquitectura y firma de código.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .. import APP_ID, APP_NAME
from . import paths

GITHUB_REPOSITORY = "Capoeira-do-code/firma-masiva-pdfs"
GITHUB_API = "https://api.github.com"
GITHUB_API_VERSION = "2026-03-10"
BUNDLE_IDENTIFIER = "local.firmamasiva.pdf"
TOKEN_ENV = "FIRMA_MASIVA_GITHUB_TOKEN"
KEYCHAIN_SERVICE = f"{BUNDLE_IDENTIFIER}.github-updater"
KEYCHAIN_ACCOUNT = GITHUB_REPOSITORY
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_CHECKSUM_BYTES = 32 * 1024


class UpdateError(RuntimeError):
    """Fallo esperado que se puede enseñar al usuario sin un traceback."""


class CredentialsError(UpdateError):
    """El token falta, ha caducado o no tiene acceso al repositorio."""


class PackageError(UpdateError):
    """La release no contiene un paquete válido para esta máquina."""


@dataclass(frozen=True, slots=True)
class ReleaseAsset:
    name: str
    api_url: str
    size: int = 0
    digest: str = ""


@dataclass(frozen=True, slots=True)
class UpdateInfo:
    version: str
    tag: str
    title: str
    notes: str
    page_url: str
    package: ReleaseAsset
    checksum: ReleaseAsset | None = None


@dataclass(frozen=True, slots=True)
class PreparedUpdate:
    info: UpdateInfo
    app_path: Path
    working_dir: Path


_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$", re.IGNORECASE)


def version_tuple(value: str) -> tuple[int, int, int]:
    """Convierte ``v1.2.3`` en una tupla comparable."""
    match = _VERSION_RE.fullmatch((value or "").strip())
    if match is None:
        raise ValueError(f"Versión no válida: {value!r}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def is_newer_version(candidate: str, current: str) -> bool:
    return version_tuple(candidate) > version_tuple(current)


def _normalise_architecture(value: str) -> str:
    name = (value or "").strip().lower()
    return {"aarch64": "arm64", "amd64": "x86_64"}.get(name, name)


class MacOSKeychain:
    """Guarda el token mediante Security.framework, nunca en argumentos CLI."""

    _NOT_FOUND = -25300

    def __init__(self, *, service: str = KEYCHAIN_SERVICE,
                 account: str = KEYCHAIN_ACCOUNT) -> None:
        self.service = service
        self.account = account
        self._security = None
        self._core_foundation = None

    @property
    def available(self) -> bool:
        return sys.platform == "darwin"

    def _load_frameworks(self):
        if not self.available:
            raise CredentialsError(
                "El almacenamiento seguro del token solo está disponible en macOS.")
        if self._security is not None:
            return self._security, self._core_foundation

        security = ctypes.CDLL(
            "/System/Library/Frameworks/Security.framework/Security")
        core = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        u32 = ctypes.c_uint32
        void_p = ctypes.c_void_p

        security.SecKeychainFindGenericPassword.argtypes = [
            void_p, u32, void_p, u32, void_p,
            ctypes.POINTER(u32), ctypes.POINTER(void_p), ctypes.POINTER(void_p),
        ]
        security.SecKeychainFindGenericPassword.restype = ctypes.c_int32
        security.SecKeychainAddGenericPassword.argtypes = [
            void_p, u32, void_p, u32, void_p, u32, void_p,
            ctypes.POINTER(void_p),
        ]
        security.SecKeychainAddGenericPassword.restype = ctypes.c_int32
        security.SecKeychainItemModifyAttributesAndData.argtypes = [
            void_p, void_p, u32, void_p,
        ]
        security.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32
        security.SecKeychainItemDelete.argtypes = [void_p]
        security.SecKeychainItemDelete.restype = ctypes.c_int32
        security.SecKeychainItemFreeContent.argtypes = [void_p, void_p]
        security.SecKeychainItemFreeContent.restype = ctypes.c_int32
        core.CFRelease.argtypes = [void_p]
        core.CFRelease.restype = None

        self._security = security
        self._core_foundation = core
        return security, core

    @staticmethod
    def _buffer(value: str) -> tuple[bytes, ctypes.Array]:
        raw = value.encode("utf-8")
        return raw, ctypes.create_string_buffer(raw)

    def _find(self) -> tuple[str | None, ctypes.c_void_p | None]:
        security, _ = self._load_frameworks()
        service, service_buffer = self._buffer(self.service)
        account, account_buffer = self._buffer(self.account)
        password_length = ctypes.c_uint32()
        password_data = ctypes.c_void_p()
        item = ctypes.c_void_p()
        status = security.SecKeychainFindGenericPassword(
            None,
            len(service), ctypes.cast(service_buffer, ctypes.c_void_p),
            len(account), ctypes.cast(account_buffer, ctypes.c_void_p),
            ctypes.byref(password_length), ctypes.byref(password_data),
            ctypes.byref(item),
        )
        if status == self._NOT_FOUND:
            return None, None
        if status != 0:
            raise CredentialsError(
                f"No se ha podido leer el token del Llavero (código {status}).")
        try:
            raw = ctypes.string_at(password_data, password_length.value)
            token = raw.decode("utf-8")
        finally:
            if password_data:
                security.SecKeychainItemFreeContent(None, password_data)
        return token, item

    def load(self) -> str | None:
        token, item = self._find()
        if item:
            _, core = self._load_frameworks()
            core.CFRelease(item)
        return token

    def save(self, token: str) -> None:
        cleaned = (token or "").strip()
        if not cleaned:
            raise CredentialsError("El token está vacío.")
        security, core = self._load_frameworks()
        existing, item = self._find()
        del existing
        raw, password_buffer = self._buffer(cleaned)
        password_pointer = ctypes.cast(password_buffer, ctypes.c_void_p)
        if item:
            try:
                status = security.SecKeychainItemModifyAttributesAndData(
                    item, None, len(raw), password_pointer)
            finally:
                core.CFRelease(item)
        else:
            service, service_buffer = self._buffer(self.service)
            account, account_buffer = self._buffer(self.account)
            status = security.SecKeychainAddGenericPassword(
                None,
                len(service), ctypes.cast(service_buffer, ctypes.c_void_p),
                len(account), ctypes.cast(account_buffer, ctypes.c_void_p),
                len(raw), password_pointer, None,
            )
        if status != 0:
            raise CredentialsError(
                f"No se ha podido guardar el token en el Llavero (código {status}).")

    def delete(self) -> bool:
        security, core = self._load_frameworks()
        token, item = self._find()
        del token
        if not item:
            return False
        try:
            status = security.SecKeychainItemDelete(item)
        finally:
            core.CFRelease(item)
        if status != 0:
            raise CredentialsError(
                f"No se ha podido eliminar el token del Llavero (código {status}).")
        return True


class UpdateCredentials:
    """Fuente del token: variable temporal para CI o Llavero para la app."""

    def __init__(self, keychain: MacOSKeychain | None = None) -> None:
        self.keychain = keychain or MacOSKeychain()

    @property
    def available(self) -> bool:
        return bool(os.environ.get(TOKEN_ENV, "").strip()) or self.keychain.available

    def load(self) -> str | None:
        environment = os.environ.get(TOKEN_ENV, "").strip()
        return environment or self.keychain.load()

    def has_token(self) -> bool:
        try:
            return bool(self.load())
        except CredentialsError:
            return False

    def save(self, token: str) -> None:
        self.keychain.save(token)

    def delete(self) -> bool:
        return self.keychain.delete()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """No reenvía el token fuera del host de la API de GitHub."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        old_host = urllib.parse.urlsplit(req.full_url).hostname
        new_host = urllib.parse.urlsplit(newurl).hostname
        if old_host != new_host:
            redirected.remove_header("Authorization")
        return redirected


class GitHubUpdater:
    """Consulta, descarga y prepara una actualización para macOS."""

    def __init__(self, current_version: str, *,
                 repository: str = GITHUB_REPOSITORY,
                 credentials: UpdateCredentials | None = None,
                 cache_root: Path | None = None,
                 platform_name: str | None = None,
                 machine: str | None = None,
                 opener=None) -> None:
        self.current_version = current_version
        self.repository = repository
        self.credentials = credentials or UpdateCredentials()
        self.cache_root = Path(cache_root) if cache_root else paths.cache_dir() / "updates"
        self.platform_name = platform_name or sys.platform
        self.machine = _normalise_architecture(machine or platform.machine())
        self._opener = opener or urllib.request.build_opener(_SafeRedirectHandler())

    @property
    def supported(self) -> bool:
        return self.platform_name == "darwin"

    def _request(self, url: str, token: str, *,
                 accept: str = "application/vnd.github+json", timeout: int = 30):
        request = urllib.request.Request(url, headers={
            "Accept": accept,
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": f"{APP_ID}/{self.current_version}",
        })
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 404):
                raise CredentialsError(
                    "GitHub ha rechazado el token o no permite acceder al repositorio.") from exc
            raise UpdateError(
                f"GitHub ha respondido con el error HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise UpdateError(
                "No se ha podido conectar con GitHub para buscar actualizaciones.") from exc

    @staticmethod
    def _read_limited(response, maximum: int) -> bytes:
        data = response.read(maximum + 1)
        if len(data) > maximum:
            raise UpdateError("La respuesta de GitHub es demasiado grande.")
        return data

    @staticmethod
    def _asset(raw: dict) -> ReleaseAsset | None:
        try:
            name = str(raw["name"])
            api_url = str(raw["url"])
            size = max(int(raw.get("size", 0) or 0), 0)
        except (KeyError, TypeError, ValueError):
            return None
        return ReleaseAsset(
            name=name,
            api_url=api_url,
            size=size,
            digest=str(raw.get("digest", "") or ""),
        )

    def _select_package(self, assets: list[ReleaseAsset],
                        version: str) -> ReleaseAsset | None:
        lower = {asset.name.lower(): asset for asset in assets}
        preferred = [
            f"firmamasivapdf-{version}-macos-{self.machine}.zip",
            f"firmamasivapdf-v{version}-macos-{self.machine}.zip",
            f"firmamasivapdf-{version}-macos-universal2.zip",
            f"firmamasivapdf-v{version}-macos-universal2.zip",
        ]
        for name in preferred:
            if name in lower:
                return lower[name]
        for asset in assets:
            name = asset.name.lower()
            if (name.endswith(".zip") and "firmamasivapdf" in name
                    and "macos" in name
                    and (self.machine in name or "universal2" in name)):
                return asset
        return None

    def check(self, token: str) -> UpdateInfo | None:
        """Devuelve la release más reciente solo si supera la versión actual."""
        if not self.supported:
            return None
        if not (token or "").strip():
            raise CredentialsError(
                "Falta el token de GitHub para buscar actualizaciones.")
        url = f"{GITHUB_API}/repos/{self.repository}/releases/latest"
        with self._request(url, token) as response:
            raw = self._read_limited(response, MAX_JSON_BYTES)
        try:
            release = json.loads(raw.decode("utf-8"))
            tag = str(release["tag_name"])
            version = tag.lstrip("vV")
            version_tuple(version)
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, ValueError) as exc:
            raise UpdateError("La última release de GitHub no tiene una versión válida.") from exc
        if not is_newer_version(version, self.current_version):
            return None

        assets = [asset for item in release.get("assets", [])
                  if isinstance(item, dict) and (asset := self._asset(item))]
        package = self._select_package(assets, version)
        if package is None:
            raise PackageError(
                f"La versión {version} no incluye un ZIP para macOS {self.machine}.")
        checksum = next(
            (asset for asset in assets
             if asset.name.lower() == f"{package.name.lower()}.sha256"), None)
        return UpdateInfo(
            version=version,
            tag=tag,
            title=str(release.get("name") or tag),
            notes=str(release.get("body") or ""),
            page_url=str(release.get("html_url") or ""),
            package=package,
            checksum=checksum,
        )

    def _download_bytes(self, asset: ReleaseAsset, token: str,
                        maximum: int) -> bytes:
        with self._request(asset.api_url, token,
                           accept="application/octet-stream", timeout=120) as response:
            return self._read_limited(response, maximum)

    def _expected_digest(self, info: UpdateInfo, token: str) -> str:
        digest = info.package.digest.strip().lower()
        if digest.startswith("sha256:"):
            value = digest.partition(":")[2]
        elif info.checksum is not None:
            raw = self._download_bytes(info.checksum, token, MAX_CHECKSUM_BYTES)
            value = raw.decode("ascii", errors="strict").strip().split()[0].lower()
        else:
            raise PackageError(
                "La release no incluye una huella SHA-256 para verificar la descarga.")
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise PackageError("La huella SHA-256 de la release no es válida.")
        return value

    def _download_package(self, info: UpdateInfo, token: str,
                          destination: Path, expected: str) -> None:
        partial = destination.with_suffix(destination.suffix + ".part")
        digest = hashlib.sha256()
        received = 0
        try:
            with self._request(info.package.api_url, token,
                               accept="application/octet-stream", timeout=300) as response:
                with partial.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        received += len(chunk)
                        digest.update(chunk)
                        handle.write(chunk)
            if info.package.size and received != info.package.size:
                raise PackageError(
                    "La descarga está incompleta: el tamaño no coincide con la release.")
            if digest.hexdigest().lower() != expected:
                raise PackageError(
                    "La descarga no supera la verificación SHA-256.")
            os.replace(partial, destination)
        finally:
            partial.unlink(missing_ok=True)

    @staticmethod
    def _validate_zip(package: Path) -> None:
        try:
            with zipfile.ZipFile(package) as archive:
                for item in archive.infolist():
                    path = PurePosixPath(item.filename)
                    if path.is_absolute() or ".." in path.parts:
                        raise PackageError(
                            "El paquete de actualización contiene una ruta no segura.")
        except zipfile.BadZipFile as exc:
            raise PackageError("El paquete descargado no es un ZIP válido.") from exc

    def _verify_app(self, app_path: Path, version: str) -> None:
        plist_path = app_path / "Contents" / "Info.plist"
        executable = app_path / "Contents" / "MacOS" / APP_ID
        try:
            with plist_path.open("rb") as handle:
                info = plistlib.load(handle)
        except (OSError, plistlib.InvalidFileException) as exc:
            raise PackageError("La actualización no contiene un Info.plist válido.") from exc
        if info.get("CFBundleIdentifier") != BUNDLE_IDENTIFIER:
            raise PackageError("El identificador de la aplicación descargada no coincide.")
        packaged_version = str(info.get("CFBundleShortVersionString") or "")
        if version_tuple(packaged_version) != version_tuple(version):
            raise PackageError("La versión interna de la aplicación no coincide con la release.")
        if not executable.is_file():
            raise PackageError("La actualización no contiene el ejecutable principal.")

        signature = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app_path)],
            capture_output=True, text=True)
        if signature.returncode != 0:
            raise PackageError("La firma de código de la actualización no es válida.")
        architecture = subprocess.run(
            ["/usr/bin/lipo", "-archs", str(executable)],
            capture_output=True, text=True)
        if (architecture.returncode != 0
                or self.machine not in architecture.stdout.split()):
            raise PackageError(
                f"La actualización no contiene la arquitectura {self.machine}.")

    def download_and_prepare(self, info: UpdateInfo, token: str) -> PreparedUpdate:
        if not self.supported:
            raise UpdateError("La instalación automática solo está disponible en macOS.")
        root = paths.ensure(self.cache_root)
        version_dir = Path(tempfile.mkdtemp(
            prefix=f"v{info.version}-", dir=str(root)))
        try:
            package = version_dir / info.package.name
            expected = self._expected_digest(info, token)
            self._download_package(info, token, package, expected)
            self._validate_zip(package)

            extracted = version_dir / "extraido"
            extracted.mkdir()
            result = subprocess.run(
                ["/usr/bin/ditto", "-x", "-k", "--norsrc", "--noextattr",
                 str(package), str(extracted)],
                capture_output=True, text=True)
            if result.returncode != 0:
                raise PackageError("macOS no ha podido extraer la actualización.")
            candidates = [path for path in extracted.rglob(f"{APP_NAME}.app")
                          if path.is_dir() and "__MACOSX" not in path.parts]
            if len(candidates) != 1:
                raise PackageError(
                    f"El paquete debe contener exactamente una aplicación {APP_NAME}.app.")
            self._verify_app(candidates[0], info.version)
            return PreparedUpdate(info=info, app_path=candidates[0],
                                  working_dir=version_dir)
        except Exception:
            # Una descarga incompleta nunca debe acumular cientos de MB en la
            # caché ni poder confundirse con una actualización preparada.
            shutil.rmtree(version_dir, ignore_errors=True)
            raise

    @staticmethod
    def current_bundle_path() -> Path | None:
        override = os.environ.get("FIRMA_MASIVA_APP_BUNDLE", "").strip()
        if override:
            return Path(override).resolve()
        if not getattr(sys, "frozen", False):
            return None
        executable = Path(sys.executable).resolve()
        return next((parent for parent in executable.parents
                     if parent.suffix.lower() == ".app"), None)

    def launch_installer(self, prepared: PreparedUpdate,
                         *, current_pid: int | None = None) -> Path:
        """Lanza el ayudante que reemplaza la app después de que ésta cierre."""
        target = self.current_bundle_path()
        if target is None:
            raise UpdateError(
                "La actualización está lista, pero solo se puede instalar desde el .app empaquetado.")
        target = target.resolve()
        if target.name != f"{APP_NAME}.app" or not target.is_dir():
            raise UpdateError("No se ha podido identificar la aplicación instalada.")
        if not os.access(target.parent, os.W_OK):
            raise UpdateError(
                f"No hay permiso para actualizar la aplicación en {target.parent}.")

        source = prepared.app_path.resolve()
        working = prepared.working_dir.resolve()
        cache = self.cache_root.resolve()
        try:
            source.relative_to(working)
        except ValueError as exc:
            raise UpdateError(
                "La actualización preparada no está dentro de la caché segura.") from exc
        if (working.parent != cache
                or not working.name.startswith(f"v{prepared.info.version}-")):
            raise UpdateError(
                "La carpeta temporal de la actualización no es válida.")
        self._verify_app(source, prepared.info.version)
        identifier = uuid.uuid4().hex[:10]
        staging = target.parent / f".{APP_NAME}.updating-{identifier}.app"
        backup = target.parent / f".{APP_NAME}.previous.app"
        helper = paths.ensure(self.cache_root) / f"install-{identifier}.sh"
        pid = int(current_pid if current_pid is not None else os.getpid())
        quote = shlex.quote
        helper.write_text(
            "#!/bin/sh\n"
            "set -eu\n"
            f"PID={pid}\n"
            f"SOURCE={quote(str(source))}\n"
            f"WORKING={quote(str(working))}\n"
            f"TARGET={quote(str(target))}\n"
            f"STAGING={quote(str(staging))}\n"
            f"BACKUP={quote(str(backup))}\n"
            "COUNT=0\n"
            "while /bin/kill -0 \"$PID\" 2>/dev/null; do\n"
            "  /bin/sleep 0.2\n"
            "  COUNT=$((COUNT + 1))\n"
            "  [ \"$COUNT\" -lt 300 ] || exit 20\n"
            "done\n"
            "/bin/rm -rf \"$STAGING\"\n"
            "/usr/bin/ditto --norsrc --noextattr \"$SOURCE\" \"$STAGING\"\n"
            "/usr/bin/codesign --verify --deep --strict \"$STAGING\"\n"
            "/bin/rm -rf \"$BACKUP\"\n"
            "/bin/mv \"$TARGET\" \"$BACKUP\"\n"
            "if /bin/mv \"$STAGING\" \"$TARGET\"; then\n"
            "  /usr/bin/touch \"$TARGET\"\n"
            "  /bin/rm -rf \"$WORKING\"\n"
            "  /usr/bin/open \"$TARGET\"\n"
            "  /bin/rm -f \"$0\"\n"
            "  exit 0\n"
            "fi\n"
            "/bin/mv \"$BACKUP\" \"$TARGET\"\n"
            "exit 21\n",
            encoding="utf-8")
        helper.chmod(0o700)
        subprocess.Popen(
            ["/bin/sh", str(helper)], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True)
        return helper
