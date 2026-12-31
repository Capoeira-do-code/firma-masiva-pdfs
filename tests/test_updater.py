"""Tests del canal de actualización público para macOS, Windows y Linux."""

from __future__ import annotations

import hashlib
import io
import json
import os
import plistlib
import stat
import zipfile
from types import SimpleNamespace

import pytest

from stamper import APP_ID, APP_NAME
from stamper.services import updater as updater_module
from stamper.services.updater import (
    BUNDLE_IDENTIFIER,
    GitHubUpdater,
    PackageError,
    PreparedUpdate,
    ReleaseAsset,
    UpdateError,
    UpdateInfo,
    is_newer_version,
    version_tuple,
)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class FakeOpener:
    def __init__(self, responses: dict[str, bytes]) -> None:
        self.responses = responses
        self.requests = []

    def open(self, request, timeout=0):
        del timeout
        self.requests.append(request)
        return FakeResponse(self.responses[request.full_url])


def release_info(*, version: str = "1.2.0", digest: str = "") -> UpdateInfo:
    package = ReleaseAsset(
        f"FirmaMasivaPDF-{version}-macos-arm64.zip",
        "https://api.github.com/assets/package",
        digest=digest,
    )
    return UpdateInfo(
        version, f"v{version}", f"Versión {version}", "Notas", "", package)


@pytest.mark.parametrize(
    ("candidate", "current", "expected"),
    [("v1.2.0", "1.1.9", True),
     ("1.2.0", "1.2.0", False),
     ("1.2.0-beta.1", "1.1.9", True),
     ("1.0.9", "1.1.0", False)],
)
def test_version_comparison(candidate, current, expected):
    assert is_newer_version(candidate, current) is expected
    assert version_tuple(candidate)[:2] == tuple(
        int(part) for part in candidate.lstrip("v").split("-")[0].split(".")[:2])


def test_invalid_version_is_rejected():
    with pytest.raises(ValueError):
        version_tuple("release-final")


def test_check_selects_the_native_public_release_asset():
    digest = "a" * 64
    payload = {
        "tag_name": "v1.2.0",
        "name": "Firma Masiva 1.2.0",
        "body": "Cambios",
        "html_url": "https://github.com/example/releases/v1.2.0",
        "assets": [
            {"name": "FirmaMasivaPDF-1.2.0-macos-x86_64.zip",
             "url": "https://api.github.com/assets/intel", "size": 10},
            {"name": "FirmaMasivaPDF-1.2.0-macos-arm64.zip",
             "url": "https://api.github.com/assets/arm", "size": 20,
             "digest": f"sha256:{digest}"},
        ],
    }
    latest = "https://api.github.com/repos/acme/public/releases/latest"
    opener = FakeOpener({latest: json.dumps(payload).encode()})
    updater = GitHubUpdater(
        "1.1.0", repository="acme/public", platform_name="darwin",
        machine="arm64", opener=opener)

    info = updater.check()

    assert info is not None
    assert info.version == "1.2.0"
    assert info.package.api_url.endswith("/arm")
    assert opener.requests[0].get_header("Authorization") is None
    assert opener.requests[0].get_header("Accept") == "application/vnd.github+json"


def test_check_does_not_offer_the_installed_version():
    latest = "https://api.github.com/repos/acme/public/releases/latest"
    payload = {"tag_name": "v1.1.0", "assets": []}
    updater = GitHubUpdater(
        "1.1.0", repository="acme/public", platform_name="darwin",
        machine="arm64",
        opener=FakeOpener({latest: json.dumps(payload).encode()}))
    assert updater.check() is None


@pytest.mark.parametrize("flag", ["draft", "prerelease"])
def test_check_ignores_unpublished_releases(flag, tmp_path):
    payload = {"tag_name": "v2.0.0", flag: True}
    opener = FakeOpener({"https://api.github.com/repos/acme/public/releases/latest":
                         json.dumps(payload).encode()})
    updater = GitHubUpdater("1.0.0", repository="acme/public", cache_root=tmp_path,
                            opener=opener)
    assert updater.check() is None


def test_expected_digest_accepts_github_digest_and_companion_file():
    digest = "b" * 64
    updater = GitHubUpdater("1.0.0", platform_name="darwin")
    assert updater._expected_digest(
        release_info(digest=f"sha256:{digest}")) == digest

    info = release_info()
    checksum = ReleaseAsset(
        f"{info.package.name}.sha256", "https://api.github.com/assets/checksum")
    info = UpdateInfo(
        info.version, info.tag, info.title, info.notes, info.page_url,
        info.package, checksum)
    updater._download_bytes = lambda *_args: f"{digest}  file.zip\n".encode()
    assert updater._expected_digest(info) == digest


def test_download_rejects_a_wrong_checksum_and_removes_partial(tmp_path):
    content = b"not-the-package"
    info = release_info()
    info = UpdateInfo(
        info.version, info.tag, info.title, info.notes, info.page_url,
        ReleaseAsset(info.package.name, info.package.api_url, len(content)))
    updater = GitHubUpdater(
        "1.0.0", platform_name="darwin",
        opener=FakeOpener({info.package.api_url: content}))
    destination = tmp_path / info.package.name

    with pytest.raises(PackageError, match="SHA-256"):
        updater._download_package(info, destination, "0" * 64)

    assert not destination.exists()
    assert not destination.with_suffix(".zip.part").exists()


def test_download_writes_a_verified_package(tmp_path):
    content = b"verified-package"
    info = release_info()
    info = UpdateInfo(
        info.version, info.tag, info.title, info.notes, info.page_url,
        ReleaseAsset(info.package.name, info.package.api_url, len(content)))
    updater = GitHubUpdater(
        "1.0.0", platform_name="darwin",
        opener=FakeOpener({info.package.api_url: content}))
    destination = tmp_path / info.package.name

    updater._download_package(
        info, destination, hashlib.sha256(content).hexdigest())

    assert destination.read_bytes() == content


def test_zip_path_traversal_is_rejected(tmp_path):
    package = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("../../Library/LaunchAgents/evil", "no")
    with pytest.raises(PackageError, match="ruta no segura"):
        GitHubUpdater._validate_zip(package)


def test_failed_preparation_removes_its_temporary_directory(tmp_path, monkeypatch):
    updater = GitHubUpdater(
        "1.0.0", platform_name="darwin", machine="arm64", cache_root=tmp_path)

    def fail(*_args):
        raise PackageError("fallo esperado")

    monkeypatch.setattr(updater, "_expected_digest", fail)
    with pytest.raises(PackageError, match="fallo esperado"):
        updater.download_and_prepare(release_info())
    assert list(tmp_path.iterdir()) == []


def test_app_validation_checks_bundle_version_signature_and_architecture(
        tmp_path, monkeypatch):
    app = tmp_path / f"{APP_NAME}.app"
    contents = app / "Contents"
    executable = contents / "MacOS" / APP_ID
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"binary")
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump({
            "CFBundleIdentifier": BUNDLE_IDENTIFIER,
            "CFBundleShortVersionString": "1.2.0",
        }, handle)

    def run(command, **_kwargs):
        if command[0] == "/usr/bin/codesign":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="arm64 x86_64\n", stderr="")

    monkeypatch.setattr(updater_module.subprocess, "run", run)
    GitHubUpdater(
        "1.0.0", platform_name="darwin", machine="arm64")._verify_app(
            app, "1.2.0")


def test_installer_helper_waits_verifies_replaces_and_reopens(
        tmp_path, monkeypatch):
    target = tmp_path / f"{APP_NAME}.app"
    working = tmp_path / "cache" / "v1.2.0-prepared"
    source = working / "extraido" / f"{APP_NAME}.app"
    target.mkdir()
    source.mkdir(parents=True)
    updater = GitHubUpdater(
        "1.0.0", platform_name="darwin", machine="arm64",
        cache_root=tmp_path / "cache")
    monkeypatch.setattr(updater, "current_bundle_path", lambda: target)
    monkeypatch.setattr(updater, "_verify_app", lambda *_args: None)
    launched = []
    monkeypatch.setattr(
        updater_module.subprocess, "Popen",
        lambda command, **kwargs: launched.append((command, kwargs)))
    prepared = PreparedUpdate(release_info(), source, working)

    helper = updater.launch_installer(prepared, current_pid=4321)
    script = helper.read_text(encoding="utf-8")

    if os.name == "posix":
        assert helper.stat().st_mode & stat.S_IXUSR
    assert "PID=4321" in script
    assert "/usr/bin/ditto" in script
    assert "/usr/bin/codesign --verify --deep --strict" in script
    assert "/usr/bin/open" in script
    assert '/bin/rm -rf "$WORKING"' in script
    assert launched[0][0] == ["/bin/sh", str(helper)]
    assert launched[0][1]["start_new_session"] is True


def test_installer_refuses_to_delete_a_working_directory_outside_its_cache(
        tmp_path, monkeypatch):
    target = tmp_path / f"{APP_NAME}.app"
    source = tmp_path / "unexpected" / f"{APP_NAME}.app"
    target.mkdir()
    source.mkdir(parents=True)
    updater = GitHubUpdater(
        "1.0.0", platform_name="darwin", cache_root=tmp_path / "cache")
    monkeypatch.setattr(updater, "current_bundle_path", lambda: target)
    prepared = PreparedUpdate(release_info(), source, source.parent)

    with pytest.raises(UpdateError, match="no es válida"):
        updater.launch_installer(prepared, current_pid=4321)


@pytest.mark.parametrize("system,platform_label,ext", [
    ("win32", "windows", "zip"), ("linux", "linux", "tar.gz"),
])
def test_prepares_public_desktop_package_without_credentials(
        tmp_path, system, platform_label, ext):
    import tarfile
    binary = APP_ID + (".exe" if system == "win32" else "")
    files = {f"{APP_ID}/{binary}": b"application",
             f"{APP_ID}/_internal/{APP_ID}.version": b"2.0.0"}
    stream = io.BytesIO()
    if system == "win32":
        with zipfile.ZipFile(stream, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
    else:
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            for name, data in files.items():
                item = tarfile.TarInfo(name)
                item.size = len(data)
                item.mode = 0o755
                archive.addfile(item, io.BytesIO(data))
    package = stream.getvalue()
    url = "https://api.github.com/repos/acme/public/releases/assets/123"
    latest = "https://api.github.com/repos/acme/public/releases/latest"
    asset = {"name": f"{APP_ID}-2.0.0-{platform_label}-x86_64.{ext}",
             "url": url, "size": len(package),
             "digest": "sha256:" + hashlib.sha256(package).hexdigest()}
    payload = {"tag_name": "v2.0.0", "assets": [asset]}
    opener = FakeOpener({latest: json.dumps(payload).encode(), url: package})
    updater = GitHubUpdater("1.0.0", repository="acme/public", platform_name=system,
                            machine="AMD64", cache_root=tmp_path, opener=opener)
    info = updater.check()
    assert info.package.name == asset["name"]
    prepared = updater.download_and_prepare(info)
    assert (prepared.app_path / binary).read_bytes() == b"application"
    assert all(r.get_header("Authorization") is None for r in opener.requests)
    updater.discard(prepared)
    assert not prepared.working_dir.exists()


@pytest.mark.parametrize("bad_name", ["../bad.zip", "FirmaMasivaPDF-1.0.0-macos-arm64.zip",
                                       "FirmaMasivaPDF-2.0.0-macos-x86_64.zip"])
def test_no_fuzzy_match_for_release_names(bad_name):
    updater = GitHubUpdater("1.0.0", platform_name="darwin", machine="arm64")
    assert updater._select_package([ReleaseAsset(bad_name, "")], "2.0.0") is None


def test_unexpected_download_host_is_blocked():
    with pytest.raises(PackageError):
        GitHubUpdater("1.0.0")._request("https://example.com/payload.zip")


def test_tar_links_cannot_escape_the_package(tmp_path):
    import tarfile
    archive = tmp_path / "unsafe.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        item = tarfile.TarInfo("FirmaMasivaPDF/link")
        item.type = tarfile.SYMTYPE
        item.linkname = "../../../other"
        tar.addfile(item)
    with pytest.raises(PackageError):
        GitHubUpdater._extract_linux(archive, tmp_path / "dest")


@pytest.mark.parametrize("fail", [False, True])
def test_portable_installer_keeps_previous_and_rolls_back(tmp_path, monkeypatch, fail):
    import sys
    from stamper.services import portable_update as portable

    def fake_app(name, version):
        folder = tmp_path / name / APP_ID
        (folder / "_internal").mkdir(parents=True)
        (folder / "_internal" / f"{APP_ID}.version").write_text(version)
        exe = portable._executable(folder, sys.platform)
        exe.write_bytes(b"app")
        exe.chmod(0o755)
        return folder

    source = fake_app("source", "2.0.0")
    target = fake_app("app", "1.0.0")
    started = []

    def launch(binary):
        if fail:
            raise OSError("error de lanzamiento")
        started.append(binary)

    monkeypatch.setattr(portable, "_spawn", launch)
    if fail:
        with pytest.raises(OSError):
            portable._replace(source, target, "1.0.0")
        assert portable.valid_app(target, "1.0.0", sys.platform)
    else:
        portable._replace(source, target, "1.0.0")
        assert portable.valid_app(target, "2.0.0", sys.platform)
        assert started == [portable._executable(target, sys.platform)]
        assert len(list(target.parent.glob(f".{APP_ID}.previous-*"))) == 1
