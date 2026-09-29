"""Abrir archivos y carpetas con el programa del sistema.

Se usa para "Abrir carpeta", "Abrir PDF" y "Mostrar en el explorador". Cada
sistema tiene su forma de seleccionar un archivo dentro de su carpeta, y merece
la pena hacerlo bien: abrir la carpeta y dejar al usuario buscando entre 300
archivos no es lo mismo que abrirla con el archivo ya marcado.

Todo es local: se invocan utilidades del sistema, nunca se abre un navegador ni
se contacta con ningún servicio.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# En Windows evita que asome una ventana de consola al lanzar el explorador.
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(args: list[str]) -> bool:
    try:
        subprocess.Popen(args, creationflags=_NO_WINDOW,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, ValueError):
        return False


def open_path(path: str | os.PathLike[str]) -> bool:
    """Abre un archivo o carpeta con la aplicación predeterminada."""
    target = Path(path)
    if not target.exists():
        return False
    try:
        if sys.platform == "win32":
            os.startfile(str(target))       # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            return _run(["open", str(target)])
        return _run(["xdg-open", str(target)])
    except OSError:
        return False


def open_folder(path: str | os.PathLike[str]) -> bool:
    """Abre una carpeta. Si se pasa un archivo, abre la carpeta que lo contiene."""
    target = Path(path)
    folder = target if target.is_dir() else target.parent
    return open_path(folder)


def reveal_in_file_manager(path: str | os.PathLike[str]) -> bool:
    """Abre la carpeta contenedora **con el archivo ya seleccionado**."""
    target = Path(path)
    if not target.exists():
        return open_folder(target)

    if sys.platform == "win32":
        # /select espera la ruta con barras invertidas y sin comillas extra.
        return _run(["explorer", f"/select,{os.path.normpath(str(target))}"])
    if sys.platform == "darwin":
        return _run(["open", "-R", str(target)])

    # En Linux no hay una forma universal; se intenta con los gestores más
    # habituales y, si ninguno esta, se abre la carpeta sin seleccionar.
    for manager, flag in (("nautilus", "--select"), ("dolphin", "--select"),
                          ("nemo", None), ("thunar", None)):
        from shutil import which
        if which(manager):
            args = [manager]
            if flag:
                args.append(flag)
            args.append(str(target))
            if _run(args):
                return True
    return open_folder(target)
