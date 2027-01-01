"""Regenera las capturas españolas incluidas en la aplicación.

Desde la raíz: python build/capture_tutorial.py light
Repetir con dark. Los demás idiomas usan el mismo generador al abrir la guía.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stamper.ui.tutorial import capture_path  # noqa: E402
from stamper.ui.tutorial_capture import capture, draw_sample, sample_pdf  # noqa: E402

__all__ = ["capture", "draw_sample", "sample_pdf"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("theme", choices=("light", "dark"))
    mode = parser.parse_args().theme
    capture(capture_path(0, 0, mode).parent, "es", mode)
