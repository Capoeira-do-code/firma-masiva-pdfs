# Actualizaciones automáticas en macOS

La aplicación consulta al arrancar la última **GitHub Release** del repositorio
privado `Capoeira-do-code/firma-masiva-pdfs`. Si encuentra una versión superior:

1. elige el ZIP de la arquitectura del Mac (`arm64`, `x86_64` o `universal2`);
2. lo descarga en segundo plano;
3. comprueba tamaño, SHA-256, bundle ID, versión, arquitectura y firma de código;
4. si no hay documentos abiertos, reinicia la aplicación y la sustituye;
5. si ya se está trabajando, deja la actualización preparada y la instala al
   cerrar.

El proceso de PDFs sigue siendo completamente local. Esta función solo se
conecta a `api.github.com` para consultar y descargar Releases.

## Crear el token para el repositorio privado

Un *deploy key* sirve para Git por SSH, pero no es la credencial adecuada para
descargar assets privados de GitHub Releases. Para esta instalación usa un
**fine-grained personal access token**:

1. En GitHub abre **Settings > Developer settings > Personal access tokens >
   Fine-grained tokens**.
2. Pulsa **Generate new token**.
3. Pon una caducidad razonable y elige como propietario a
   `Capoeira-do-code`.
4. En **Repository access**, elige **Only select repositories** y marca
   `firma-masiva-pdfs`.
5. En **Repository permissions**, concede únicamente **Contents: Read-only**.
   No hace falta permiso de escritura ni `Administration`.
6. Genera el token y cópialo; GitHub solo lo muestra una vez.
7. Abre **Firma Masiva PDF > Configuración > Actualizaciones**, pega el token y
   pulsa **Guardar en el Llavero**.
8. Pulsa **Comprobar ahora** para validar la configuración.

El token no se escribe en `ajustes.json`, no se incluye en el ejecutable y no
debe añadirse nunca al repositorio. Se guarda como contraseña genérica en el
Llavero de macOS. Para compilaciones o pruebas puntuales también se admite la
variable de entorno `FIRMA_MASIVA_GITHUB_TOKEN`, que tiene prioridad sobre el
Llavero.

Cada persona que use una build conectada al repositorio privado necesita acceso
al repo y su propio token. Si algún día se distribuye la app a usuarios que no
deben ver el código, conviene publicar los paquetes en un repositorio de
actualizaciones separado o usar un servicio/GitHub App que entregue enlaces de
corta duración; no se debe incrustar un PAT común dentro de la aplicación.

## Publicar una versión

La versión de la release, del paquete y del `Info.plist` debe coincidir. Para la
versión actual (`1.1.0`) ya están sincronizados:

- `stamper/__init__.py`
- `pyproject.toml`
- `build/stamper.spec`
- `build/build_macos.sh`
- `build/build_windows.ps1`

Para publicar la próxima versión:

1. Incrementa esos cinco valores, por ejemplo a `1.2.0`.
2. Compila en el Mac de la arquitectura que quieras distribuir:

   ```bash
   ./build/build_macos.sh
   ```

3. El script crea, además del `.app`:

   ```text
   build/out/FirmaMasivaPDF-1.2.0-macos-arm64.zip
   build/out/FirmaMasivaPDF-1.2.0-macos-arm64.zip.sha256
   ```

   En un Mac Intel el sufijo será `x86_64`. Con una build realmente universal
   será `universal2`.

4. En GitHub abre **Releases > Draft a new release**, crea exactamente el tag
   `v1.2.0`, adjunta el ZIP y su `.sha256`, y publícala. Los borradores y las
   prereleases no se ofrecen como la actualización estable más reciente.

Si tienes GitHub CLI instalado, el último paso también puede hacerse así:

```bash
gh release create v1.2.0 \
  build/out/FirmaMasivaPDF-1.2.0-macos-arm64.zip \
  build/out/FirmaMasivaPDF-1.2.0-macos-arm64.zip.sha256 \
  --repo Capoeira-do-code/firma-masiva-pdfs \
  --title "Firma Masiva PDF 1.2.0" --generate-notes
```

No reutilices una versión: el actualizador solo instala una versión
semánticamente superior a la que ya está ejecutándose.

## Firma y distribución

El script aplica una firma *ad hoc* si no se configura nada más, suficiente para
probar la build en este Mac. Para distribuirla de forma fiable —y para que el
Llavero reconozca de forma estable las versiones nuevas— firma con un certificado
**Developer ID Application** y notariza el resultado:

```bash
export CODESIGN_IDENTITY="Developer ID Application: TU NOMBRE (TEAMID)"
./build/build_macos.sh
```

Después envía el ZIP a `notarytool` y grapa el ticket con `stapler` antes de
publicar el asset definitivo. El propio script muestra los comandos orientativos.

## Recuperación

Durante la sustitución se conserva la versión anterior como
`.Firma Masiva PDF.previous.app` junto a la instalación. El helper prepara y
verifica la nueva copia antes de mover la actual; si el movimiento final falla,
restaura la anterior automáticamente.
