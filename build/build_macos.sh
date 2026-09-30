#!/usr/bin/env bash
#
# Compila Firma Masiva PDF para macOS (Intel y Apple Silicon).
#
# Genera "Firma Masiva PDF.app" en build/out y, opcionalmente, un .dmg.
# El usuario final no necesita tener Python instalado.
#
#   ./build/build_macos.sh                 compila para la arquitectura actual
#   ./build/build_macos.sh --universal     intenta un binario universal2
#   ./build/build_macos.sh --dmg           genera también un .dmg
#   ./build/build_macos.sh --skip-tests
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$ROOT/build"
WORK_DIR="$BUILD_DIR/work"
OUT_DIR="$BUILD_DIR/out"
APP_NAME="Firma Masiva PDF"
VERSION="1.1.0"

UNIVERSAL=0
MAKE_DMG=0
SKIP_TESTS=0
KEEP_WORK=0
for arg in "$@"; do
    case "$arg" in
        --universal) UNIVERSAL=1 ;;
        --dmg) MAKE_DMG=1 ;;
        --skip-tests) SKIP_TESTS=1 ;;
        --keep-work) KEEP_WORK=1 ;;
        -h|--help) sed -n '3,14p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
    esac
done

step() { printf '\n\033[36m== %s\033[0m\n' "$1"; }

if [[ "$(uname)" != "Darwin" ]]; then
    echo "Este script es para macOS. En Windows usa build_windows.ps1." >&2
    exit 1
fi

# --- intérprete -----------------------------------------------------------
step "Buscando el intérprete de Python"
PYTHON=""
for candidate in "$ROOT/.venv/bin/python" "$ROOT/venv/bin/python" \
                 "$(command -v python3 || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then PYTHON="$candidate"; break; fi
done
if [[ -z "$PYTHON" ]]; then
    echo "No se encuentra Python 3. Crea un entorno: python3 -m venv .venv" >&2
    exit 1
fi
echo "   $PYTHON"
"$PYTHON" --version
echo "   arquitectura de la maquina: $(uname -m)"

# --- dependencias ---------------------------------------------------------
step "Comprobando las dependencias"
if ! "$PYTHON" -c "import PySide6, pymupdf, PIL, PyInstaller" 2>/dev/null; then
    echo "   Instalando lo que falta..."
    "$PYTHON" -m pip install -r "$ROOT/requirements-dev.txt"
fi

# --- tests ----------------------------------------------------------------
if [[ "$SKIP_TESTS" -eq 0 ]]; then
    step "Ejecutando los tests"
    (cd "$ROOT" && "$PYTHON" -m pytest tests -q) || {
        echo "Los tests han fallado. Usa --skip-tests para compilar igualmente." >&2
        exit 1
    }
fi

# --- icono ----------------------------------------------------------------
step "Generando el icono"
"$PYTHON" "$BUILD_DIR/make_icon.py"
if [[ ! -f "$BUILD_DIR/icon.icns" ]]; then
    # Respaldo por si make_icon.py no ha podido llamar a iconutil.
    if command -v iconutil >/dev/null 2>&1; then
        iconutil -c icns "$BUILD_DIR/icon.iconset" -o "$BUILD_DIR/icon.icns"
    else
        echo "   Aviso: sin iconutil el .app saldrá sin icono propio." >&2
    fi
fi

# --- compilación ----------------------------------------------------------
step "Preparando la carpeta de salida"
# macOS si permite borrar el paquete de una aplicación en marcha, pero dejarla
# abierta confunde: se seguiria usando la version anterior sin darse cuenta.
if pgrep -x "FirmaMasivaPDF" >/dev/null 2>&1; then
    echo "   Hay una instancia abierta; pidiendole que se cierre..."
    osascript -e "quit app \"$APP_NAME\"" >/dev/null 2>&1 || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        pgrep -x "FirmaMasivaPDF" >/dev/null 2>&1 || break
        sleep 0.5
    done
    if pgrep -x "FirmaMasivaPDF" >/dev/null 2>&1; then
        echo "   No responde; se termina."
        pkill -x "FirmaMasivaPDF" || true
        sleep 1
    fi
fi
rm -rf "$OUT_DIR" "$WORK_DIR"
echo "   Carpeta libre."

step "Compilando con PyInstaller"

PYINSTALLER_ARGS=(
    --noconfirm --clean
    --distpath "$OUT_DIR"
    --workpath "$WORK_DIR"
)
if [[ "$UNIVERSAL" -eq 1 ]]; then
    # universal2 solo funciona si TODAS las dependencias traen ruedas
    # universales. PyMuPDF suele publicar ruedas por arquitectura, así que lo
    # habitual es compilar en cada maquina o unir después con lipo.
    if "$PYTHON" -c "
import sys, sysconfig
sys.exit(0 if 'universal2' in (sysconfig.get_platform() or '') else 1)" 2>/dev/null; then
        PYINSTALLER_ARGS+=(--target-arch universal2)
        echo "   compilando universal2"
    else
        echo "   Aviso: este Python no es universal2; se compila solo para $(uname -m)." >&2
    fi
fi

export STAMPER_ONEFILE=0
(cd "$ROOT" && "$PYTHON" -m PyInstaller \
    "${PYINSTALLER_ARGS[@]}" \
    "$BUILD_DIR/stamper.spec")
unset STAMPER_ONEFILE

APP_PATH="$OUT_DIR/$APP_NAME.app"
if [[ ! -d "$APP_PATH" ]]; then
    echo "No se ha generado $APP_PATH" >&2
    exit 1
fi

# --- firma local ----------------------------------------------------------
step "Firmando la aplicación"
# Finder y algunas herramientas añaden atributos extendidos al copiar recursos.
# codesign --strict los considera contenido no permitido dentro del bundle.
/usr/bin/xattr -cr "$APP_PATH"
# Sin certificado de desarrollador se firma "ad hoc": basta para que macOS la
# ejecute en el mismo equipo. Para repartirla a otros hace falta un certificado
# Developer ID y notarizarla con notarytool.
if [[ -n "${CODESIGN_IDENTITY:-}" ]]; then
    codesign --force --deep --options runtime --timestamp \
        --entitlements "$BUILD_DIR/entitlements.plist" \
        --sign "$CODESIGN_IDENTITY" "$APP_PATH"
    echo "   firmada con: $CODESIGN_IDENTITY"
    echo "   siguiente paso para distribuir:"
    echo "     xcrun notarytool submit --wait <zip> --keychain-profile <perfil>"
    echo "     xcrun stapler staple \"$APP_PATH\""
else
    codesign --force --deep --sign - "$APP_PATH"
    echo "   firma ad hoc (solo para este equipo)."
    echo "   Define CODESIGN_IDENTITY para firmar con tu Developer ID."
fi

# El repositorio está dentro de Documents, que macOS puede gestionar mediante
# File Provider. Ese sistema vuelve a añadir FinderInfo a los bundles aunque
# xattr lo haya borrado. Se crea una copia limpia fuera de esa ubicación para
# verificarla y producir el ZIP; la firma está dentro del bundle y se conserva.
PACKAGE_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/firma-masiva-pdf.XXXXXX")"
clean_package_stage() {
    if [[ -n "${PACKAGE_STAGE:-}" && -d "$PACKAGE_STAGE" ]]; then
        rm -rf "$PACKAGE_STAGE"
    fi
}
trap clean_package_stage EXIT
CLEAN_APP="$PACKAGE_STAGE/$APP_NAME.app"
/usr/bin/ditto --norsrc --noextattr "$APP_PATH" "$CLEAN_APP"

step "Comprobando el resultado"
SIZE=$(du -sh "$APP_PATH" | cut -f1)
echo "   $APP_PATH ($SIZE)"
if [[ -x "$APP_PATH/Contents/MacOS/FirmaMasivaPDF" ]]; then
    file "$APP_PATH/Contents/MacOS/FirmaMasivaPDF" | sed 's/^/   /'
fi
/usr/bin/codesign --verify --deep --strict "$CLEAN_APP"
echo "   firma y contenido del bundle verificados"

# --- paquete para el actualizador -----------------------------------------
step "Empaquetando la actualización"
EXECUTABLE="$APP_PATH/Contents/MacOS/FirmaMasivaPDF"
ARCHS=$(lipo -archs "$EXECUTABLE")
if [[ "$ARCHS" == *"arm64"* && "$ARCHS" == *"x86_64"* ]]; then
    ARCH_LABEL="universal2"
else
    ARCH_LABEL="$(uname -m)"
fi
UPDATE_ZIP="$OUT_DIR/FirmaMasivaPDF-$VERSION-macos-$ARCH_LABEL.zip"
ditto -c -k --norsrc --noextattr --keepParent "$CLEAN_APP" "$UPDATE_ZIP"
UPDATE_SHA="$UPDATE_ZIP.sha256"
shasum -a 256 "$UPDATE_ZIP" | sed "s#  .*#  $(basename "$UPDATE_ZIP")#" > "$UPDATE_SHA"
echo "   $UPDATE_ZIP ($(du -sh "$UPDATE_ZIP" | cut -f1))"
echo "   $UPDATE_SHA"

# --- dmg ------------------------------------------------------------------
if [[ "$MAKE_DMG" -eq 1 ]]; then
    step "Generando el .dmg"
    DMG_PATH="$OUT_DIR/FirmaMasivaPDF-$VERSION-$(uname -m).dmg"
    STAGING="$WORK_DIR/dmg"
    rm -rf "$STAGING"; mkdir -p "$STAGING"
    cp -R "$CLEAN_APP" "$STAGING/"
    ln -s /Applications "$STAGING/Aplicaciones"
    hdiutil create -volname "$APP_NAME" -srcfolder "$STAGING" \
        -ov -format UDZO "$DMG_PATH" >/dev/null
    echo "   $DMG_PATH ($(du -sh "$DMG_PATH" | cut -f1))"
fi

if [[ "$KEEP_WORK" -eq 0 ]]; then rm -rf "$WORK_DIR"; fi

printf '\n\033[32mListo.\033[0m Abre la aplicación con:\n'
echo "   open \"$APP_PATH\""
printf '\n\033[90mSi macOS avisa de que no se puede comprobar el desarrollador,\n'
printf 'abre la app con clic derecho > Abrir la primera vez.\033[0m\n'
