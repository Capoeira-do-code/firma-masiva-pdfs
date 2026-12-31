"""Prueba el paquete distribuible usando el actualizador y un perfil aislado."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stamper import APP_ID, VERSION  # noqa: E402
from stamper.services.updater import GitHubUpdater  # noqa: E402


class LocalRelease:
    def __init__(self, package: Path, sha: str):
        self.package = package
        self.asset = {"name": package.name, "size": package.stat().st_size,
                      "url": "https://api.github.com/assets/local", "digest": "sha256:" + sha}

    def open(self, request, timeout):
        if request.full_url == self.asset["url"]:
            return self.package.open("rb")
        return io.BytesIO(json.dumps({"tag_name": "v" + VERSION, "assets": [self.asset]}).encode())


def main() -> None:
    out = ROOT / "build/out"
    updater = GitHubUpdater("0.0.0")
    label = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
    base = f"{APP_ID}-{VERSION}-{label}-{updater.machine}"
    archive = out / (base + (".tar.gz" if label == "linux" else ".zip"))
    checksum = Path(str(archive) + ".sha256").read_text().split()[0]
    with archive.open("rb") as handle:
        assert hashlib.file_digest(handle, "sha256").hexdigest() == checksum
    with tempfile.TemporaryDirectory() as cache:
        service = GitHubUpdater("0.0.0", cache_root=Path(cache),
                                opener=LocalRelease(archive, checksum))
        info = service.check()
        assert info and info.version == VERSION
        package = service.download_and_prepare(info)
        app = package.app_path
        if label == "macos":
            binary = app / "Contents" / "MacOS" / APP_ID
        else:
            binary = app / (APP_ID + (".exe" if label == "windows" else ""))
        subprocess.run([binary, "--smoke-test"], check=True, timeout=60)
        print(f"OK {archive.name}")


if __name__ == "__main__":
    main()
