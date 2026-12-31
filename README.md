# Firma Masiva PDF

Aplicación de escritorio para **sellar o firmar visualmente cientos de PDFs de
una vez**. Colocas la firma una sola vez sobre un documento, compruebas cómo
queda y pulsas **Firmar y exportar**.

Los PDFs se procesan **en local** y no se suben a ningún sitio. La conexión con
GitHub se usa únicamente para las actualizaciones automáticas opcionales.

- Windows 10/11 · macOS · Linux
- Interfaz nativa de escritorio con PySide6 y Qt
- 50 idiomas y variantes, con un tutorial de ocho temas (F1)
- Importación de firmas de otras aplicaciones y carpetas configurables
- **Los originales nunca se sobrescriben**

> Cuando aquí se habla de «firma» se refiere a insertar una imagen (PNG, JPG…)
> de una firma, sello o logotipo sobre el PDF. No es firma criptográfica con
> certificado digital.

---

## Índice

- [El caso de uso en un minuto](#el-caso-de-uso-en-un-minuto)
- [Qué hace](#qué-hace)
- [Instalación](#instalación)
- [Cómo se usa](#cómo-se-usa)
- [Dibujar una firma y guardarla](#dibujar-una-firma-y-guardarla)
- [Importar firmas de otras aplicaciones](#importar-firmas-de-otras-aplicaciones)
- [Atajos de teclado](#atajos-de-teclado)
- [Cómo se garantiza que el sello cae donde tú lo pones](#cómo-se-garantiza-que-el-sello-cae-donde-tú-lo-pones)
- [Qué se conserva del PDF original](#qué-se-conserva-del-pdf-original)
- [Rendimiento medido](#rendimiento-medido)
- [Dónde guarda sus datos](#dónde-guarda-sus-datos)
- [Actualizaciones automáticas](#actualizaciones-automáticas)
- [Arquitectura](#arquitectura)
- [Tests](#tests)
- [Generar el ejecutable](#generar-el-ejecutable)
- [Solución de problemas](#solución-de-problemas)

---

## El caso de uso en un minuto

1. Abres la aplicación.
2. Arrastras una carpeta con 120 PDFs.
3. Eliges tu plantilla «Firma empresa».
4. Haces clic en dos o tres documentos de la lista para ver cómo va a quedar.
5. Pulsas **Firmar y exportar 120 PDFs**.
6. Se generan `documento1_firmado.pdf`, `documento2_firmado.pdf`, …
7. Pulsas **Abrir carpeta**.

---

## Qué hace

**Documentos**
- Añadir archivos, varios a la vez o carpetas completas (con o sin subcarpetas)
- Arrastrar y soltar PDFs y carpetas en cualquier parte de la ventana
- Lista con nombre, número de páginas, tamaño, tamaño de página y estado
  (Pendiente / Procesando / Completado / Omitido / Error)
- Menú contextual: abrir el PDF, mostrarlo en la carpeta, quitarlo de la lista
- Dos modos de colocación: una misma posición para todo el lote (predeterminado)
  o una posición y página distintas por cada documento

**Visor**
- Previsualización real del PDF, no una aproximación
- Zoom, ajustar página, ajustar ancho, rueda del ratón, gesto de pinza
- Cambio de página con indicador «Página X de Y»
- Nítido en pantallas Retina y con escalado al 125 %, 150 % y 200 %

**Añadir y editar**
- Abre un PDF y dibuja una firma, elige una imagen o escribe un texto.
  **Añadir** conserva lo que ya hay en el documento.
- Pulsa una firma en el PDF para editarla. Cada fila de **Editar** muestra
  la miniatura, el nombre y la página. La casilla indica si se exportará.
- Puedes duplicar, renombrar y eliminar elementos o cambiar su orden con
  las flechas y arrastrando la fila.
- Arrastra la firma o elige uno de los nueve puntos de **Posición**.
  Regula el **Tamaño** con el deslizador o arrastrando una esquina.
- En **Ajustes avanzados** puedes precisar los márgenes, el tamaño, el
  giro y la opacidad. Las unidades se eligen en Configuración.
- Textos con variables que se resuelven al procesar: `{date}`, `{time}`,
  `{datetime}`, `{filename}`, `{page}`, `{pages}`, `{index}`, `{count}`…
- El texto se escribe como **texto vectorial**: sigue siendo seleccionable y
  buscable en el PDF final

**Sellos**
- Biblioteca de firmas y sellos; las imágenes se **copian** a la aplicación, así
  que siguen funcionando si mueves o borras el archivo original
- PNG (con transparencia), JPG, JPEG, WEBP, BMP, TIFF
- Pegar una imagen del portapapeles con `Ctrl/Cmd+V`
- Eliminar el fondo blanco de forma **no destructiva**, con tolerancia y
  suavizado ajustables y previsualización antes/después
- Cada sello recuerda su tamaño, su opacidad y la última posición usada

**Página**
- Cada firma o texto se aplica a una página de cada PDF. Para repetirlo en
  otra, duplica el elemento y elige una página para la copia.
- Al cambiar de hoja puedes volver con **Ver página** o trasladar la firma
  con **Mover aquí**. Las flechas del visor solo sirven para navegar.
- Si falta esa página en algún documento, puedes omitir el elemento con
  aviso o usar la última página. Si hay otros elementos aplicables, se
  conservan en la exportación.

**Opciones de exportación**
- Carpeta específica o junto al original, con subcarpeta opcional
- Plantilla de nombre configurable: `{filename}_firmado`,
  `{filename}_SELLADO_{date}`…
- Si el archivo ya existe: añadir `(1)`, `(2)`…, omitirlo o sobrescribirlo
  (solo si lo eliges expresamente)
- **El original no se sobrescribe nunca**, en ningún modo

**Proceso**
- Un solo botón, **Firmar y exportar**, que indica cuántos documentos va a
  tratar. Si todavía no has elegido carpeta de destino, se te pregunta al
  pulsar en lugar de dejarte el botón apagado
- Panel de progreso con porcentaje, archivo actual, contadores, tiempo
  transcurrido y estimación de lo que falta
- La búsqueda de archivos, la lectura de PDF, las vistas previas y la
  exportación se ejecutan en segundo plano
- Cancelar se detiene **después** del documento en curso, sin dejar archivos a
  medias
- Un documento con error no interrumpe el lote
- Resumen final con «Abrir carpeta», «Ver errores» y «Procesar de nuevo»

**Extras**
- Plantillas (presets) con todo: elementos, posición, página y salida;
  importables y exportables
- **Vista previa final**: dibuja la página realmente estampada, sin generar
  ningún archivo
- Botón para ocultar los sellos y comparar con el original
- Deshacer y rehacer ilimitados
- Modo claro, oscuro o seguir el sistema
- Registro de actividad consultable y exportable
- Historial de lotes recientes (solo el resumen, nunca copias de documentos)
- Actualizaciones automáticas desde GitHub para macOS, Windows y Linux

---

## Instalación

### Desde el ejecutable

Descarga la [última versión estable](https://github.com/Capoeira-do-code/firma-masiva-pdfs/releases/latest) para tu sistema y arquitectura. Todos los paquetes incluyen Python.

- **Windows x64**. Extrae el ZIP completo y abre `FirmaMasivaPDF.exe` dentro
  de la carpeta `FirmaMasivaPDF`. Mantén juntos los archivos de la carpeta.
- **macOS**. Descomprime el ZIP y abre `Firma Masiva PDF.app`. La variante
  `arm64` corresponde a los Mac con Apple Silicon.
- **Linux x86_64**. Extrae el archivo `.tar.gz` y ejecuta `./FirmaMasivaPDF`
  desde la carpeta extraída. Usa un entorno gráfico compatible con Qt 6,
  como Ubuntu 22.04 o posterior. Si Qt indica que falta el complemento
  `xcb`, comprueba que estén instalados `libxcb-cursor0`, `libxkbcommon-x11-0`,
  `libegl1` y `libgl1`.

### Desde el código

Requiere Python 3.11 o superior. Para generar los paquetes se usa Python 3.12.

```bash
git clone https://github.com/Capoeira-do-code/firma-masiva-pdfs.git
cd firma-masiva-pdfs

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python main.py
```

También puedes abrir documentos directamente:

```bash
python main.py contrato1.pdf contrato2.pdf
```

---

## Cómo se usa

Abre **Tutorial** en la barra superior o pulsa **F1**. Puedes mantener la guía
abierta mientras practicas. Los ocho temas explican cómo añadir documentos,
colocar o importar firmas, insertar texto o fechas, elegir la página y la posición,
guardar una plantilla y revisar el resultado antes de exportar.

Desde la portada puedes consultar **Lotes recientes**, abrir **Plantillas** o
entrar en **Sellos y firmas**. Para preparar una firma antes de añadir los PDFs,
selecciónala y pulsa **Usar este sello**. Pulsa **Esc** para volver a la portada
sin elegir ninguna.

Pulsa el código de idioma de la barra superior, por ejemplo **ES**, para abrir
el buscador. Escribe el nombre en español,
en inglés o en el propio idioma, o busca por código. Hay 50 opciones, entre
ellas catalán, euskera, gallego, portugués de Brasil y de Portugal, y chino
simplificado y tradicional. Para árabe, hebreo, persa y urdu, los paneles se
leen de derecha a izquierda y se mantienen las coordenadas del PDF.

La aplicación recuerda el idioma. Puedes cambiarlo sin reiniciar ni perder
el lote, las capas o el historial de deshacer. Los 47 idiomas añadidos a
español, inglés y portugués se identifican con **Traducción automática**.
Puede haber expresiones imprecisas o mensajes técnicos en inglés o español.
Las traducciones están incluidas en la app y funcionan sin conexión. El cambio
solo afecta a la interfaz. Tus PDF, plantillas y textos mantienen su contenido.

1. **Añade documentos.** Arrastra PDFs o una carpeta sobre la ventana, o usa
   los botones *Elegir PDFs* y *Abrir carpeta*.
2. **Añade tu firma.** Abre la página donde quieres firmar y pulsa
   *Dibujar firma* o *Firma o sello*. Para reutilizar una firma guardada,
   elige su miniatura y pulsa *Añadir al documento*.
3. **Colócala.** Mueve la firma con el ratón o elige uno de los nueve
   puntos de *Posición*. Ajusta su tamaño con el deslizador o desde las
   esquinas. Las medidas exactas están en *Ajustes avanzados*.
4. **Elige la página.** Cuando haya varias hojas, elige *Primera*, *Última*
   u *Otra…* para escribir el número. Para insertar otro elemento pulsa
   *Añadir*. Para sustituir una firma existente, selecciónala y pulsa *Cambiar*.
5. **Elige el destino.** En *Opciones de exportación* puedes configurar el
   nombre del archivo y la carpeta, o elegir la carpeta al firmar.
6. **Revisa el lote.** *Misma posición* aplica la misma colocación a todos
   los PDF. En *Por documento* cada uno recuerda su posición, tamaño y
   página. Comprueba el resultado en *Ver → Vista previa*.
7. **Firma y exporta.** El botón indica cuántos documentos va a tratar.
8. **Guarda la plantilla** con `Ctrl/Cmd+S` para no repetir nada mañana.

### Dibujar una firma y guardarla

1. Pulsa **Dibujar firma** en el editor o abre **Sellos y firmas** desde la portada.
2. Escribe con el ratón o con un lápiz digital. Puedes cambiar el color y el
   grosor entre trazos y deshacer los últimos cambios.
3. Para firmar sobre un archivo, elige **PDF o imagen** o arrástralo al lienzo.
   **Documento** abre la página actual del PDF que ya tienes en el editor.
   Las flechas permiten cambiar de página. Usa la rueda para ampliar y
   mantén pulsada la barra espaciadora al arrastrar para mover el papel.
4. Si necesitas una zona concreta, activa **Recortar**, arrastra un rectángulo
   y ajusta las esquinas. Vuelve a pulsar **Recortar** para seguir escribiendo.
5. Comprueba **Vista previa**. Con **Incluir fondo** se guarda el área elegida
   o la página completa si no hay recorte. Para los PDF esta opción empieza
   desactivada. Sin ella se guardan solo los trazos sobre fondo transparente.
6. Escribe un nombre y pulsa **Guardar firma**. Se guarda un PNG en la
   biblioteca local. Con **Añadir al documento** se coloca como una capa nueva
   en la página actual. Si has dibujado sobre **Documento** y guardas solo
   la tinta, la capa aparece donde firmaste. El archivo original permanece intacto.

### Importar firmas de otras aplicaciones

1. Pulsa **Importar firmas** en la portada o en el panel **Sellos y firmas**.
   También está en **Configuración → Firmas y sellos**. La búsqueda comienza al abrir el importador.
2. En **Orígenes**, marca las aplicaciones que quieras consultar o añade las
   carpetas donde guardes tus firmas. Pulsa **Guardar** para repetir la búsqueda.
   La aplicación recuerda la selección para la próxima vez. Quitar una carpeta
   de esta lista conserva sus archivos. Se revisa solo el primer nivel de cada
   carpeta personalizada.
3. Revisa las miniaturas y marca las que quieras conservar. Con **Elegir
   archivos…** o **Elegir carpeta…** puedes abrir una copia de seguridad sin
   guardarla en Orígenes. Tanto la selección manual como las carpetas
   personalizadas funcionan en macOS, Windows y Linux.
4. Pulsa **Importar**. Cada firma se guarda en la biblioteca como una copia
   PNG. Las que ya tenías aparecen desactivadas. Haz doble clic en una
   miniatura de la biblioteca para colocarla en el documento.

**Si la firma no aparece**, pulsa **Crear hoja en blanco…**. Abre esa hoja en
la app donde tengas la firma, por ejemplo [Acrobat](https://helpx.adobe.com/reader/desktop/sign-pdfs.html),
Vista Previa, [PDF Expert](https://pdfexpert.com/how-to-electronic-signature)
o DocuSign. Si la app permite guardar el resultado como PDF, coloca solo la
firma en la hoja, guarda el PDF y pulsa **Leer hoja firmada**. Si la guardaste
con otro nombre, usa **Elegir archivos…**.

Usa una hoja con una sola firma. Se recorta el margen blanco de la página
completa, de modo que cualquier texto o dibujo adicional también se incluirá.
La hoja firmada permanece en la carpeta que elegiste. Puedes eliminarla una
vez comprobada la copia en la biblioteca.

**Qué se busca en el equipo**

- Foxit PhantomPDF, PDF Editor y Reader. Se revisan los PDF e imágenes de
  `InstaSign`, `InstaSign/UserSign` y `Stamps/UserStamps`, incluidas las variantes Classic y Continuous.
  Consulta las rutas de [Foxit en Windows](https://kb.foxit.com/s/articles/360040658191-How-do-I-import-my-PDF-Sign-signature-that-was-created-in-Foxit-PDF-Reader-to-Foxit-PDF-Editor)
  y [Foxit en macOS](https://support.fuxinsoft.cn/?p=101).
- Adobe Acrobat y Reader. Se leen las páginas de
  [`Security/appearances.acrodata`](https://www.adobe.com/devnet-docs/acrobatetk/tools/DigSigDC/appearances.html)
  y el archivo `acrobat_fss_signature_initials` si contiene una imagen o PDF
  legible. También se busca en [Stamps](https://helpx.adobe.com/acrobat/desktop/share-and-review-documents/use-stamps/automate-date-time.html).
- Nitro PDF Pro y PDFpen. Se comprueban las carpetas de
  [sellos de Windows](https://community.gonitro.com/topic/3170-quicksign-doesnt-show-up-in-other-pdf-readers/)
  y las [bibliotecas de macOS](https://www.gonitro.com/user-guide/mac/article/library).
- [PDF-XChange Editor y Viewer](https://www.pdf-xchange.com/knowledgebase/175-How-do-I-copy-a-custom-Stamps-Palette-for-other-users-to-use)
  en Windows. También se comprueban las rutas antiguas de Tracker Software.

El importador lee imágenes y páginas PDF visibles. La disponibilidad depende
de la versión de cada aplicación y del formato que utilice. Se excluyen
certificados, claves, formatos privados y ficheros protegidos. Para firmas
guardadas en la nube puedes usar la hoja en blanco.

La búsqueda se limita al usuario actual. Los puntos de partida son
`%APPDATA%` en Windows y `~/Library/Application Support` en macOS. El importador
también comprueba las carpetas de soporte de las aplicaciones en sus
contenedores de macOS. Todo el proceso es local.

### Los dos sistemas de coordenadas

| | Cómo se guarda | Cuándo conviene |
|---|---|---|
| **Relativa** | El centro como porcentaje de la página (`x = 0,76`) | Documentos del mismo tipo y tamaño; la firma acompaña al diseño |
| **Ancla + márgenes** | Distancia real a un borde (abajo derecha, 18 mm / 14 mm) | Mezcla de A4, Letter y escaneos; el margen físico se respeta siempre |

Cambiar de un modo a otro **no mueve el sello**: se convierte la posición
actual.

---

## Atajos de teclado

En macOS, **Archivo**, **Edición**, **Selección**, **Insertar**, **Ver** y
**Ayuda** aparecen en la barra superior del sistema. En Windows y Linux
están en la ventana. Si estás escribiendo, los comandos de edición actúan
sobre el campo de texto. En el visor puedes usar el menú **Selección** para
duplicar o centrar la firma y cambiar la página de destino.

| Atajo | Acción |
|---|---|
| `F1` | Abrir el tutorial |
| `Ctrl/Cmd + O` | Añadir PDFs |
| `Ctrl/Cmd + Shift + O` | Añadir una carpeta |
| `Ctrl/Cmd + S` | Plantillas (guardar la configuración actual) |
| `Ctrl/Cmd + Shift + D` | Dibujar firma |
| `Ctrl/Cmd + Shift + I` | Añadir una firma o un sello desde un archivo |
| `Ctrl/Cmd + Shift + T` | Insertar texto o fecha en la página visible |
| `Ctrl/Cmd + D` | Duplicar el elemento seleccionado |
| `Ctrl/Cmd + Shift + P` | Alternar la vista previa final |
| `Ctrl/Cmd + V` | Pegar una imagen del portapapeles como sello |
| `Ctrl/Cmd + Z` | Deshacer |
| `Ctrl/Cmd + Shift + Z` | Rehacer |
| `Supr` / `Delete` | Eliminar el elemento (en el visor) o quitar documentos (en la lista) |
| `Flechas` | Mover el elemento 1 punto |
| `Shift + flechas` | Mover el elemento 2 mm |
| `Ctrl/Cmd + +` / `-` | Ampliar y reducir |
| `Ctrl/Cmd + 0` | Ajustar la página |
| `Ctrl/Cmd + 1` | Ajustar al ancho |
| `Espacio + arrastrar` | Desplazar el documento |
| `Re Pág` / `Av Pág` | Página anterior y siguiente |
| `Ctrl/Cmd + Enter` | Firmar y exportar |
| `Ctrl/Cmd + L` | Ver el registro |
| `Ctrl/Cmd + ,` | Configuración |
| `Alt` (al arrastrar) | Desactivar el enganche a las guías |
| `Shift` (al arrastrar) | Restringir a un eje / invertir el bloqueo de proporción |

---

## Cómo se garantiza que el sello cae donde tú lo pones

Es el requisito más importante de la aplicación, y está resuelto de forma
explícita:

**1. El lienzo mide en puntos PDF, no en píxeles.** La escena del editor usa
como unidad el punto del documento. El rectángulo del sello en el lienzo *es* el
rectángulo que recibe el motor de colocación. El zoom es solo una
transformación de la vista, así que la posición no depende del monitor, del
zoom ni de la densidad de la pantalla.

**2. Una sola autoridad para las coordenadas.** `PlacementEngine` traduce en los
dos sentidos entre la descripción abstracta (fracciones y milímetros) y el
rectángulo concreto. Dibujar el lienzo y estampar el PDF llaman a la **misma**
función, con dos invariantes cubiertos por tests:

```
resolve(apply_rect(r)) == r        y        apply_rect(resolve(p)) == p
```

**3. Las páginas rotadas y recortadas se tratan de verdad.** PyMuPDF escribe en
el espacio *sin rotar* de la página, mientras que el usuario coloca el sello en
el espacio *visual*. Se comprobó experimentalmente que la traducción correcta es
`rect * page.derotation_matrix` con `rotate = page.rotation`, y también que
**PyMuPDF coloca el contenido en un sitio equivocado cuando una página tiene a la
vez `/Rotate` y un CropBox distinto del MediaBox**. Por eso el motor escribe con
la rotación temporalmente a cero y la restaura después: esa ruta es exacta en
las doce combinaciones probadas.

**4. Se verifica midiendo píxeles.** Los tests generan el PDF, lo rasterizan y
localizan el sello para comprobar que está donde el motor dijo, con una
tolerancia de 1,5 pt (medio milímetro). Casos cubiertos: A4 vertical y
horizontal, Letter, rotaciones de 90°, 180° y 270°, CropBox recortado y
combinaciones de ambos, además de giros libres del sello.

---

## Qué se conserva del PDF original

Las páginas **nunca se convierten en imagen**. El sello se añade como objeto
gráfico encima del contenido existente. Verificado por tests:

| | |
|---|---|
| Texto | sigue siendo texto extraíble y buscable |
| Vectores | siguen siendo vectores |
| Imágenes | intactas, sin recomprimir |
| Número de páginas | idéntico |
| Tamaño de cada página | idéntico al punto |
| Marcadores | idénticos |
| Enlaces internos y externos | funcionan |
| Metadatos | título, autor, asunto, palabras clave |
| Archivo original | intacto byte a byte |

La imagen del sello se incrusta **sin recodificar** cuando no hace falta
tratarla (opacidad al 100 %, sin eliminar fondo y sin giro libre), así que la
pérdida de calidad es exactamente cero. Solo se procesa cuando tú pides algo que
lo exige, y entonces se usa PNG, que tampoco pierde calidad.

Los resultados se escriben primero en un archivo temporal y se renombran al
final, de modo que un fallo a mitad no deja un PDF truncado con el nombre bueno.

---

## Rendimiento medido

Medido en Windows 11, Python 3.13, con PDFs de 3 páginas y dos elementos (una
firma en la última página y una fecha en todas):

| | |
|---|---|
| Lectura de metadatos | 7 ms por documento |
| Procesamiento | **42 ms por documento** (24 documentos/s) |
| 100 PDFs | ~4 s |
| 500 PDFs | ~21 s |
| 1000 PDFs | ~42 s |
| Crecimiento del archivo | +6 % sobre documentos reales con imágenes |

Memoria con 300 documentos de 12 páginas (83 MB de PDFs, 3.600 páginas
selladas): **de 57 MB a 59 MB**. No se cargan todos los PDFs en memoria; se
abren y cierran uno a uno, las previsualizaciones se generan bajo demanda y las
cachés de imágenes están acotadas por número de entradas y por bytes.

Un detalle que costó encontrar: escribir texto incrustando un subconjunto de
fuente añadía **26 KB por página sellada**. Usando las fuentes estándar del PDF
(que no se incrustan) y reutilizando la misma «baldosa» en todas las páginas del
documento, un sello de fecha en tres páginas pasó de **100 KB a 3,6 KB**. Para
textos con caracteres fuera de Latin-1 (el símbolo del euro, guion largo,
alfabetos no latinos) se usa automáticamente la otra ruta, que sí incrusta pero
representa cualquier carácter. Hay tests que fijan los dos comportamientos.

---

## Dónde guarda sus datos

Todo en archivos normales, que puedes copiar, respaldar o borrar. Nada en el
registro de Windows.

| | Windows | macOS |
|---|---|---|
| Configuración | `%APPDATA%\FirmaMasivaPDF` | `~/Library/Application Support/FirmaMasivaPDF` |
| Sellos | `…\FirmaMasivaPDF\datos\sellos` | `…/FirmaMasivaPDF/datos/sellos` |
| Plantillas | `…\FirmaMasivaPDF\plantillas` | `…/FirmaMasivaPDF/plantillas` |
| Registro | `…\FirmaMasivaPDF\registro` | `~/Library/Logs/FirmaMasivaPDF` |

En **Linux**, los ajustes, las plantillas y el registro se guardan bajo
`~/.config/FirmaMasivaPDF` y los sellos en `~/.local/share/FirmaMasivaPDF/sellos`.
Se respetan las variables `XDG_CONFIG_HOME` y `XDG_DATA_HOME`.

Las rutas exactas se muestran en *Configuración*, con un botón para abrir la
carpeta. Para una instalación portable, define la variable de entorno
`FIRMA_MASIVA_HOME` y todo se guardará ahí.

---

## Actualizaciones automáticas

Abre **Configuración → Actualizaciones** para consultar la versión instalada,
comprobar si hay una nueva o desactivar las comprobaciones al iniciar. Las
descargas desde [GitHub Releases](https://github.com/Capoeira-do-code/firma-masiva-pdfs/releases/latest)
funcionan sin cuenta ni token. La aplicación verifica la descarga en segundo
plano y espera al cierre si tienes trabajo abierto.

Conserva el nombre y la carpeta completa de la app en una ubicación donde
tengas permisos de escritura. Si ya tenías una versión que pedía un token o
una compilación anterior a 1.4.0, instala la nueva versión manualmente una vez.

Consulta la [guía de actualización y recuperación](ACTUALIZACIONES.md) para
ver qué se comprueba y cómo publicar una nueva versión.

---

## Arquitectura

```
firma-masiva-pdfs/
├── main.py                     punto de entrada
├── stamper/
│   ├── app.py                  arranque de Qt, escalado, tema e icono
│   ├── languages.py            idiomas admitidos y nombres de búsqueda
│   ├── core/                   lógica pura, SIN Qt ni interfaz
│   │   ├── units.py            mm/cm/pulgadas <-> puntos PDF
│   │   ├── geometry.py         Rect y PageGeometry; los dos espacios de coordenadas
│   │   ├── models.py           elementos, colocación, salida, plantillas
│   │   ├── pages.py            página del elemento (una sola) y migración
│   │   ├── placement.py        PlacementEngine: única autoridad de coordenadas
│   │   ├── images.py           Pillow: fondo blanco, opacidad, giro, caché
│   │   ├── pdf_engine.py       PDFEngine: el único que habla con PyMuPDF
│   │   ├── naming.py           OutputNamer: nombres y «nunca el original»
│   │   ├── batch.py            BatchProcessor: cola, errores, progreso, cancelar
│   │   ├── variables.py        {date}, {filename}…
│   │   └── errors.py           errores con mensajes ya redactados
│   ├── services/               persistencia, sin Qt
│   │   ├── paths.py            carpetas del sistema operativo
│   │   ├── settings_store.py   ajustes en JSON
│   │   ├── stamp_library.py    biblioteca de sellos
│   │   ├── signature_import.py orígenes locales y conversión a PNG
│   │   ├── template_manager.py plantillas (un archivo por plantilla)
│   │   ├── history.py          lotes recientes
│   │   ├── log.py              registro de actividad
│   │   ├── updater.py          GitHub Releases, descarga y verificación
│   │   ├── portable_update.py  reemplazo en Windows y Linux
│   │   └── reveal.py           abrir archivos y carpetas del sistema
│   └── ui/                     PySide6
│       ├── i18n.py             idioma activo y formato de los mensajes
│       ├── translations.py     textos en español, inglés y portugués
│       ├── locales/            catálogos JSON de los demás idiomas
│       ├── language_dialog.py  selector de idioma con búsqueda
│       ├── menus.py            barra de menús y acciones según el foco
│       ├── tutorial.py         guía por tareas accesible con F1
│       ├── signature_dialog.py previsualización y selección de firmas
│       ├── ink_dialog.py       creación de firmas con vista previa
│       ├── ink_canvas.py       trazos, presión, zoom y recorte
│       ├── ink_io.py           carga de fondos y guardado en la biblioteca
│       ├── theme.py            paleta y hoja de estilos claro/oscuro
│       ├── icons.py            iconos SVG generados en memoria
│       ├── widgets.py          componentes reutilizables
│       ├── canvas_items.py     el sello manipulable y las guías
│       ├── canvas_view.py      visor con zoom y renderizado con tokens
│       ├── documents_model.py  modelo y dibujado de la lista
│       ├── controller.py       AppController: estado y operaciones
│       ├── undo.py             deshacer por instantáneas
│       ├── workers.py          hilos de renderizado, metadatos, updates y lote
│       ├── dialogs.py          fondo blanco, registro, errores, plantillas…
│       ├── main_window.py      la ventana
│       └── panels/             portada, documentos, elementos, inspector, página, salida, sellos, progreso
├── tests/                      más de 400 tests
└── build/                      iconos, spec de PyInstaller y scripts
```

### Separación de responsabilidades

| Pieza | Responsabilidad | Depende de |
|---|---|---|
| `PDFEngine` | abrir, medir, renderizar, insertar imágenes y texto, guardar | PyMuPDF |
| `PlacementEngine` | coordenadas, escalado, anclas, conversiones, rotaciones | nada |
| `BatchProcessor` | cola, errores, progreso, cancelación | `PDFEngine` |
| `TemplateManager` | presets, persistencia, importar/exportar | nada |
| `AppController` | estado de la aplicación y operaciones | los anteriores |
| Interfaz | mostrar y emitir señales | `AppController` |

La regla que sostiene todo: **`core/` y `services/` no importan Qt**, y la
interfaz **no manipula PDFs**. Por eso el 100 % de la lógica delicada se puede
probar sin abrir una ventana, y por eso se puede añadir una CLI o una carpeta
vigilada más adelante sin tocar el núcleo.

### Preparado para lo que viene

La arquitectura deja sitio, sin complicar esta versión, para: firma digital con
certificado `.p12`/`.pfx`, PAdES, certificados del almacén de Windows o del
Keychain, QR y códigos de barras, numeración automática, OCR, detección
automática de la zona de firma, reglas por nombre de archivo, CLI y carpeta
vigilada. Los puntos de extensión son `Element` (nuevos tipos de elemento),
`PDFEngine.stamp_page` (nuevas formas de escribir) y `BatchProcessor` (nuevas
fuentes de trabajo).

---

## Tests

```bash
python -m pytest tests -q            # todo
python -m pytest tests -v            # con el nombre de cada caso
python -m pytest tests/test_stamp_accuracy.py -v   # el que más importa
```

| Archivo | Qué comprueba |
|---|---|
| `test_stamp_accuracy.py` | que el sello acaba **exactamente** donde se colocó, midiendo píxeles del PDF generado, en A4, Letter, rotaciones 90/180/270 y CropBox recortado; y que solo se sella la página pedida |
| `test_placement.py` | los invariantes de ida y vuelta del `PlacementEngine`, las nueve anclas y los dos modos de tamaño |
| `test_preservation.py` | texto, vectores, marcadores, enlaces, metadatos, que no se rasteriza y que no se incrustan fuentes de más |
| `test_batch.py` | que un PDF roto, cifrado o inexistente no tumba el lote; cancelación; política de página |
| `test_naming.py` | que el original nunca se sobrescribe, colisiones, saneado de nombres |
| `test_core_misc.py` | unidades, variables, página del elemento y migración de plantillas antiguas, tratamiento de imágenes |
| `test_services.py` | ajustes, biblioteca, plantillas, historial y registro |
| `test_signature_import.py` | detección en macOS y Windows, transparencias, duplicados, archivos protegidos y errores de escritura |
| `test_ui_integration.py` | que el lienzo coincide con el motor, que el sello solo se dibuja en su página, deshacer, arrastrar y soltar, y un lote completo desde la interfaz |

---

## Generar el ejecutable

Ejecuta cada script en el sistema de destino, desde la raíz del proyecto.
Instala las herramientas con `python -m pip install -r requirements-dev.txt`
en el entorno virtual. Los paquetes y sus sumas SHA-256 quedan en `build/out`.

El flujo [Aplicaciones de escritorio](.github/workflows/build.yml) prueba y
empaqueta la aplicación en Windows, Linux y macOS. Se activa desde GitHub
Actions, en solicitudes de incorporación y al subir etiquetas `v*`. Cada
ejecutable admite `--smoke-test` para comprobar el arranque en un perfil
temporal. El flujo guarda los paquetes como artefactos de la ejecución.

### Linux

```bash
./build/build_linux.sh
```

El script ejecuta las pruebas, construye la aplicación con PyInstaller,
comprueba que arranca y genera un archivo `.tar.gz` para la arquitectura local.

### Windows

```powershell
.\build\build_windows.ps1              # carpeta con el .exe + .zip
.\build\build_windows.ps1 -OneFile     # un único .exe
.\build\build_windows.ps1 -SkipTests
.\build\build_windows.ps1 -Force       # cierra la app si está abierta
```

El resultado queda en `build\out`.

Si la compilación anterior está abierta, Windows mantiene bloqueados su `.exe` y
sus DLL y no se puede sobrescribir. El script lo detecta, te dice qué proceso
es, le pide que se cierre y espera; con `-Force` lo termina sin preguntar.

Por defecto se compila en modo carpeta porque un único ejecutable tiene que
descomprimir todo el framework en una carpeta temporal **en cada arranque**, lo
que añade varios segundos de espera cada vez.

Windows SmartScreen avisará la primera vez porque el ejecutable no está firmado.
Para evitarlo hace falta un certificado de firma de código y `signtool.exe`.

### macOS

```bash
./build/build_macos.sh                 # Firma Masiva PDF.app
./build/build_macos.sh --dmg           # también un .dmg
./build/build_macos.sh --universal     # intenta universal2
```

Sin certificado de desarrollador se firma «ad hoc», suficiente para el mismo
equipo. Para repartirla, define `CODESIGN_IDENTITY` con tu Developer ID y
notariza:

```bash
export CODESIGN_IDENTITY="Developer ID Application: Tu Nombre (XXXXXXXXXX)"
./build/build_macos.sh --dmg
xcrun notarytool submit --wait build/out/*.dmg --keychain-profile <perfil>
xcrun stapler staple "build/out/Firma Masiva PDF.app"
```

Para un binario `universal2` de verdad hacen falta ruedas universales de todas
las dependencias; PyMuPDF publica ruedas por arquitectura, así que lo habitual
es compilar en cada máquina o unir los dos binarios con `lipo`.

---

## Solución de problemas

**«El PDF está protegido con contraseña.»** El documento está cifrado y no se
puede abrir sin la contraseña. El lote continúa con el resto y el error queda en
la lista y en el registro.

**Un documento aparece con «Error» al añadirlo.** No es un PDF válido o está
dañado. Puedes quitarlo de la lista con `Supr`.

**El sello se sale de la página.** La franja inferior del visor avisa con
«⚠ sobresale de la página». Antes de exportar, la aplicación comprueba
automáticamente la configuración de todos los documentos.

**Un documento se ha omitido.** No tiene la página que pedías. Haz clic derecho
sobre el sello y, dentro de *Aplicar en página*, elige *Usar la última
disponible* en lugar de omitirlo.

**El sello no se ve al cambiar de página.** Es lo correcto: cada elemento se
aplica a una sola página. La franja inferior del visor indica en cuál, y al
seleccionar el elemento en la lista de capas el visor salta a su página.

**La firma escaneada sale con un recuadro blanco.** Usa *Sin fondo* en la
tarjeta *Imagen* y ajusta la tolerancia mirando la previsualización. Nunca
modifica tu archivo original.

**Los archivos de salida son grandes.** Baja la resolución máxima del sello en
*Configuración*. Ten en cuenta que reducir obliga a recodificar la imagen y, en
firmas con transparencia, a veces el resultado pesa más: a 600 ppp se usa la
vía sin recodificar, que suele ser la más pequeña.

**En macOS dice que no se puede comprobar el desarrollador.** Clic derecho sobre
la aplicación → *Abrir*, solo la primera vez.

**Al recompilar dice «Acceso denegado» sobre los archivos de `build\out`.**
La compilación anterior está abierta y Windows mantiene bloqueados sus
archivos. Ciérrala, o ejecuta el script con `-Force` para que lo haga por ti.
Si no hay ninguna abierta, suele ser el antivirus analizando la carpeta o una
ventana del explorador dentro de ella; el script reintenta varias veces antes
de rendirse.

---

## Licencia

MIT.
