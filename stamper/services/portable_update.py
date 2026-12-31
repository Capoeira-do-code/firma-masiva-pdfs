"""Reemplazo de las carpetas de PyInstaller en Windows y Linux.

La copia recién verificada se ejecuta desde la caché. Así puede esperar a que
el sistema libere el ejecutable anterior sin depender de un Python externo.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from .. import APP_ID, VERSION
from . import paths


def _executable(folder: Path, system: str) -> Path:
    return folder / (APP_ID + (".exe" if system == "win32" else ""))


def valid_app(folder: Path, version: str, system: str) -> bool:
    marker = folder / "_internal" / f"{APP_ID}.version"
    binary = _executable(folder, system)
    try:
        return (folder.name == APP_ID and not folder.is_symlink()
                and binary.is_file() and not binary.is_symlink()
                and (system == "win32" or os.access(binary, os.X_OK))
                and marker.read_text(encoding="ascii").strip() == version)
    except (OSError, UnicodeError):
        return False


def _spawn(binary: Path, *args: str) -> None:
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([str(binary), *args], cwd=binary.parent, env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True,
                     start_new_session=True)


def launch(target: Path, source: Path, old: str, new: str, system: str) -> Path:
    if not valid_app(target, old, system) or not valid_app(source, new, system):
        raise ValueError("Carpeta de aplicación no válida.")
    if source.is_relative_to(target):
        raise ValueError("La caché debe estar fuera de la aplicación.")
    ticket = source.parent.parent / "install.json"
    with ticket.open("x", encoding="utf-8") as handle:
        json.dump({"target": str(target), "version": old, "pid": os.getpid()}, handle)
    binary = _executable(source, system)
    _spawn(binary, "--finish-update")
    return binary


def _wait_for_exit(pid: int) -> None:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if handle:
            try:
                if kernel.WaitForSingleObject(handle, 60000) != 0:
                    raise TimeoutError
            finally:
                kernel.CloseHandle(handle)
        return
    for _ in range(300):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.2)
    raise TimeoutError


def _replace(source: Path, target: Path, old: str) -> None:
    nonce = uuid.uuid4().hex[:10]
    backup = target.with_name(f".{APP_ID}.previous-{old}-{nonce}")
    staging = target.with_name(f".{APP_ID}.updating-{nonce}")
    try:
        shutil.copytree(source, staging, symlinks=True)
        if not valid_app(target, old, sys.platform):
            raise ValueError("La instalación ha cambiado.")
        target.rename(backup)
        try:
            staging.rename(target)
            _spawn(_executable(target, sys.platform))
        except OSError:
            if target.exists() and not staging.exists():
                target.rename(staging)
            backup.rename(target)
            raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def finish() -> int:
    """Solo acepta la orden local de esta versión, dentro de su caché."""
    source = Path(sys.executable).resolve().parent
    work = source.parent.parent
    cache = (paths.cache_dir() / "updates").resolve()
    if (not getattr(sys, "frozen", False) or work.parent != cache
            or not work.name.startswith(f"v{VERSION}-")
            or source != work / "extraido" / APP_ID
            or not valid_app(source, VERSION, sys.platform)):
        return 2
    ticket = work / "install.json"
    try:
        request = json.loads(ticket.read_text(encoding="utf-8"))
        ticket.unlink()
        target = Path(request["target"]).resolve()
        old = request["version"]
        pid = int(request["pid"])
        from .updater import is_newer_version
        if (pid <= 0 or not is_newer_version(VERSION, old)
                or source.is_relative_to(target) or target.is_relative_to(cache)
                or not valid_app(target, old, sys.platform)):
            return 2
        _wait_for_exit(pid)
        _replace(source, target, old)
        (work / "installed").touch()
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        (work / "error.txt").write_text(str(exc), encoding="utf-8")
        return 1


def clean_installed(cache: Path) -> None:
    """En Windows la caché del ayudante se libera al terminar su proceso."""
    for marker in cache.glob("v*-*/installed"):
        work = marker.parent
        if (not work.is_symlink() and marker.is_file()
                and (work / "extraido" / APP_ID).is_dir()):
            shutil.rmtree(work, ignore_errors=True)
