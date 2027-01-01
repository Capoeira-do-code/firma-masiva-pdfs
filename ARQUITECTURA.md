# Decisiones técnicas

Este documento explica **por qué** el código está como está. El README cuenta
qué hace la aplicación; esto cuenta qué se probó, qué no funcionó y qué se
decidió al final. Está escrito para quien vaya a modificar el proyecto.

---

## 1. La regla que sostiene todo

```
core/ y services/  →  no importan Qt
ui/                →  no manipula PDFs
```

`core/` es lógica pura: coordenadas, modelos, motor PDF, lote. `services/` es
persistencia. `ui/` traduce gestos en llamadas al `AppController` y refleja
estado.

Consecuencias prácticas:

- El 100 % de la lógica delicada se prueba sin abrir una ventana. Los 319 tests
  tardan 45 segundos.
- Añadir una CLI o una carpeta vigilada no obliga a tocar el núcleo.
- Un error de interfaz no puede corromper un PDF, porque la interfaz no escribe
  PDFs.

Si en el futuro hace falta romper esta regla, probablemente la respuesta
correcta sea otra: mover la lógica al núcleo y dejar que la interfaz la llame.

---

## 2. El problema central: que el sello caiga donde el usuario lo pone

Es el requisito del que depende que la aplicación sirva para algo. Se resolvió
con cuatro decisiones encadenadas.

### 2.1 La escena mide en puntos PDF

`QGraphicsScene` usa como unidad **el punto del documento**, no el píxel. El
zoom es únicamente la transformación de la vista (`QGraphicsView.setTransform`).

Por eso el rectángulo del sello en el lienzo **es** el rectángulo que recibe
`PlacementEngine`: no hay ninguna conversión de píxeles de pantalla por el
camino, así que el resultado no puede depender del monitor, del zoom ni de la
densidad de la pantalla.

Lo que sí debe medir igual en pantalla a cualquier zoom son las asas y los
contornos. Los items conocen la escala de la vista (`set_view_scale`) y dividen
por ella al dibujar y al calcular el área sensible al ratón.

### 2.2 Una sola autoridad, con inversa

`PlacementEngine` traduce en los dos sentidos:

- `resolve(placement, page) -> Rect` — se usa **al dibujar el lienzo y al
  estampar el PDF**. La misma función en los dos sitios.
- `apply_rect(placement, rect, page) -> Placement` — la inversa, se usa al
  arrastrar.

Los dos invariantes están cubiertos por tests sobre los 2 modos × 9 anclas ×
5 geometrías de página:

```
resolve(apply_rect(r)) == r
apply_rect(resolve(p)) == p
```

El segundo es el que garantiza que arrastrar el sello no lo descoloca poco a
poco por acumulación de redondeos.

### 2.3 Los dos espacios de coordenadas

| | Origen | Rotación | Tamaño | Quién lo usa |
|---|---|---|---|---|
| **Visual** | arriba-izquierda del CropBox | aplicada | `page.rect` | lienzo, `PlacementEngine`, usuario |
| **Sin rotar** | arriba-izquierda del CropBox | **no** aplicada | CropBox | solo dentro de `PDFEngine` |

El usuario y el lienzo viven siempre en el espacio visual. `PDFEngine` es el
único que baja al otro.

### 2.4 Lo que se descubrió midiendo

Todo esto se determinó experimentalmente, insertando un marcador asimétrico
(rojo con banda verde arriba y azul a la izquierda), rasterizando el resultado y
localizando los píxeles. No se dio nada por supuesto.

**`insert_image` no es consciente de la rotación de la página.** Un rectángulo
en coordenadas de `page.rect` se interpreta en el espacio sin rotar, y después
`/Rotate` lo gira junto con la página. La traducción correcta es:

```python
rect_sin_rotar = rect_visual * page.derotation_matrix
rotate         = (rotacion_de_pagina - giro_del_sello) % 360
```

El signo de `rotate` es **antihorario**, igual que en Pillow. Ese detalle es
deliberado: las dos rutas de escritura (PyMuPDF y Pillow) comparten convenio, de
modo que no hay forma de equivocarse al pasar de una a otra.

**PyMuPDF coloca mal el contenido cuando la página tiene a la vez `/Rotate` y un
CropBox distinto del MediaBox.** Con `cropbox=(40,50,555,790)` y `/Rotate 90`,
el desplazamiento medido no coincide con lo que indica `derotation_matrix`: el
contenido aparece desviado por el hueco inferior y el hueco izquierdo del
CropBox. Se midió con dos CropBox distintos para descartar casualidad.

La solución es escribir con la página **temporalmente a 0 grados** y restaurar
la rotación después (`PDFEngine._writing_unrotated`). Se captura la matriz de
derotación con la rotación original, que es geométricamente correcta, y se
escribe por la ruta que sí es exacta. Verificado en las 12 combinaciones
(3 CropBox × 4 rotaciones), tanto para imágenes como para texto. El `/Rotate`
del archivo guardado queda intacto y el original nunca se toca porque siempre
se guarda en otra ruta.

**`show_pdf_page` con un ángulo libre reescala el contenido** en lugar de tratar
el rectángulo como la caja previa al giro. Por eso el giro libre del texto se
aplica **dentro** de la baldosa (con `morph` alrededor de su centro) y la
baldosa se coloca con un ángulo múltiplo de 90, que es la ruta verificada.

### 2.5 Cómo se verifica

`tests/test_stamp_accuracy.py` genera el PDF, lo rasteriza y **mide píxeles**
para comprobar que el sello está donde el motor dijo, con tolerancia de 1,5 pt
(medio milímetro: por debajo del grosor de un trazo de bolígrafo y por encima
del ruido de rasterizar).

Además del sitio, comprueba la **orientación**: el marcador es asimétrico, así
que un error de signo o un espejado se detectan, no solo un desplazamiento.

---

## 3. Una página por elemento

Un elemento se estampa en **una sola página**: primera, última o un número
concreto. No hay ámbitos múltiples ("todas", "pares", "impares") a propósito.

El motivo no es simplificar el código, es que eran la vía más fácil de acabar
con la firma repetida donde no se quería, y en un lote de cientos de documentos
eso no se detecta hasta que ya está hecho. Quien necesite la firma en dos
páginas añade dos elementos, que se ven en la lista de capas y se pueden
desactivar por separado.

Dos consecuencias en el código:

- `PageResolution` tiene un `index` que es `int | None`, y un `indices` que
  devuelve una tupla de cero o un elemento. Lo segundo existe solo para que el
  motor PDF recorra las páginas con un bucle sin distinguir el caso vacío.
- `PageSelection.from_dict` **migra** las plantillas guardadas con el modelo
  anterior en lugar de descartarlas: `all` y `odd` pasan a la primera página,
  `even` a la página 2, y una expresión libre al primer número que contenga
  (o a la última página si decía "ultima"). Quedarse sin presets al actualizar
  sería peor que la traducción aproximada.

La navegación y el destino son independientes. `PagesPanel` resuelve la
página con la misma política que usa la exportación. Si una firma está en
otra hoja, el usuario decide si quiere verla o moverla. La longitud del PDF
más corto se mantiene en `DocumentsModel` para mostrar la política de páginas
ausentes cuando resulta pertinente.

`MainWindow` distingue entre añadir y editar a partir de la selección del
controlador. Cada inserción crea un elemento en la hoja visible. La lista
reutiliza las vistas previas del lienzo. `QuickPlacement` usa
`PlacementEngine` tanto para los nueve destinos como para redimensionar.
El deslizador previsualiza mientras se arrastra y guarda un solo cambio
al soltar. La posición exacta se conserva en los ajustes avanzados.

`MainMenuBar` comparte las acciones de menú y teclado. Al cambiar de idioma
reconstruye los menús de la misma barra nativa. Los campos de texto usan
su propia selección e historial durante la edición.

---

## 4. Cómo se guarda la posición

Nunca en píxeles. Dos modos, ambos independientes del dispositivo:

| Modo | Qué guarda | Cuándo es mejor |
|---|---|---|
| `RELATIVE` | el **centro** como fracción de la página | documentos del mismo tipo |
| `ANCHOR` | ancla (9 opciones) + márgenes reales en puntos | mezcla de A4, Letter y escaneos |

Se guarda el **centro** y no la esquina porque es lo que sobrevive mejor a los
cambios de tamaño del elemento y porque simplifica la rotación, que siempre es
alrededor del centro.

El **tamaño** se guarda por defecto en puntos absolutos (`SizeMode.ABSOLUTE`):
una firma de 35 mm debe medir 35 mm tanto en A4 como en Letter, y escalarla con
la página la deformaría. Quien prefiera lo contrario tiene `SizeMode.RELATIVE`.

Cambiar de modo **no mueve el elemento**: `convert_position_mode` resuelve la
posición actual, cambia el modo y vuelve a aplicar el mismo rectángulo.

---

## 5. Texto

### 5.1 El texto es vectorial, no una imagen

Se escribe con las fuentes del PDF, así que sigue siendo seleccionable y
buscable en el resultado. Hay un test que lo comprueba con `search_for`.

### 5.2 El tamaño lo manda la tipografía

Para un elemento de texto, la caja guardada es solo una caché: al estampar, el
tamaño se recalcula con las métricas de la fuente. Motivo: si el texto contiene
`{filename}`, su longitud cambia en cada documento del lote. Si mandara la caja,
el texto saldría estirado o comprimido según el nombre del archivo. Mandando la
tipografía, «11 pt» significa 11 pt siempre, y un texto anclado a la derecha
crece hacia la izquierda como debe.

Arrastrar una esquina de un texto cambia el **tamaño de letra**, no la caja
(`AppController._rescale_text`), para que lo que se ve y lo que se guarda no se
contradigan.

### 5.3 Fuentes estándar frente a fuentes incrustadas

Aquí estaba escondido el problema de rendimiento más grande del proyecto.

`pymupdf.TextWriter` **incrusta un subconjunto de fuente**, unos **26 KB por
página sellada**. Un sello de fecha en un documento de tres páginas ocupaba
100 KB; con 500 documentos, 50 MB de fuentes duplicadas.

Las catorce fuentes estándar del PDF no se incrustan, pero solo cubren Latin-1.
La solución es elegir según el texto:

```python
try:
    text.encode("latin-1")   # -> page.insert_text, no incrusta
except UnicodeEncodeError:
    ...                      # -> TextWriter, incrusta pero lo representa todo
```

Latin-1 cubre todo el español (`ñ`, acentos, `¿`, `¡`, `ª`, `º`, `·`). Quedan
fuera el símbolo del euro, el guion largo y los alfabetos no latinos, que usan
automáticamente la otra ruta. Hay tests que fijan los dos comportamientos,
incluido uno que comprueba que el euro sobrevive.

Además, las baldosas de texto se **reutilizan** entre las páginas del mismo
documento (`tile_cache`), para no duplicar recursos.

Resultado medido: **100 KB → 3,6 KB**.

---

## 6. Imágenes

### 6.1 Dos caminos, y el bueno es el que no toca nada

- **Sin pérdidas**: si no hace falta tratar la imagen (opacidad 100 %, sin
  eliminar fondo, giro múltiplo de 90), se entregan los **bytes originales**.
- **Con tratamiento**: solo cuando el usuario pide algo que lo exige, y entonces
  en PNG, que tampoco pierde calidad. La única operación que remuestrea es el
  giro libre.

### 6.2 Reducir la resolución puede hacer el archivo más grande

Se midió que bajar una firma de 1400 px a 709 px **aumentaba** el PDF de
12,9 KB a 30,3 KB. El remuestreo suaviza los bordes del canal alfa y genera
muchos valores intermedios, lo que estropea la compresión.

Por eso `PASSTHROUGH_SLACK = 2.5`: solo se reduce cuando la imagen es
desproporcionada de verdad (un escaneo a 1200 ppp para un sello de 45 mm), donde
sí manda el número de píxeles. En el resto de los casos gana la vía sin
recodificar, que además es la de mayor calidad. Es un caso poco intuitivo en el
que la opción más rápida y la de más calidad coinciden.

### 6.3 Opacidad

Se aplica multiplicando el canal alfa. Es la vía portable: `insert_image` no
tiene parámetro de opacidad, y el canal alfa funciona en cualquier visor.

### 6.4 Eliminar el fondo blanco

No destructivo: el archivo original no se toca nunca; el ajuste se aplica sobre
una copia en memoria cada vez que se dibuja o se estampa, y se puede desactivar
en cualquier momento.

El algoritmo trabaja sobre el canal más oscuro de cada píxel (un píxel es fondo
cuando sus tres componentes están cerca del blanco) con una banda de suavizado,
porque un umbral duro deja el borde recortado y dentado, que es exactamente lo
que hace que un sello se vea pegado y artificial.

---

## 7. Rendimiento y memoria

### 7.1 Secuencial a propósito

El lote procesa **un documento a la vez** en un hilo dedicado. Se descartó el
paralelismo: MuPDF serializa internamente buena parte del trabajo, así que un
pool de hilos añade complejidad y riesgo sin ganancia clara. A 42 ms por
documento, 1000 PDFs tardan 42 segundos, que es tiempo de sobra.

La estructura deja sitio para un pool si algún día compensa: `BatchProcessor`
recibe callbacks y no sabe en qué hilo corre.

### 7.2 Memoria acotada por diseño

- Los documentos se abren y cierran uno a uno; nunca hay dos abiertos.
- Los metadatos se leen en segundo plano por grupos de 25, para que soltar 1000
  archivos no genere 1000 tareas ni 1000 señales.
- Las previsualizaciones se generan bajo demanda.
- Las cachés de imágenes (`_BoundedCache`) están acotadas **por número de
  entradas y por bytes**, no solo por entradas: una sola imagen enorme no puede
  llenar la memoria.

Medido: 300 documentos de 12 páginas (83 MB, 3.600 páginas selladas) →
memoria de 57 MB a 59 MB.

Al abrir el importador desde el panel de firmas o la configuración, se lee
`SettingsStore.signature_sources`. Guarda los identificadores de aplicaciones
habilitadas y las rutas de las carpetas elegidas. Primero se inspecciona el
nivel superior de cada carpeta personalizada. Después se buscan los perfiles
habilitados de Foxit, Adobe, Nitro o PDF-XChange según la plataforma. Una
selección manual se limita a las rutas elegidas en esa operación.
`services/signature_import.py` busca en rutas conocidas, prepara las imágenes
y compara las huellas de los PNG. Una búsqueda admite hasta 128 archivos,
48 páginas y 48 MiB de imágenes preparadas. El motor dibuja cada página con
un máximo de cuatro millones de píxeles. La biblioteca solo escribe las
imágenes seleccionadas y actualiza el índice una vez. Si el guardado falla,
descarta las copias nuevas y conserva los archivos anteriores.

### 7.3 Que la interfaz no se congele

El controlador usa un `QThreadPool` con un único hilo para serializar el
acceso a PyMuPDF. Las tareas `QRunnable` de exportación y prueba tienen la
prioridad más alta. Les siguen las vistas previas, que pueden adelantarse
a los grupos de metadatos pendientes. La búsqueda de archivos y la consulta
de actualizaciones usan el grupo general de Qt.

Al vaciar la cola se cancela la importación y se descartan sus resultados
pendientes. La exportación espera a que se termine de leer toda la selección.
Al cerrar durante un lote se pide la cancelación y se comprueba con un
temporizador cuándo termina la escritura del documento en curso.

**Tokens de renderizado.** Cada petición lleva un número creciente y la vista
solo acepta el más alto. Sin esto, mover el zoom rápido hace que llegue un
resultado viejo *después* del nuevo y se pinte una imagen desfasada. Además hay
un retardo de 130 ms al soltar el zoom: mover la rueda diez veces lanza un
rasterizado, no diez.

**Copia de la imagen.** `QImage` no duplica el buffer que recibe, así que se
llama a `copy()`: sin eso la imagen apuntaría a memoria que PyMuPDF puede
liberar, y el resultado serían píxeles corruptos o un cierre inesperado.

---

## 8. Que los originales no se estropeen nunca

Cuatro barreras independientes:

1. Los documentos se abren solo para leer y **siempre se guardan en otra ruta**.
   Nunca se usa el guardado incremental.
2. `OutputNamer.plan` **rechaza** cualquier destino que coincida con el origen,
   incluso con la política de sobrescritura activada. Hay un test para cada
   caso.
3. La escritura es **atómica**: primero a un temporal en la carpeta de destino y
   después se renombra. Un fallo a mitad no deja un PDF truncado con el nombre
   bueno. Hay un test que lo comprueba.
4. La política por defecto ante un nombre ocupado es **añadir `(1)`**, nunca
   sobrescribir. Sobrescribir existe, pero hay que elegirlo expresamente y el
   panel lo advierte.

Además, dos documentos distintos del mismo lote no pueden acabar en el mismo
archivo: `OutputNamer` reserva los nombres asignados. Sin esto, una plantilla
sin `{filename}` (por ejemplo `sellado_{date}`) haría que cada documento pisara
al anterior y el usuario acabaría con un solo archivo.

---

## 9. Que el botón principal no mienta

`AppController.blocking_problems()` devuelve solo lo que **el usuario tiene que
resolver**: faltan documentos, falta un elemento, falta la imagen de un sello o
un texto está vacío.

La carpeta de destino **no** está ahí, y es deliberado. Un botón apagado sin
explicación es indistinguible de una aplicación estropeada, y la carpeta no es
un requisito previo real: es un dato que se puede pedir en el momento. Al pulsar
*Firmar y exportar*, si falta la carpeta se abre el diálogo; si el usuario
cancela, no pasa nada más.

La comprobación completa —que la carpeta exista y se pueda escribir de verdad—
se hace en `start_batch`, justo antes de empezar, con
`BatchProcessor.validate()`. Ahí es donde importa: mejor descubrirlo antes del
primer documento que a mitad de quinientos.

---

## 10. Que un error no tumbe el lote

`BatchProcessor._process_one` captura **todo**: errores de dominio, `OSError` y
cualquier excepción inesperada. Cada fallo se anota con un mensaje comprensible
y se pasa al siguiente documento.

Los errores de dominio (`core/errors.py`) llevan el mensaje en español ya
redactado, porque acaban directamente en la lista de errores que ve el usuario.
`classify_os_error` traduce los códigos del sistema (permisos, archivo
bloqueado, ruta demasiado larga, disco lleno) mirando `errno` y, en Windows,
`winerror`, porque los mismos fallos llegan con códigos distintos según la
plataforma.

Las páginas que no existen **no son un error**: `PageResolution` distingue las
páginas válidas de las que se quedaron fuera, y el usuario elige entre omitir el
documento, usar su última página o aplicar solo donde exista.

Cancelar es cooperativo: se marca una bandera que el procesador consulta **entre
documentos**, de modo que el archivo que se está escribiendo termina de
escribirse bien.

---

## 11. Deshacer por instantáneas

En lugar de un comando por propiedad (mover, redimensionar, girar, opacidad,
texto, fuente, páginas…), se guarda una **instantánea serializada** del elemento
antes y después. Deshacer es volver a poner la anterior.

No es solo menos código: hace **imposible** que un comando olvide restaurar un
campo, que es el error típico de los comandos específicos y el que deja el
documento en un estado raro.

Los comandos se apilan **una vez por gesto completo**, no en cada movimiento del
ratón: `Ctrl+Z` deshace «mover el sello», no doscientos micro-desplazamientos.
Los deslizadores emiten vista previa mientras se arrastran y confirman al
soltarse. Escribir texto se fusiona con `mergeWith` para no generar un paso por
tecla.

---

## 12. Interfaz

### 12.1 Una sola ventana

Los diálogos se reservan para tareas puntuales que piden concentración (ajustar
el fondo de una firma, revisar errores, preferencias). El progreso y el
resultado son una **capa** sobre la ventana, no un diálogo modal: el usuario
sigue viendo su trabajo detrás.

Las confirmaciones usan un aviso breve que se va solo, en lugar de un diálogo
que obliga a hacer clic en Aceptar.

En macOS con Qt 6.9 o posterior, `ui/window_chrome.py` integra la barra
de título en la cabecera y conserva los botones nativos. En los demás
entornos se mantiene el marco del sistema.

El menú **Tutorial** y el atajo **F1** abren una guía con ocho temas que
puede permanecer visible durante la edición. Las capturas en español se
guardan en `stamper/ui/assets/tutorial/`. Para los demás idiomas,
`ui/tutorial_capture.py` las genera en un proceso independiente al abrir la guía
y las deja en la caché por versión, idioma y tema. Para actualizar las capturas
incluidas tras cambiar los controles, ejecuta
`python build/capture_tutorial.py light` y `python build/capture_tutorial.py dark`
desde la raíz del proyecto. El script utiliza un perfil temporal y datos
de ejemplo para reproducir los pasos en la propia interfaz.

Al cambiar el idioma se reconstruyen
los controles y se conserva la instancia de `AppController`, incluida la pila
de deshacer. `ui/i18n.py` lee los textos base de `ui/translations.py` y carga
bajo demanda el JSON de `ui/locales/` correspondiente al idioma activo. Si
falta una entrada se usa la inglesa o, en su defecto, el original español.
El selector de `ui/language_dialog.py` usa los nombres y códigos registrados
en `languages.py`. Qt determina la dirección de lectura y el visor del PDF
conserva su orientación.

Para añadir un idioma, registra el código y los nombres en `languages.py`,
copia un catálogo a `ui/locales/<código>.json` y traduce sus valores.
Conserva las claves, las variables de formato, los atajos y los filtros.
`python -m pytest tests/test_languages.py` comprueba estas condiciones.
Setuptools y PyInstaller incluyen automáticamente los archivos JSON.

### 12.2 Tema

Todo el aspecto sale de un diccionario de colores y una plantilla QSS. No hay
colores escritos a mano repartidos por los widgets, así que cambiar de tema es
recalcular la hoja y aplicarla. El tema «sistema» sigue de verdad al sistema
operativo y reacciona a `colorSchemeChanged` sin reiniciar.

### 12.3 Iconos

Son trazados SVG dentro del propio código, rasterizados al color y al tamaño que
toque. Tres ventajas prácticas: el repositorio no lleva binarios, se adaptan
solos al tema, y en pantallas Retina se dibujan a la resolución real sin verse
borrosos.

El icono del ejecutable se genera del mismo SVG (`build/make_icon.py`).
En macOS el dibujo ocupa 824 de los 1024 píxeles de la imagen, con un margen
transparente de 100 píxeles a cada lado. El icono de la ventana y el archivo
ICNS comparten esta proporción.

### 12.4 El texto del lienzo lo dibuja el motor del PDF

El lienzo no usa las fuentes de Qt para previsualizar un sello de texto: pide al
`PDFEngine` que lo rasterice. Al venir del mismo motor que escribirá el PDF, la
tipografía del editor y la del resultado no pueden separarse.

### 12.5 Escalado de pantalla

`PassThrough` en la política de redondeo: sin esto, al 125 % o al 150 % Qt
escala a un entero y después el sistema vuelve a escalar, y la interfaz se ve
con un punto de desenfoque.

Las páginas se rasterizan a `zoom × densidad_real`, de modo que en Retina cada
píxel de la imagen cae sobre un píxel físico. Hay un límite de 42 megapíxeles
para que un zoom muy alto sobre un A3 no intente rasterizar cientos.

---

## 13. Persistencia

JSON en la carpeta del sistema operativo, no `QSettings`. En Windows `QSettings`
escribe en el registro; aquí interesa que la configuración sea un archivo
visible, copiable y respaldable, y que se pueda probar sin Qt.

Escritura atómica y lectura tolerante: un JSON corrupto se aparta con extensión
`.corrupto` y se arranca limpio, en lugar de mostrar un error incomprensible en
cada inicio.

**Los sellos se copian** a la carpeta de datos en lugar de guardar solo la ruta.
Así la biblioteca sigue funcionando cuando el usuario mueve, renombra o borra el
PNG original, que es lo que acaba pasando siempre con un archivo suelto en
Descargas.

**Una plantilla por archivo** en lugar de un índice único: se pueden copiar,
enviar y respaldar sueltas, y un archivo corrupto no se lleva por delante las
demás. Las plantillas referencian los sellos por identificador **y** por ruta,
de modo que una plantilla traída de otro equipo puede resolverse por
identificador si existe o por la ruta si no, y avisa en lugar de fallar en
silencio a mitad de un lote.

`FIRMA_MASIVA_HOME` redirige todo a otra carpeta: lo usan los tests y permite
una instalación portable.

---

## 14. Empaquetado

**Modo carpeta, no un solo archivo.** Un único ejecutable tiene que descomprimir
unos 150 MB en una carpeta temporal **en cada arranque**, lo que añade varios
segundos de espera cada vez que el usuario abre el programa. El script de
Windows genera además un `.zip`, y ofrece `-OneFile` para quien prefiera el
archivo único.

En Linux se distribuye la carpeta en un `.tar.gz` que conserva los permisos de
ejecución. En macOS se empaqueta el `.app` en un ZIP. Los tres scripts generan
una suma SHA-256 junto al paquete.

**Excluir Qt a mano.** El gancho de PySide6 incluye por defecto prácticamente
todo el framework: QtWebEngine solo son más de 150 MB. La aplicación necesita
únicamente QtCore, QtGui, QtWidgets y QtSvg. El `spec` excluye el resto por
nombre de módulo **y** filtra las bibliotecas nativas por nombre de archivo,
porque PyInstaller a veces conserva la biblioteca aunque se excluya el módulo.

**stderr no es un error.** PyInstaller y pytest escriben su registro normal en
stderr, y PowerShell con `ErrorActionPreference = "Stop"` convierte eso en un
fallo aunque el programa termine bien. El script envuelve las llamadas en
`Invoke-Native` y solo mira el **código de salida**. Es el tipo de detalle que
hace que una compilación correcta parezca fallida.

**macOS** usa firma ad hoc si no hay certificado (suficiente para el mismo
equipo) y acepta `CODESIGN_IDENTITY` para firmar con un Developer ID.
`entitlements.plist` pide los permisos mínimos: **no** se solicita red, cámara,
micrófono ni ubicación.

---

## 15. Puntos de extensión

Para lo que el proyecto deja preparado sin implementarlo todavía:

| Qué | Dónde engancharlo |
|---|---|
| Nuevo tipo de sello (QR, código de barras, numeración) | subclase de `Element` + una rama en `PDFEngine.stamp_page` |
| Firma digital con certificado, PAdES | un servicio nuevo junto a `PDFEngine`, invocado por `BatchProcessor` después de estampar |
| CLI | `core/` y `services/` ya no dependen de Qt: basta un `argparse` que monte `BatchProcessor` |
| Carpeta vigilada | un observador que alimente `BatchProcessor` con rutas nuevas |
| OCR, detección de la zona de firma | un analizador que devuelva un `Placement`; el resto del flujo no cambia |
| Reglas por nombre de archivo | una capa sobre `Template` que elija la plantilla por documento |

Lo que **no** conviene hacer: añadir lógica de PDF en la interfaz, o guardar
coordenadas en píxeles. Las dos cosas rompen las garantías que sostienen el
resto.
