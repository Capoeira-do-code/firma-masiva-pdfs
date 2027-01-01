#!/usr/bin/env bash
# Compilación nativa para Linux con la misma especificación que macOS y Windows.
set -euo pipefail

[[ "$(uname -s)" == Linux ]] || { echo "Ejecuta este script en Linux." >&2; exit 1; }
cd "$(dirname "${BASH_SOURCE[0]}")/.."
case "${1:-}" in
    ""|--skip-tests) ;;
    *) echo "Uso: ./build/build_linux.sh [--skip-tests]" >&2; exit 2 ;;
esac
python_bin="${PYTHON:-python3}"
if [[ -x .venv/bin/python && -z "${PYTHON:-}" ]]; then python_bin=.venv/bin/python; fi
if ! "$python_bin" -c 'import PySide6, pymupdf, PIL, certifi, segno, nacl.secret, PyInstaller, pytest'; then
    "$python_bin" -m pip install -r requirements-dev.txt
fi
export QT_QPA_PLATFORM=offscreen
if [[ "${1:-}" != --skip-tests ]]; then "$python_bin" -m pytest -q; fi
version=$("$python_bin" -c 'from stamper import VERSION; print(VERSION)')
"$python_bin" build/make_icon.py
mkdir -p build/out
work=$(mktemp -d "$PWD/build/out/.linux.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
STAMPER_ONEFILE=0 "$python_bin" -m PyInstaller --clean --noconfirm \
    --distpath "$work/dist" --workpath "$work/cache" build/stamper.spec
app="$work/dist/FirmaMasivaPDF"
cp build/icon.png "$app/FirmaMasivaPDF.png"
echo "$version" > "$app/_internal/FirmaMasivaPDF.version"
timeout 45 "$app/FirmaMasivaPDF" --smoke-test
archive="FirmaMasivaPDF-$version-linux-$(uname -m).tar.gz"
tar -C "$work/dist" -czf "$work/$archive" FirmaMasivaPDF
mv "$work/$archive" build/out/
(cd build/out && sha256sum "$archive" > "$archive.sha256")
echo "Paquete generado en build/out/$archive"
