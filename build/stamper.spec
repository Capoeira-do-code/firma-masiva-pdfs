# -*- mode: python ; coding: utf-8 -*-
"""Especificación de PyInstaller para Firma Masiva PDF.

Sirve para Windows, Linux y macOS: cambia lo que hace falta según la plataforma en
la que se ejecuta. Lo usan los scripts de Windows, Linux y macOS,
que preparan el icono y el entorno antes de llamar aquí.

Se excluyen a mano muchos módulos de Qt porque el gancho de PySide6 incluye por
defecto prácticamente todo el framework: QtWebEngine solo ya son mas de 150 MB.
La aplicación necesita únicamente QtCore, QtGui, QtWidgets, QtNetwork y QtSvg.

Se compila en modo carpeta (``--onedir``) a propósito: un único ejecutable tiene
que descomprimir 150 MB en una carpeta temporal en cada arranque, lo que añade
varios segundos de espera cada vez que el usuario abre el programa. Quien
prefiera un solo archivo puede pasar ``-OneFile`` al script de Windows.
"""

import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
BUILD = ROOT / "build"
ONE_FILE = os.environ.get("STAMPER_ONEFILE", "") == "1"

APP_NAME = "Firma Masiva PDF"
EXE_NAME = "FirmaMasivaPDF"
VERSION = "1.6.0"

# --- módulos de Qt y de la biblioteca estándar que no se usan --------------
EXCLUDES = [
    # Qt: todo lo que no sea widgets clásicos + SVG.
    "PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DRender",
    "PySide6.QtBluetooth", "PySide6.QtCharts", "PySide6.QtConcurrent",
    "PySide6.QtDataVisualization", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtHttpServer", "PySide6.QtLocation", "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets", "PySide6.QtNfc", "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.QtQuick3D", "PySide6.QtQuickControls2", "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSensors",
    "PySide6.QtSerialBus", "PySide6.QtSerialPort", "PySide6.QtSpatialAudio",
    "PySide6.QtSql", "PySide6.QtStateMachine", "PySide6.QtTest",
    "PySide6.QtTextToSpeech", "PySide6.QtUiTools", "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets", "PySide6.QtWebSockets",
    "PySide6.QtDBus",
    # Ojo: NO se puede excluir shiboken6, que es el módulo base que une Python
    # con Qt, ni QtXml, del que depende QtSvg para leer los iconos. Excluir
    # cualquiera de los dos deja un ejecutable que no arranca.
    # Biblioteca estándar y herramientas que no pinta nada distribuir.
    "tkinter", "turtle", "turtledemo", "idlelib", "lib2to3", "pydoc_data",
    "unittest", "doctest", "distutils", "setuptools", "pip", "wheel",
    "pytest", "_pytest", "PyInstaller",
    # Pillow: solo se usan PNG, JPEG, WEBP, BMP y TIFF.
    "PIL.ImageQt", "PIL.ImageTk", "PIL.ImageShow", "PIL.ImageGrab",
    "PIL.SpiderImagePlugin", "PIL.MicImagePlugin", "PIL.FpxImagePlugin",
    # El decodificador AVIF son 7,5 MB de biblioteca nativa y no se admite
    # AVIF como formato de sello.
    "PIL.AvifImagePlugin",
]

# Con estos excluidos, PyInstaller a veces conserva las bibliotecas nativas de
# Qt correspondientes; se quitan también por nombre de archivo mas abajo.
UNWANTED_BINARIES = (
    # Implementación de OpenGL por software: 20 MB que solo hacen falta si la
    # aplicación dibuja con OpenGL. Esta usa widgets clásicos con el motor de
    # trazado raster, así que nunca se carga.
    "opengl32sw",
    # Decodificador AVIF de Pillow, que ya se excluye como módulo.
    "_avif",
    "qt6webengine", "qt6quick", "qt6qml", "qt63d", "qt6charts",
    "qt6datavisualization", "qt6multimedia", "qt6pdf", "qt6designer",
    "qt6help", "qt6sql", "qt6test", "qt6bluetooth", "qt6nfc",
    "qt6positioning", "qt6location", "qt6sensors", "qt6serialport",
    "qt6texttospeech", "qt6webchannel", "qt6websockets", "qt6remoteobjects",
    "qt6scxml", "qt6statemachine", "qt6spatialaudio", "qt6opengl",
    "qtwebengine", "libqt6webengine", "libqt6quick", "libqt6qml",
)


def keep(entry) -> bool:
    """Filtra de la lista de binarios las bibliotecas que no se usan."""
    name = str(entry[0]).lower().replace("\\", "/")
    base = name.rsplit("/", 1)[-1]
    if any(token in base for token in UNWANTED_BINARIES):
        return False
    # Complementos de Qt innecesarios: motores de QML, multimedia, etc.
    for folder in ("qml/", "plugins/multimedia", "plugins/sqldrivers",
                   "plugins/designer", "plugins/webview",
                   "plugins/texttospeech", "plugins/position",
                   "plugins/sensors", "plugins/renderers",
                   "plugins/geometryloaders", "plugins/assetimporters"):
        if folder in name:
            return False
    return True


analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
           (str(ROOT / "stamper/ui/locales/*.json"), "stamper/ui/locales"),
           (str(ROOT / "stamper/ui/assets"), "stamper/ui/assets")],
    hiddenimports=[
        # La extensión nativa de PyNaCl importa este módulo desde C.
        "_cffi_backend",
        # PyMuPDF y Pillow se importan de forma dinamica en algunos puntos.
        "pymupdf", "PIL.Image", "PIL.ImageChops", "PIL.PngImagePlugin",
        "PIL.JpegImagePlugin", "PIL.WebPImagePlugin", "PIL.BmpImagePlugin",
        "PIL.TiffImagePlugin", "PIL.GifImagePlugin",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=1,
)

analysis.binaries = TOC([entry for entry in analysis.binaries if keep(entry)])
analysis.datas = TOC([entry for entry in analysis.datas if keep(entry)])

pyz = PYZ(analysis.pure)

icon_path = None
if sys.platform == "win32" and (BUILD / "icon.ico").exists():
    icon_path = str(BUILD / "icon.ico")
elif sys.platform == "darwin" and (BUILD / "icon.icns").exists():
    icon_path = str(BUILD / "icon.icns")

if ONE_FILE:
    exe = EXE(
        pyz,
        analysis.scripts,
        analysis.binaries,
        analysis.datas,
        [],
        name=EXE_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=False,          # aplicación de ventana: sin consola
        disable_windowed_traceback=False,
        argv_emulation=sys.platform == "darwin",
        target_arch=os.getenv("STAMPER_ARCH"),       # se resuelve en el script de macOS
        codesign_identity=None,
        entitlements_file=None,
        icon=icon_path,
        version=str(BUILD / "version_info.txt")
        if (BUILD / "version_info.txt").exists() else None,
    )
else:
    exe = EXE(
        pyz,
        analysis.scripts,
        [],
        exclude_binaries=True,
        name=EXE_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=sys.platform == "darwin",
        target_arch=os.getenv("STAMPER_ARCH"),
        codesign_identity=None,
        entitlements_file=None,
        icon=icon_path,
        version=str(BUILD / "version_info.txt")
        if (BUILD / "version_info.txt").exists() else None,
    )
    collection = COLLECT(
        exe,
        analysis.binaries,
        analysis.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=EXE_NAME,
    )

if sys.platform == "darwin":
    # El .app se construye sobre la carpeta recogida (o sobre el ejecutable
    # único). ``NSHighResolutionCapable`` es lo que activa Retina de verdad.
    bundle = BUNDLE(
        collection if not ONE_FILE else exe,
        name=f"{APP_NAME}.app",
        icon=icon_path,
        bundle_identifier="local.firmamasiva.pdf",
        version=VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": "Recibir los trazos del móvil cuando eliges firmar con un código QR.",
            "NSRequiresAquaSystemAppearance": False,   # respeta el modo oscuro
            "LSMinimumSystemVersion": "11.0",
            "LSApplicationCategoryType": "public.app-category.productivity",
            "NSHumanReadableCopyright": "Los PDFs se procesan siempre en local.",
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName": "Documento PDF",
                "CFBundleTypeRole": "Editor",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["com.adobe.pdf"],
            }],
        },
    )
