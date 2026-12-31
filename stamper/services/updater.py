"""Releases públicas de GitHub. La app nunca solicita ni envía credenciales."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import re
import shlex
import shutil
import ssl
import subprocess
import tarfile
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import certifi

from .. import APP_ID, APP_NAME
from . import paths, portable_update

GITHUB_REPOSITORY = "Capoeira-do-code/firma-masiva-pdfs"
GITHUB_API = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
BUNDLE_IDENTIFIER = "local.firmamasiva.pdf"
RELEASES_URL = f"https://github.com/{GITHUB_REPOSITORY}/releases/latest"
MAX_PACKAGE_BYTES = 512 * 1024 * 1024
MAX_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_CHECKSUM_BYTES = 32 * 1024


class UpdateError(RuntimeError):
    """Fallo esperado que se puede enseñar al usuario sin un traceback."""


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


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if url.scheme != "https" or url.hostname not in {
                "api.github.com", "github.com", "release-assets.githubusercontent.com",
                "objects.githubusercontent.com", "github-releases.githubusercontent.com"}:
            raise PackageError("GitHub ha redirigido la descarga a un destino inesperado.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHubUpdater:
    """Busca la última versión estable y prepara el paquete de este equipo."""

    def __init__(self, current_version: str, *, repository: str = GITHUB_REPOSITORY,
                 cache_root: Path | None = None, platform_name: str | None = None,
                 machine: str | None = None, opener=None) -> None:
        self.current_version = current_version
        self.repository = repository
        self.cache_root = Path(cache_root) if cache_root else paths.cache_dir() / "updates"
        self.platform_name = platform_name or sys.platform
        self.machine = _normalise_architecture(machine or platform.machine())
        self._opener = opener

    @property
    def supported(self) -> bool:
        return self.platform_name in {"darwin", "win32", "linux"}

    @property
    def can_install(self) -> bool:
        target = self.current_bundle_path()
        return target is not None and os.access(target.parent, os.W_OK)

    def _request(self, url: str, *, accept: str = "application/vnd.github+json",
                 timeout: int = 12):
        if not url.startswith(GITHUB_API + "/"):
            raise PackageError("La descarga no procede de la API de GitHub.")
        if self._opener is None:
            # La compilación de escritorio debe funcionar sin un Python instalado.
            context = ssl.create_default_context(cafile=certifi.where())
            self._opener = urllib.request.build_opener(
                _GitHubRedirect(), urllib.request.HTTPSHandler(context=context))
        request = urllib.request.Request(url, headers={
            "Accept": accept,
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": f"{APP_ID}/{self.current_version}",
        })
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                raise UpdateError("GitHub ha limitado las consultas. Inténtalo más tarde.") from exc
            raise UpdateError(
                f"GitHub ha respondido con el error HTTP {exc.code}.") from exc
        except (urllib.error.URLError, OSError) as exc:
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
        system = {"darwin": "macos", "win32": "windows", "linux": "linux"}[self.platform_name]
        extension = "tar.gz" if system == "linux" else "zip"
        cpus = [self.machine]
        if system == "macos":
            cpus.append("universal2")
        for cpu in cpus:
            name = f"{APP_ID}-{version}-{system}-{cpu}.{extension}"
            for asset in assets:
                if asset.name == name:
                    return asset
        return None

    def check(self) -> UpdateInfo | None:
        """Las versiones antiguas, los borradores y las betas se ignoran."""
        if not self.supported:
            return None
        if self.platform_name != "darwin":
            portable_update.clean_installed(self.cache_root)
        url = f"{GITHUB_API}/repos/{self.repository}/releases/latest"
        try:
            with self._request(url) as response:
                raw = self._read_limited(response, MAX_JSON_BYTES)
        except UpdateError as exc:
            if getattr(exc.__cause__, "code", None) == 404:
                return None  # Repositorio sin una primera versión estable.
            raise
        try:
            release = json.loads(raw)
            if release.get("draft") or release.get("prerelease"):
                return None
            tag = release["tag_name"]
            if not re.fullmatch(r"v?[0-9]+[.][0-9]+[.][0-9]+", tag):
                raise ValueError
            version = tag.removeprefix("v")
            if not isinstance(release.get("assets"), list):
                raise ValueError
        except (AttributeError, TypeError, KeyError, ValueError) as exc:
            raise UpdateError("La última release de GitHub no tiene una versión válida.") from exc
        if not is_newer_version(version, self.current_version):
            return None

        assets = [asset for item in release.get("assets", [])
                  if isinstance(item, dict) and (asset := self._asset(item))]
        package = self._select_package(assets, version)
        if package is None:
            raise PackageError(
                f"La versión {version} no incluye un paquete para {self.platform_name} {self.machine}.")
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

    def _download_bytes(self, asset: ReleaseAsset,
                        maximum: int) -> bytes:
        with self._request(asset.api_url,
                           accept="application/octet-stream", timeout=20) as response:
            return self._read_limited(response, maximum)

    def _expected_digest(self, info: UpdateInfo) -> str:
        digest = info.package.digest.strip().lower()
        if digest.startswith("sha256:"):
            value = digest.partition(":")[2]
        elif info.checksum is not None:
            raw = self._download_bytes(info.checksum, MAX_CHECKSUM_BYTES)
            value = raw.decode("ascii", errors="replace").strip().partition(" ")[0].lower()
        else:
            raise PackageError(
                "La release no incluye una huella SHA-256 para verificar la descarga.")
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise PackageError("La huella SHA-256 de la release no es válida.")
        return value

    def _download_package(self, info: UpdateInfo,
                          destination: Path, expected: str) -> None:
        partial = destination.with_suffix(destination.suffix + ".part")
        digest = hashlib.sha256()
        received = 0
        try:
            with self._request(info.package.api_url,
                               accept="application/octet-stream", timeout=20) as response:
                with partial.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > min(info.package.size or MAX_PACKAGE_BYTES, MAX_PACKAGE_BYTES):
                            raise PackageError("La descarga supera el tamaño esperado.")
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
                if sum(i.file_size for i in archive.infolist()) > MAX_EXPANDED_BYTES:
                    raise PackageError("El contenido de la actualización es demasiado grande.")
                for item in archive.infolist():
                    path = PurePosixPath(item.filename.replace(chr(92), "/"))
                    if path.is_absolute() or ".." in path.parts or ":" in item.filename:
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

    def download_and_prepare(self, info: UpdateInfo) -> PreparedUpdate:
        if (not self.supported or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", info.version)
                or not is_newer_version(info.version, self.current_version)
                or not self._select_package([info.package], info.version)
                or info.package.size > MAX_PACKAGE_BYTES):
            raise PackageError("El paquete no corresponde a esta instalación.")
        root = paths.ensure(self.cache_root)
        version_dir = Path(tempfile.mkdtemp(
            prefix=f"v{info.version}-", dir=str(root)))
        try:
            package = version_dir / info.package.name
            expected = self._expected_digest(info)
            self._download_package(info, package, expected)

            extracted = version_dir / "extraido"
            extracted.mkdir()
            if self.platform_name == "linux":
                self._extract_linux(package, extracted)
            else:
                self._validate_zip(package)
            if self.platform_name != "darwin":
                if self.platform_name == "win32":
                    with zipfile.ZipFile(package) as archive:
                        archive.extractall(extracted)
                app = extracted / APP_ID
                if not portable_update.valid_app(app, info.version, self.platform_name):
                    raise PackageError("La aplicación descargada no coincide con la versión esperada.")
                package.unlink()
                return PreparedUpdate(info, app, version_dir)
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
    def _extract_linux(package: Path, destination: Path) -> None:
        try:
            with tarfile.open(package, "r:gz") as archive:
                total = 0
                for item in archive:
                    total += item.size
                    if total > MAX_EXPANDED_BYTES:
                        raise PackageError("El contenido de la actualización es demasiado grande.")
                    archive.extract(item, destination, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise PackageError("No se pudo extraer el paquete de Linux.") from exc

    def current_bundle_path(self) -> Path | None:
        if self.platform_name != "darwin":
            folder = Path(sys.executable).resolve().parent
            if (getattr(sys, "frozen", False)
                    and portable_update.valid_app(folder, self.current_version, self.platform_name)):
                return folder
            return None
        override = os.environ.get("FIRMA_MASIVA_APP_BUNDLE", "").strip()
        if override:
            return Path(override).resolve()
        if not getattr(sys, "frozen", False):
            return None
        executable = Path(sys.executable).resolve()
        return next((parent for parent in executable.parents
                     if parent.suffix.lower() == ".app"), None)

    def discard(self, prepared: PreparedUpdate) -> None:
        working = prepared.working_dir
        if (working.parent == self.cache_root and not working.is_symlink()
                and working.name.startswith(f"v{prepared.info.version}-")):
            shutil.rmtree(working, ignore_errors=True)

    def launch_installer(self, prepared: PreparedUpdate,
                         *, current_pid: int | None = None) -> Path:
        """Lanza el ayudante que reemplaza la app después de que ésta cierre."""
        target = self.current_bundle_path()
        if target is None:
            raise UpdateError(
                "La actualización está lista, pero solo se puede instalar desde el .app empaquetado.")
        target = target.resolve()
        if self.platform_name == "darwin" and (target.name != f"{APP_NAME}.app" or not target.is_dir()):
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
        if self.platform_name != "darwin":
            if source != working / "extraido" / APP_ID:
                raise PackageError("La carpeta de actualización no es válida.")
            try:
                return portable_update.launch(target, source, self.current_version,
                                              prepared.info.version, self.platform_name)
            except (OSError, ValueError) as exc:
                raise UpdateError("No se pudo iniciar el instalador.") from exc
        # La copia de macOS se comprueba de nuevo en el ayudante, fuera del hilo de Qt.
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
