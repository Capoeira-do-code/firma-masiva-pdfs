# Actualizaciones desde GitHub

La aplicación consulta la [última versión estable](https://github.com/Capoeira-do-code/firma-masiva-pdfs/releases/latest)
al iniciar una instalación compatible. El repositorio es público y la app no
solicita un token ni accede al Llavero. Una instalación antigua que pedía
credenciales necesita una primera actualización manual.

En **Configuración → Actualizaciones** puedes desactivar la búsqueda al
iniciar, consultar la versión instalada, abrir GitHub Releases o pulsar
**Comprobar ahora**. Este botón comprueba, descarga e instala una versión
superior aunque hayas desactivado las consultas automáticas. Si ejecutas el
código fuente, un EXE suelto o una copia sin permisos de escritura, el botón
permite consultar la versión. En ese caso descarga el paquete desde GitHub.

## Qué se instala

El actualizador pide a GitHub la última versión estable y compara los tres
números de versión. Las consultas y las descargas se hacen en segundo plano.
Elige exclusivamente el archivo del sistema y la arquitectura en uso,
comprueba su tamaño y SHA-256, y lo extrae en una carpeta temporal.
En macOS valida también la firma de código, el identificador, la versión y la
arquitectura. En Windows y Linux comprueba el ejecutable y la versión de la
carpeta completa de PyInstaller. La descarga y su huella proceden de la misma
publicación. Protege las cuentas que pueden publicar en este repositorio.

Si hay trabajo abierto, el cambio espera al cierre. En caso contrario, se
reinicia la aplicación tras la verificación. Usa una carpeta con permisos de
escritura y conserva el nombre de la aplicación. Guarda tus archivos fuera de
la carpeta del ejecutable. En macOS instala el paquete fuera del ZIP antes de
abrirlo.

## Crear una versión

1. Actualiza la versión en `stamper/__init__.py`, `pyproject.toml`,
   `build/stamper.spec`, `build/build_macos.sh` y `build/build_windows.ps1`.
   Linux lee la versión desde `stamper`.
2. Ejecuta el flujo **Aplicaciones de escritorio** en GitHub Actions sobre el
   commit elegido. También se ejecuta al subir una etiqueta que empiece por
   `v`. Se prueban las cuatro plataformas y se verifica el arranque desde el
   paquete extraído con `build/check_release.py`.
3. Reúne los archivos de los cuatro trabajos y sus respectivos `.sha256`.
   Para la versión 1.5.0 los nombres son los siguientes.

   - `FirmaMasivaPDF-1.5.0-macos-arm64.zip`
   - `FirmaMasivaPDF-1.5.0-macos-x86_64.zip`
   - `FirmaMasivaPDF-1.5.0-windows-x86_64.zip`
   - `FirmaMasivaPDF-1.5.0-linux-x86_64.tar.gz`

4. Crea la [publicación](https://github.com/Capoeira-do-code/firma-masiva-pdfs/releases/new)
   con etiqueta `v1.5.0` sobre el commit probado. Adjunta todos los paquetes
   y sus sumas antes de publicarla como versión estable. Usa una versión
   superior en cada nueva entrega. El canal público se actualiza al publicar.

## Firma y recuperación

El script de macOS usa una firma local ad hoc por defecto. Para distribuir con
Developer ID configura `CODESIGN_IDENTITY`, notariza la aplicación y vuelve a
generar el ZIP y la suma después de grapar el ticket. Windows también puede
mostrar un aviso cuando el ejecutable carece de firma de editor.

El instalador deja la versión anterior en una carpeta oculta junto a la
aplicación. En macOS se llama `.Firma Masiva PDF.previous.app`. En Windows y
Linux comienza por `.FirmaMasivaPDF.previous-`. Si falla el cambio de carpeta
se intenta restaurar automáticamente la copia anterior. Para volver manualmente,
cierra la app, aparta la carpeta nueva y recupera el nombre original de la
copia anterior. Las preferencias y la biblioteca se guardan por separado.
