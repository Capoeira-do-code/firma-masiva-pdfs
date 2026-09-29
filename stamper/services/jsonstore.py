"""Lectura y escritura de JSON a prueba de cortes.

Todos los archivos de configuración pasan por aquí. La escritura es atómica
(temporal + renombrado) porque un cierre inesperado mientras se guardan los
ajustes no debe dejar un archivo a medias que impida arrancar la próxima vez.
Y la lectura nunca lanza: un JSON corrupto se trata como "no había nada", que es
un arranque limpio en lugar de un error incomprensible.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def read_json(path: Path, default: Any = None) -> Any:
    """Lee un JSON. Devuelve ``default`` si no existe o está ilegible."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        # Un archivo corrupto se aparta para poder revisarlo más tarde sin que
        # vuelva a molestar en cada arranque.
        try:
            broken = path.with_suffix(path.suffix + ".corrupto")
            if path.exists():
                os.replace(path, broken)
        except OSError:
            pass
        return default


def write_json(path: Path, payload: Any) -> bool:
    """Escribe un JSON de forma atómica. Devuelve si ha tenido exito."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        return True
    except OSError:
        try:
            temp.unlink(missing_ok=True)   # type: ignore[possibly-undefined]
        except (OSError, NameError):
            pass
        return False
