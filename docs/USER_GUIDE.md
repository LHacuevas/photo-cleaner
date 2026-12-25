# Photo Cleaner: guía de usuario

Photo Cleaner sirve para revisar y limpiar archivos de fotos grandes guardados en tu ordenador: ver las fotos una a una, marcar favoritas, descartar las que sobran, girarlas y encontrar duplicados. Todo funciona en local, en tu navegador, sin subir nada a internet.

La interfaz está en inglés. En esta guía los textos de botones y mensajes aparecen tal como se ven en pantalla (por ejemplo **Scan Folder**), con su explicación en castellano.

> **Lo más importante:** la aplicación nunca borra una foto de forma definitiva. «Borrar» mueve la foto a la subcarpeta `cancellate/`, de donde se puede recuperar. Vaciar esa carpeta lo haces tú, a mano, cuando quieras.

---

## 1. Requisitos y arranque

### Qué necesitas instalar (una sola vez)

| Programa | Para qué | Cómo |
| --- | --- | --- |
| Python 3.12 | El servidor de la aplicación (backend) | <https://www.python.org/downloads/>, marcando «Add Python to PATH» |
| Node.js 20 o superior | La interfaz web (frontend) | <https://nodejs.org/> |
| FFmpeg | Generar miniaturas y versiones web | `winget install Gyan.FFmpeg` |

La aplicación busca FFmpeg en el PATH, en la carpeta de paquetes de winget y en `C:\Program Files\FFmpeg\bin`. Si lo tienes en otro sitio, copia `backend/.env.example` como `backend/.env` y descomenta esta línea con tu ruta:

```ini
PHOTO_CLEANER_FFMPEG=C:/ffmpeg/bin/ffmpeg.exe
```

### Arrancar

Haz doble clic en **`start.bat`**, en la carpeta principal del proyecto. Desde PowerShell, entra en esa carpeta y escribe `.\start.bat` (no `start` a secas: es otro comando de Windows, que pide un `FilePath`).

El script no te pide ningún dato; la carpeta de fotos se elige después, dentro de la aplicación. Lo que hace es:

1. Crea el entorno de Python `.venv` si no existe.
2. Instala o actualiza las dependencias (la primera vez tarda unos minutos).
3. Abre dos ventanas: **Photo Cleaner Backend** (servidor en <http://127.0.0.1:8000>) y **Photo Cleaner Frontend** (interfaz en <http://localhost:3000>). Déjalas abiertas mientras uses la aplicación; la ventana de `start.bat` ya se puede cerrar.

El navegador se abre solo en <http://localhost:3000>. Si no, ábrelo tú.

Para comprobar que todo va bien, abre <http://127.0.0.1:8000/api/health>. Debe responder `"database": "connected"` y `"ffmpeg": "available"`.

Para **cerrar** la aplicación, cierra las dos ventanas de consola (backend y frontend).

---

## 2. Primeros pasos

### Escanear una carpeta

En la pantalla de inicio, en el recuadro **Start New Project**:

1. Pulsa **Browse…** y navega hasta la carpeta. Empieza en Imágenes, Escritorio, tu carpeta de usuario y las unidades, y abajo indica cuántas fotos hay en la carpeta abierta. Pulsa **Select this folder**. También puedes escribir o pegar la ruta completa, por ejemplo `C:\Fotos\Vacaciones2024` (sirve la de «Copiar como ruta» del Explorador, con comillas).

   El Explorador muestra algunas carpetas traducidas: «Imatges» o «Imágenes» es en realidad `C:\Users\<tu usuario>\Pictures`. Un nombre suelto como `Imatges` no es una ruta completa y se rechaza.
2. Marca **Include subfolders** si quieres incluir también las fotos de sus subcarpetas (a cualquier profundidad).
3. Pulsa **Scan Folder** (o `Intro`).

El escaneo solo registra los archivos, así que termina enseguida y te lleva a la galería. Un aviso arriba a la derecha resume el resultado: fotos totales (**Photos**), nuevas (**New**) y, si las hay, las que ya no están en el disco (**No longer on disk (removed)**). La fecha, la cámara, la resolución y los datos para detectar duplicados se calculan después, **en segundo plano**, usando todos los núcleos del procesador.

Cada carpeta escaneada aparece en **Recent Projects** en la pantalla de inicio. Haz clic en su tarjeta para volver a abrirla.

### Volver a escanear

Puedes escanear la misma carpeta tantas veces como quieras:

- Las fotos nuevas se añaden.
- Las fotos que ya no existen en el disco (porque las has movido o borrado tú) se olvidan.
- Tus favoritas y descartes se mantienen.

La misma carpeta escrita con otras mayúsculas o con una barra final se reconoce como el mismo proyecto. Si escaneas una carpeta que contiene otra ya escaneada (con **Include subfolders**), las fotos que ya estaban en el proyecto de la subcarpeta se omiten: cada foto pertenece a un solo proyecto.

### Subcarpetas que crea la aplicación

Al escanear, Photo Cleaner crea cuatro subcarpetas dentro de la carpeta de fotos. Sus nombres están en italiano a propósito, para mantener la compatibilidad con archivos ya organizados así:

| Carpeta | Significado | Contenido |
| --- | --- | --- |
| `thumbs/` | miniaturas | Miniaturas de 300 px por el lado largo |
| `web/` | versiones web | Copias reducidas a 2048 px por el lado largo |
| `cancellate/` | **borradas** | Papelera: las fotos descartadas, con sus miniaturas, versiones web y copias de favoritas |
| `preferite/` | **favoritas** | Una **copia** de cada foto marcada como favorita (el original no se mueve) |

Las fotos de subcarpetas conservan su ruta relativa dentro de estas carpetas. Ejemplo:

```text
Vacaciones2024/
├── IMG_001.jpg               # original
├── playa/IMG_050.jpg         # original en una subcarpeta
├── thumbs/
│   ├── IMG_001.jpg
│   └── playa/IMG_050.jpg
├── web/
│   └── IMG_001.jpg
├── preferite/
│   └── playa/IMG_050.jpg     # copia de una favorita
└── cancellate/               # papelera
    ├── IMG_007.jpg           # foto descartada
    ├── thumbs/IMG_007.jpg
    ├── web/IMG_007.jpg
    └── preferite/            # (si la descartada era favorita)
```

Al escanear con **Include subfolders**, cualquier carpeta llamada `thumbs`, `web`, `cancellate` o `preferite` se ignora, esté donde esté. No uses esos nombres para tus propias carpetas de fotos.

---

## 3. La galería

La galería muestra una foto grande, una barra de botones arriba y, abajo, una tira de miniaturas y una barra temporal. Las fotos se ordenan por nombre de archivo (incluida la subcarpeta) o por fecha (ver «Barra temporal») y la navegación da la vuelta: después de la última viene la primera.

### Botones de la barra superior

| Botón | Qué hace |
| --- | --- |
| **Back** | Vuelve a la pantalla de inicio |
| **Generate Thumbnails** | Genera las miniaturas que falten (solo aparece mientras a alguna foto le falte la miniatura) |
| **Find Duplicates** | Abre la revisión de duplicados (ver sección 4) |
| **Map** | Abre el mapa de fotos centrado en la foto actual si tiene GPS (ver sección 5); tecla `M` |
| **Favorites** | Muestra solo las favoritas (el botón queda resaltado con borde ámbar); otra pulsación vuelve a mostrar todas |
| Estrella (**Favorite (F)**) | Marca o desmarca la foto como favorita |
| Flecha circular (**Rotate 90 deg (R)**) | Gira la foto 90° en el sentido de las agujas del reloj |
| Espejo (**Flip Horizontal (H)**) | Voltea la foto horizontalmente |
| Monitor (**Generate Web Version**) | Genera las versiones web que falten de toda la carpeta, menos las de las fotos de WhatsApp, que ya vienen comprimidas |
| Imagen (**Generate Thumbnails**) | Igual que el botón de texto anterior, siempre visible |
| **Web** / **Original** | Cambia entre la versión web y el original (solo si existe versión web) |
| Papelera (**Delete (D or Del)**) | Descarta la foto (la mueve a `cancellate/`) |

Debajo del nombre de la carpeta, una barra muestra tu posición (`125 / 3400`). Mientras se generan miniaturas o versiones web aparece también el estado de la tarea y su porcentaje (por ejemplo `Task running (45%)`); al terminar, la galería se actualiza sola.

### Tira de miniaturas

La tira muestra una página de miniaturas: tantas como caben a lo ancho. Las flechas `‹` `›` de sus extremos y la rueda del ratón sobre la tira pasan de página **sin cambiar la foto que estás viendo**; haz clic en una miniatura para abrirla. Debajo de `›` se ve qué fotos muestra la página (por ejemplo `37–54`) y, si la foto actual ha quedado fuera, un botón con una diana para volver a ella. Al avanzar con `←` `→` la tira pasa de página sola cuando la foto actual llega al borde.

Con el teclado, `Re Pág` / `Av Pág` saltan una página entera de fotos (y abren la foto correspondiente); `Inicio` / `Fin` van a la primera y a la última.

### Barra temporal

Bajo la tira hay una barra que representa toda la carpeta (o el filtro activo):

- **Name / Date**, a la izquierda, elige el orden de la galería. Con **Date** las fotos se ordenan por fecha de captura y las que no tienen fecha van al final (tramo rayado «No date»). La elección se recuerda en este navegador, y al cambiarla sigues viendo la misma foto.
- Con el orden por fecha, la barra marca dónde empieza cada año, cada mes o cada día, según el periodo que abarquen las fotos (años si son más de dos, días si son menos de dos meses).
- Al pasar el ratón por encima o arrastrar, aparece la miniatura, la fecha y el nombre de la foto que hay en ese punto. Al hacer clic o soltar, se abre esa foto.
- La raya azul es la foto actual; el tramo azul claro, la página que muestra la tira de miniaturas.
- A la derecha se ve la fecha de la foto actual.

Cada foto ocupa el mismo ancho en la barra, así que los periodos con muchas fotos ocupan más espacio que los periodos con pocas.

### Ver la foto

- **Rueda del ratón** sobre la foto: zoom (hasta 8×).
- **Arrastrar** con el ratón cuando hay zoom: mover la imagen.
- El zoom se reinicia al cambiar de foto.
- Las flechas laterales grandes, o `←` y `→`, pasan a la foto anterior o siguiente.

Si la foto tiene versión web, la galería muestra **la versión web por defecto**, porque carga mucho más rápido. Pulsa `V` o el botón **Web** / **Original** para ver el original.

**Lupa.** El botón de la lupa (o `L`) la activa: al pasar el ratón por la foto aparece una lente que amplía ese punto, para ver de un vistazo si está enfocada, movida o con los ojos cerrados. Con la lupa activada, la rueda del ratón (o `+`/`-`) cambia el aumento de la lente (de 1,5× a 12×) en lugar de hacer zoom. La lupa se queda activada, con su aumento, para la próxima vez. El aumento se cuenta sobre la foto tal como se ve en pantalla: con la versión web la lente se ve más borrosa que con el original (`V`).

### Por dónde ibas

La galería recuerda la última foto que viste de cada carpeta. Al volver a abrirla continúa en esa foto y lo avisa en una barra azul: **Continuing where you left off: photo N of M**. **Start from the first photo** (o `Inicio`) va a la primera. En la pantalla de inicio, cada proyecto muestra **At N / M**.

- Solo cuenta la carpeta entera: lo que ves con un filtro (favoritas, mapa, fotos cercanas) no mueve la marca.
- Si la foto donde ibas ya no está (la descartaste), continúa en la misma posición de la lista.
- La marca se guarda en este navegador; en otro navegador u otro PC se empieza por la primera foto.

### Panel de información

A la izquierda de la foto hay un panel con:

- Nombre del archivo y qué estás viendo (**Showing: Web version** u **Original**).
- **Resolution** (resolución) y **Size** (tamaño en disco) de la versión mostrada.
- **Camera** (modelo de cámara), **Lens** (objetivo) y **Date** (fecha de la toma), si la foto los tiene. Si la foto no guarda la fecha (WhatsApp la borra al enviar), se toma del nombre del archivo: `IMG_20260116_195017` da día y hora; `IMG-20260116-WA0003` solo el día, y la hora se toma de la fecha del archivo si es del mismo día (si no, queda a las 00:00). Lo mismo con los vídeos (`VID_…`) y las capturas (`Screenshot_2021-04-11-09-18-31…`), también en el catálogo del archivo.
- **Location** (coordenadas GPS) con un minimapa y tres acciones: **View on map** (abre la foto en el mapa de fotos), **Nearby photos** (muestra en la galería las fotos tomadas a menos de 1 km) y **Open in OpenStreetMap** (pestaña nueva). Solo aparece si la foto tiene GPS.

El botón **Hide** pliega el panel y **Info** lo vuelve a desplegar.

Si justo después de escanear ves `Resolution: ? x ?` y falta la fecha o la cámara, es que el análisis en segundo plano aún no ha llegado a esa foto. Pasa a otra foto y vuelve en unos segundos.

### Favoritas

Pulsa `F`, `*` o la estrella. La foto se marca y se copia a `preferite/`. Si la desmarcas, se borra esa copia (el original no se toca). En la tira de miniaturas, las favoritas llevan una estrella.

Para revisar **solo las favoritas**, pulsa **Favorites** en la barra superior. Una barra amarilla indica el filtro y **Show all** lo quita. Si desmarcas una foto mientras estás en esta vista, desaparece de la lista. El filtro se combina con los del mapa: por ejemplo, **Nearby photos** con **Favorites** activo muestra solo las favoritas cercanas.

### Descartar (borrar) y deshacer

Pulsa `D`, `Supr` o la papelera. La foto se mueve a `cancellate/` junto con su miniatura, su versión web y su copia en `preferite/`, si las tiene. **No se pide confirmación.**

En el panel de información aparece el aviso «*nombre* moved to cancellate.» con el botón **Undo** (deshacer), que devuelve la foto a su sitio. El aviso se ve aunque el panel esté plegado. Solo se puede deshacer **el último** descarte.

Para recuperar una foto descartada antes, consulta [Preguntas frecuentes](#10-preguntas-frecuentes-y-problemas).

### Rotar y voltear

`R` gira 90° a la derecha y `H` voltea en horizontal. Para girar a la izquierda, pulsa `R` tres veces. Estas operaciones **no pierden calidad**:

- **JPEG:** no se tocan los píxeles. Solo se cambia la etiqueta EXIF de orientación; la fecha, el GPS y los datos de la cámara se conservan.
- **PNG, BMP, TIFF, GIF (no animado) y WebP sin pérdida:** se vuelve a guardar el archivo con exactamente los mismos píxeles, conservando el perfil de color y los metadatos.
- **WebP con pérdida, imágenes animadas, TIFF con compresión JPEG, HEIC y RAW:** no se pueden girar. Aparece un mensaje de error y el archivo no se toca.

Si la foto es favorita, su copia en `preferite/` se gira igual. La miniatura y la versión web se regeneran girados.

### Selección múltiple y acciones por lotes

En la tira de miniaturas, **Ctrl+clic** marca o desmarca una foto (aparece «OK» sobre ella). Con al menos una seleccionada, aparece una barra con el número de fotos seleccionadas (por ejemplo `12 of 3400 selected`) y tres botones:

- **Favorite:** marca todas como favoritas.
- **Delete:** las descarta todas. Pide confirmación («Move N photos to cancellate?»).
- **Clear:** quita la selección.

Para seleccionar fotos de otras páginas, pasa de página en la tira: la selección se mantiene.

### Avisos

Los mensajes (resultados, errores) aparecen como avisos en la **esquina superior derecha**. Desaparecen solos (los de error duran más) o se cierran con la ✕.

---

## 4. Buscar duplicados

Pulsa **Find Duplicates** en la galería. Photo Cleaner busca fotos casi idénticas: copias exactas, la misma foto a otro tamaño o con otra compresión, y ráfagas muy parecidas. Usa una «huella» visual de cada foto, así que reconoce la misma foto aunque esté guardada con otra orientación.

### Cómo funciona

1. Si el análisis de la carpeta aún no ha terminado, verás **Analyzing photos for similarities...** con un porcentaje. Espera a que termine.
2. Las fotos se agrupan por parecido. Solo se muestran los grupos **sin revisar**.
3. Si no hay ninguno, verás **No Similar Photos Found**.

### Revisar cada grupo

Cada grupo muestra sus fotos enteras, repartidas en la pantalla para que se vean lo más grandes posible, en tarjetas numeradas con nombre, resolución y tamaño. Cada tarjeta tiene su propio botón **Web** / **Original** si existe versión web.

Sobre cada foto hay siempre una etiqueta con sus megapíxeles comparados con la mayor del grupo: verde **Largest** para la más grande, naranja si es algo menor y roja (por ejemplo «1.9 MP · 16% of largest») si tiene menos de la mitad de píxeles. Si la foto es de WhatsApp (por su carpeta o por su nombre) y no tiene datos EXIF, aparece además **WhatsApp · no EXIF**; si no es de WhatsApp, pero es pequeña (lado largo de 1600 px o menos) y tampoco tiene EXIF, aparece **WhatsApp? · no EXIF**, porque suele ser una copia reenviada.

**Original y copia de WhatsApp en el mismo grupo.** Una franja amarilla encima de las fotos dice qué número es el original con EXIF (fecha, cámara, GPS) y cuál la copia comprimida, y el original lleva la etiqueta verde **Original · EXIF**. Si solo tienes seleccionada la copia, la franja se pone roja: con `0` te quedarías con la copia y borrarías el original. Una foto que conserva su EXIF cuenta como original aunque esté en una carpeta de WhatsApp.

Para elegir la foto que te quedas, pulsa su número (`1` a `9`) o haz clic en la tarjeta o en su casilla. Puedes elegir varias. Después:

| Botón / tecla | Qué hace |
| --- | --- |
| **Keep selected, delete others** / `0` | Descarta las **no** seleccionadas (te quedas con las seleccionadas) |
| **Delete selected** / `Supr` | Descarta las seleccionadas |
| **Skip group** / `S` | Da el grupo por revisado **sin borrar nada** |
| **Previous** / **Next**, `←` / `→` | Cambia de grupo sin marcarlo como revisado |
| `Esc` | Quita la selección |
| **Loupe** / `L` | Activa o desactiva la lupa (ver abajo) |

**Lupa.** Con la lupa activada, al pasar el ratón por una foto aparece una lente en **todas** las fotos del grupo, sobre el mismo punto. Así comparas el mismo detalle (enfoque, ruido, compresión, ojos cerrados...) a la vez. La rueda del ratón o `+`/`-` cambian el aumento, de 1,5× a 12×. El aumento se cuenta sobre la foto tal como se ve en pantalla, así que una copia de menor resolución se ve más borrosa en la lente que el original.

Al borrar no se pide confirmación: pasas directamente al grupo siguiente y cada foto borrada vuela, encogiéndose, hasta un panel en la esquina superior derecha. Allí se marca un momento con un check, que luego desaparece, y se queda 5 segundos con su número y su color original, junto a «Deleted 1, 3» y el botón **Undo** (o la tecla `Z`). Si deshaces, vuelves a ese grupo con la misma selección y no se toca nada. Si no, al acabar el plazo las fotos se mueven a `cancellate/`, como en la galería, y el grupo queda revisado. Si sales de la pantalla o cierras la pestaña dentro de esos 5 segundos, el borrado se hace igualmente.

Después del último grupo aparece «All groups reviewed!», con el botón para volver a la galería (y aún puedes deshacer el último borrado).

### Qué conviene saber

- **«Skip» es definitivo:** las fotos de un grupo revisado (por borrado o por **Skip**) no se vuelven a proponer como duplicados. Si quieres dejar un grupo para más tarde, usa **Next** o `→`.
- Los grupos que dejas sin revisar se guardan y se muestran la próxima vez, salvo que entre medias vuelvas a escanear y la carpeta tenga fotos nuevas o eliminadas: en ese caso los grupos pendientes se descartan y se recalculan con todas las fotos actuales. Los grupos ya revisados no se ven afectados.
- Las teclas `1`–`9` solo llegan a las nueve primeras fotos del grupo. Para las demás, haz clic.

---

## 5. Mapa y búsqueda por posición

Las fotos con coordenadas GPS se pueden ver sobre un mapa y filtrar por el lugar donde se tomaron. Abre el mapa con el botón **Map** de la galería o con la tecla `M`.

### El mapa de fotos

- Las fotos cercanas se agrupan en círculos con un número (*clusters*). Haz zoom o clic sobre ellos para separarlas. Funciona con decenas de miles de fotos.
- Cada punto azul es una foto. Al hacer clic se ve su miniatura, el nombre y la fecha, y el botón **Open in gallery** la abre en la galería.
- Arriba se indica cuántas fotos tienen ubicación. Las que no tienen GPS (o aún no se han analizado tras el escaneo) no aparecen.
- **Gallery** vuelve a la galería.

### Buscar por zona

1. Pulsa **Select area** (el cursor pasa a ser una cruz) y arrastra sobre el mapa para dibujar un rectángulo. O pulsa **Use visible area** para usar todo lo que se ve en pantalla.
2. Abajo aparece cuántas fotos hay dentro de la zona.
3. **Open in gallery** abre la galería con **solo esas fotos**. Una barra naranja indica el filtro activo; **Back to map** vuelve al mapa y **Show all** quita el filtro.

Funciona también con zonas que cruzan el meridiano de 180° (por ejemplo, el Pacífico).

### Fotos cercanas

En el panel de información de una foto con GPS, **Nearby photos** muestra en la galería las fotos tomadas a menos de **1 km**. En la barra del filtro puedes cambiar el radio (0,2, 1, 5, 25 o 100 km). La galería se abre en la misma foto desde la que partiste.

### Buscar un lugar por su nombre

Escribe un lugar en el buscador del mapa (por ejemplo «Granada» o «Marrakech») y pulsa la lupa. Aparece una lista de coincidencias; al elegir una, el mapa vuela hasta ella. Después puedes usar **Use visible area** para ver sus fotos.

Esta búsqueda usa **Nominatim**, el buscador de OpenStreetMap. Lo que escribes se envía a internet (a través del backend); tus fotos y sus coordenadas, no. Sin conexión, la búsqueda muestra un aviso y el resto del mapa con las fotos sigue funcionando, aunque sin fondo de mapa.

---

## 6. Atajos de teclado

Pulsa `?` en cualquier momento para ver la ayuda de atajos (`Esc` la cierra).

| Dónde | Tecla | Acción |
| --- | --- | --- |
| Inicio | `Intro` | Escanear la ruta escrita (**Scan Folder**) |
| Galería | `←` / `→` | Foto anterior / siguiente |
| Galería | `Re Pág` / `Av Pág` | Retroceder / avanzar una página de miniaturas |
| Galería | `Inicio` / `Fin` | Primera / última foto |
| Galería | Rueda sobre la tira | Pasar página de miniaturas (sin cambiar de foto) |
| Galería | `F` o `*` | Marcar o desmarcar favorita |
| Galería | `D` o `Supr` | Descartar la foto (sin confirmación) |
| Galería | `R` | Girar 90° a la derecha |
| Galería | `H` | Voltear en horizontal |
| Galería | `V` | Cambiar entre versión web y original |
| Galería | `M` | Abrir la foto en el mapa |
| Galería | `L` | Activar o desactivar la lupa |
| Galería | `+` / `-` o rueda | Aumento de la lupa (con la lupa activada) |
| Galería | `Ctrl+clic` en una miniatura | Seleccionar o deseleccionar para acciones por lotes |
| Galería | Rueda / arrastrar | Zoom / mover la imagen ampliada |
| Duplicados | `1`–`9` | Seleccionar o deseleccionar la foto con ese número |
| Duplicados | `←` / `→` | Grupo anterior / siguiente |
| Duplicados | `S` | Saltar el grupo (queda como revisado) |
| General | `?` / `Esc` | Abrir / cerrar la ayuda de atajos |

---

## 7. Formatos compatibles

| Formato | Extensiones | Se ve en la galería | Miniaturas y web | Girar / voltear | Duplicados y metadatos |
| --- | --- | --- | --- | --- | --- |
| JPEG | `.jpg`, `.jpeg` | Sí | Sí (FFmpeg) | Sí, sin tocar píxeles | Sí |
| PNG | `.png` | Sí | Sí (FFmpeg) | Sí, sin pérdida | Sí |
| GIF | `.gif` | Sí | Sí (FFmpeg) | Solo no animados | Sí (primer fotograma) |
| BMP | `.bmp` | Sí | Sí (FFmpeg) | Sí, sin pérdida | Sí |
| TIFF | `.tif`, `.tiff` | Sí, como vista previa JPEG | Sí, en JPEG (sin FFmpeg) | Sí, sin pérdida, salvo TIFF con compresión JPEG | Sí |
| WebP | `.webp` | Sí | Sí (FFmpeg) | Solo WebP sin pérdida | Sí |
| HEIC / HEIF | `.heic`, `.heif` | Sí, como vista previa JPEG | Sí, en JPEG (sin FFmpeg) | No | Sí |
| RAW | `.cr2`, `.cr3`, `.nef`, `.arw`, `.dng`, `.orf`, `.rw2`, `.raf` | Sí, con la vista previa JPEG incrustada en el archivo | Sí, en JPEG (sin FFmpeg) | No | Sí (sobre la vista previa) |

Notas:

- **TIFF, HEIC y RAW:** el navegador no sabe mostrarlos, así que la aplicación genera al vuelo una vista previa JPEG de hasta 2048 px. En RAW se usa la vista previa que guarda la cámara dentro del archivo, que puede tener menos resolución que el sensor. Con estos formatos, **Original** también muestra esa vista previa, no el archivo real. Sus miniaturas y versiones web son JPEG, aunque conserven el nombre original (por ejemplo `thumbs/IMG_001.HEIC`).
- **Los demás formatos conservan su formato** en miniaturas y versiones web (un PNG da una miniatura PNG).

---

## 8. Consejos para archivos grandes

- **Primero las miniaturas.** Sin miniaturas, la tira de abajo carga los originales completos, lo que es lento con fotos grandes y muy lento con TIFF, HEIC o RAW. Pulsa **Generate Thumbnails** nada más escanear.
- **Después, las versiones web.** Con originales de muchos megapíxeles, el botón del monitor (**Generate Web Version**) crea copias de 2048 px por el lado largo (nunca se amplía una foto más pequeña). La galería las usa por defecto y la navegación es mucho más fluida. En la interfaz solo existe este tamaño: no hay selector de calidad ni de tamaño. **Las fotos de WhatsApp no tienen versión web**: ya vienen comprimidas, así que siempre se ve la normal. Cuentan como tales las que están en una carpeta con «WhatsApp» en el nombre (o en cualquiera de sus subcarpetas) y las que se llaman como las nombra WhatsApp (`IMG-20230512-WA0007.jpg`). Las que ya tenían versión web de antes la conservan.
- **Las tareas se pueden interrumpir.** Si cierras la aplicación a mitad de una generación, al volver a pulsar el botón solo se procesan las que falten. Lo mismo pasa con el análisis: se reanuda al volver a escanear la carpeta o al abrir **Find Duplicates**.
- **Espacio en disco.** Las versiones web y las copias de `preferite/` ocupan espacio extra. Las miniaturas ocupan poco.
- **Metadatos en las versiones web.** Las versiones web en JPEG conservan los datos EXIF del original (fecha, cámara y **ubicación GPS**). Tenlo en cuenta antes de compartirlas. Las versiones web de PNG, WebP y GIF no llevan EXIF; las miniaturas tampoco, a propósito.
- **Fechas de archivo.** Las versiones web y las copias de `preferite/` tienen las mismas fechas de archivo que el original (modificación y, en Windows, también creación), así que ordenar por fecha en el Explorador da el mismo orden. Rotar o voltear una foto tampoco cambia sus fechas de archivo.
- **Proyectos por carpeta.** Cada ruta escaneada es un proyecto. Si mueves o renombras la carpeta principal, escanea la nueva ruta: se creará un proyecto nuevo (el antiguo seguirá en la lista).
- **Repetir el análisis tras actualizar la aplicación.** Las versiones nuevas pueden analizar mejor (por ejemplo, la detección de duplicados que tiene en cuenta la orientación o la lectura del objetivo). Para volver a analizar fotos ya indexadas, abre una consola en la carpeta `backend` y ejecuta:

  ```bat
  ..\.venv\Scripts\python.exe reanalyze.py
  REM o solo algunos proyectos, por número:
  ..\.venv\Scripts\python.exe reanalyze.py 3 7
  ```

  El número de proyecto aparece en la dirección de la galería (`/gallery/3`). Es mejor hacerlo con la aplicación cerrada. El script descarta los grupos de duplicados pendientes (no revisados), así que el siguiente **Find Duplicates** reagrupa con los datos nuevos. Los grupos ya revisados no se vuelven a proponer.

### Catalogar y comparar discos

`catalog.py` registra qué hay en cada disco (fotos, vídeos y cualquier otro archivo), identificando cada archivo por su contenido y no por su nombre ni su carpeta. Sirve para comprobar si dos discos de copia de seguridad tienen lo mismo aunque estén organizados de forma distinta.

- **Solo lectura.** No escribe nada en el disco. Lo único que crea son los informes, en `backend\informes\`.
- **Cada disco se reconoce por su número de serie**, aunque cambie de letra. La primera vez hay que darle un nombre.
- **Se puede interrumpir** con Ctrl+C. Al relanzarlo, lo que ya está catalogado y no ha cambiado no se vuelve a leer. Procesa unos 150-230 MB/s con 8 hilos: 600 GB tardan entre 45 minutos y una hora en un SSD USB, algo más en un disco duro. Si un disco duro va lento, prueba con `--hilos 4`.
- **Avisa si el disco va por USB 2.0.** Entonces no pasa de unos 40 MB/s. Si el disco y el puerto son USB 3, casi siempre es el cable (muchos cables USB-C solo son USB 2.0) o un conector que no entra hasta el fondo.
- **El PC no se suspende mientras escanea**, aunque dejes de usarlo; la pantalla sí se puede apagar. Cerrar la tapa o pulsar el botón de encendido sí lo suspende, y el escaneo se queda parado hasta que vuelvas. Si aun así se suspende al apagarse la pantalla, añade `--pantalla-encendida`.
- **Puedes reorganizar carpetas.** Si mueves carpetas dentro del mismo disco, el siguiente escaneo reconoce los archivos movidos (mismo nombre, tamaño y fecha de modificación, y ya no están en la ruta antigua) y no los vuelve a leer. Una copia sí se vuelve a leer, porque el original sigue donde estaba.
- **Miniaturas en el PC.** De cada foto se guarda una miniatura de 300 px en `backend\catalog_cache\` (unos 2 GB por cada 100.000 fotos), para revisar el archivo con los discos desconectados. Para guardarlas en otro sitio, usa `PHOTO_CLEANER_CATALOG_CACHE` en `backend\.env`.
- **Historial.** Cada `escanear`, `comparar` y `cobertura` queda apuntado (cuándo, qué discos, cuánto tardó, cómo acabó y sus números), también si lo interrumpes. Lo ves en `estado` (las 10 últimas; `--ultimas 30` para más) y en la pantalla **Archive catalog**, que además genera las órdenes con un botón para copiarlas.
- **No uses el botón «Scan» de la aplicación con los discos de archivo.** Crea carpetas de trabajo dentro del disco y mueve los descartes, así que el disco dejaría de ser igual a su pareja.

```bat
cd backend
..\.venv\Scripts\python.exe catalog.py escanear E:\ --nombre "WD 4TB azul"
..\.venv\Scripts\python.exe catalog.py escanear F:\ --nombre "Seagate 2TB"
..\.venv\Scripts\python.exe catalog.py comparar "WD 4TB azul" "Seagate 2TB"
REM si las fotos están en carpetas distintas de cada disco:
..\.venv\Scripts\python.exe catalog.py comparar "WD 4TB azul" "Seagate 2TB" --en-a Fotos --en-b "Backup\Fotos"
..\.venv\Scripts\python.exe catalog.py estado --una-copia
```

`comparar` indica cuántos archivos hay en los dos discos y cuántos solo en uno, y deja un CSV para Excel con cada diferencia. Cuando puede, el CSV lo explica: «misma ruta pero contenido distinto», o «hay una versión de la misma foto» si se trata de la misma foto recomprimida.

Al comparar dos discos enteros, `comparar` también dice **dónde** están las diferencias: a qué carpeta del otro disco corresponde cada carpeta principal (por ejemplo `Fotos  ->  Todas las fotos`) y las carpetas con más archivos que solo están en un disco, marcando las que faltan enteras en el otro (`<- no está en el otro disco`).

**Para verlo mejor, la pantalla Compare** (en **Archive catalog**, botón **Compare disks**) muestra la comparación carpeta a carpeta:

- Las carpetas son las del primer disco. Con el botón ⇆ se intercambian, para ver lo que tiene el otro.
- **On …?**: barra verde (también está en el otro disco, en cualquier carpeta), roja (solo en este) y ámbar (vacíos, dañados o ilegibles).
- **Its content on … is in**: la carpeta del otro disco que tiene su contenido, aunque se llame distinto. Es la carpeta más concreta que reúne al menos el 80 % de lo que el otro disco tiene de ella; el porcentaje aparece si no es el 100 %. «not on …» quiere decir que el otro disco no tiene nada de esa carpeta.
- Las columnas **Size** y **Only here** dan también el tamaño (lo que solo está en este disco), y el botón **Copy** muestra una estimación de lo que se copiaría; la cifra exacta sale en el diálogo.
- **Files** abre los archivos de esa carpeta **y de sus subcarpetas** que no están bien en el otro disco (cada uno dice en qué subcarpeta está), en miniaturas (**Photos**) o en lista (**List**), con la explicación de cada uno. Arriba se elige qué ver: **Only here** (lo que falta en el otro disco, lo primero), **Empty or damaged**, **Gone**, con cuántos son y cuánto ocupan. Si dice «hay una versión de la misma foto (más pequeña…)», el otro disco tiene la foto recomprimida: **el original bueno es el de este disco**.
- **Al hacer clic en una foto se ven las dos versiones lado a lado**: la de este disco y la del otro (la misma o la otra versión), con su ruta y su tamaño. Las flechas ← → pasan a la siguiente; Esc cierra.
- **Abrir en el Explorador** (icono de carpeta 📂): junto a cada carpeta de un disco y junto a su pareja en el otro, y en cada fila de **Archive catalog**, abre esa carpeta en el Explorador de Windows; en el visor de fotos, **Show in folder** abre la carpeta con la foto ya seleccionada. Solo con el disco conectado (si no, el icono sale apagado). Si la carpeta aún no existe en ese disco, abre la más cercana que sí exista.
- **No hace falta conectar los discos para ver las fotos**: las miniaturas (300 px) están en el PC desde el escaneo. Si el disco está conectado, se ve la foto a tamaño completo (salvo formatos que el navegador no abre, como HEIC o RAW, que se quedan en miniatura).
- **«name differs»** junto a una carpeta: en el otro disco su contenido está en una carpeta que se llama distinto (pasa el ratón por encima para ver el nombre).
- **Discos conectados:** en **Archive catalog**, cada disco indica si está conectado ahora y con qué letra (se reconoce por su número de serie, aunque cambie de letra). Se actualiza solo cada 15 segundos; **Reload** lo comprueba al momento.

### Completar, renombrar y validar desde Compare

Esto **sí escribe en los discos de backup** (es lo único de la aplicación que lo hace), así que hay que tener conectados los discos que intervienen. Las reglas no cambian nunca: **no se sobrescribe ni se borra nada**; lo que estorba se aparta a una carpeta del mismo disco.

- **Copy** (en las carpetas que tienen algo que el otro disco no tiene): copia lo que le falta al otro disco, o a varios (se eligen en el diálogo). Antes de copiar enseña qué va a hacer y adónde va cada archivo (**See where each file goes**).
  - Los archivos van a la **carpeta pareja** del destino, donde ya está el resto de esa carpeta. Si el destino no tiene la carpeta, se crea **con el mismo nombre** en el sitio equivalente.
  - Cada copia se escribe primero como temporal, se vuelve a leer y se compara su huella (sha256) con la del catálogo; solo si coincide recibe su nombre. Conserva la fecha del archivo. Queda apuntada en el catálogo al momento, así que no hace falta volver a escanear.
  - Si el destino tiene **una versión recomprimida** (más pequeña) de la misma foto, el original ocupa su sitio y la pequeña se mueve a `_versiones_reducidas\` en ese disco, con la misma ruta. Si el destino tiene ahí un archivo **vacío o dañado**, se mueve a `_dañados\`. Cuando lo hayas comprobado, esas carpetas se pueden borrar a mano.
  - Si en el destino ya hay **otro archivo distinto con el mismo nombre** (suele ser la misma foto editada o girada), no se copia: aparece como «míralos antes». Míralos con **Files** y, si quieres las dos, marca en el diálogo la casilla para copiarlas como «nombre (2)».
  - No se copian los archivos vacíos, dañados o ilegibles del origen, ni dos veces la misma foto.
  - **Stop after the current file** para la copia; lo copiado queda guardado y al volver a pulsar **Copy** sigue con lo que falta. Si el disco de destino no tiene sitio, no empieza.
- **Repair** (en las carpetas con archivos vacíos o dañados): sustituye cada archivo roto por **la copia buena de otro disco** (se elige cuál en el diálogo). La copia buena es el archivo con el mismo nombre en la carpeta pareja, o en la misma ruta; en cualquier otro sitio del disco solo vale si además tiene exactamente el mismo tamaño (los nombres de cámara como `IMG_7624.JPG` se repiten de un año a otro). El archivo roto se aparta a `_dañados\` en su disco. Si la copia buena no llega bien, el roto vuelve a su sitio.
  - Si la foto rota es una copia de más de una foto que **ese mismo disco tiene entera** en otra carpeta, no se copia nada: solo se aparta la rota.
  - Los que **no tienen copia buena** en ningún sitio se quedan como están, salvo que marques **Clean those up**: entonces los **vacíos (0 bytes) se borran**, porque no hay nada que perder, y los **dañados se apartan** a `_dañados\` (una foto cortada puede conservar media imagen). Revisa `_dañados\` con el botón de carpeta y bórrala tú cuando quieras.
  - Lo apartado en `_dañados\` y `_versiones_reducidas\` ya no cuenta en las comparaciones ni como problema.
- **name differs → renombrar**: al hacer clic se elige qué nombre se queda y en qué disco se cambia. Solo cambia el nombre de la carpeta, no su sitio; el catálogo sigue a sus archivos sin volver a leerlos (y conserva sus marcas de revisado).
- **Validate** aparece cuando la carpeta y su pareja tienen exactamente lo mismo (nada falta en ninguno de los dos y nada está dañado). Marca como revisadas las dos, con todo lo de dentro; queda **validated**. Si después cambia algo en una de ellas, la marca caduca como cualquier otra.
- Cada copia y cada cambio de nombre queda en el historial de la pantalla **Archive catalog** (y en `catalog.py estado`).
- Por defecto solo se ven las carpetas con diferencias, ordenadas de más a menos.
- La primera comparación de un par de discos tarda unos segundos; después va al momento hasta que vuelves a escanear.

### Reducir vídeos (pantalla «Reduce videos»)

Los vídeos del móvil se graban con mucha tasa de bits: un vídeo de 47 s en 1080p ocupa 120 MB y, en H.265, unos 10 MB casi sin diferencia visible. Se abre con **Reduce videos** en Archive catalog, o con el chip **Reduce** de una carpeta en Compare cuando el filtro es **Videos**. Tres pasos:

1. **Find heavy videos**: eliges disco (conectado) y carpeta; lee la cabecera de sus vídeos y lista los que pesan mucho para su resolución, con lo que ocuparían reducidos y en cuántos discos están. Se ordenan pulsando el título de cada columna (por defecto, lo que ahorra cada uno) y **Hide WhatsApp** oculta los vídeos de WhatsApp (ya vienen comprimidos y ganan poco; está marcado al empezar). Marcas los que quieras y **Reduce**: se hacen en el PC con la gráfica Intel (QuickSync; unas 3–4 veces más rápido que la duración del vídeo). **El disco solo se lee.** Se conservan la fecha de grabación, el GPS y la orientación, y se comprueba que el resultado dura lo mismo. Solo se ofrecen `.mp4`, `.mov`, `.m4v` y `.3gp` que no estén ya en H.265.
2. **Choose**: el original y el reducido lado a lado, **sincronizados**: reproducir, pausar o mover la barra en uno hace lo mismo en el otro (el reducido va sin sonido para que no haya eco; se activa con su control de volumen). **Keep the reduced one** o **Keep the original**; **Reduced for all** acepta todos los que quedan. **Delete both** es para un vídeo que no quieres: el reducido se borra del PC y el original se mueve, en el paso 3, a `_papelera\` de cada disco que lo tenga (la vacías tú a mano); Copy ya no lo copia a ningún disco. Puedes cambiar de idea mientras no se haya puesto en ningún disco.
3. **Put the reduced videos on the disks**: en **cada disco conectado que tenga el original**, el original se mueve a `_originales_reemplazados\` de ese disco (no se borra) y el reducido ocupa su sitio con el mismo nombre y fecha, comprobado tras copiarlo. Un disco que no estaba conectado lo recibe la próxima vez (la pantalla dice cuántos le faltan a cada disco).

- El catálogo trata el reducido como **el mismo vídeo** que el original: Compare y la cobertura no los ven como diferencias. **Copy** no copia un original cuyo reducido ya has elegido (pon antes el reducido) y, una vez puesto, copia el reducido.
- **El espacio se libera al borrar `_originales_reemplazados\` y `_papelera\`**, a mano, cuando el reducido esté en todos los discos (y estés seguro de lo que hay en la papelera). Las dos carpetas no cuentan en las comparaciones.
- Lo mejor es reducir **antes de sincronizar** (cuando el vídeo solo está en un disco) o con **los dos discos conectados**, para que todos queden iguales de una vez.
- Para un proyecto del PC: catalógalo (`catalog.py escanear` de esa carpeta, con rol `trabajo`) y redúcelo aquí antes de pasarlo a los backups.

Presta especial atención a:

- **Archivos que no se pueden leer.** Suelen ser el primer aviso de que un disco empieza a fallar.
- **Archivos que han desaparecido** desde el escaneo anterior. El catálogo nunca los olvida: quedan marcados como «falta».
- **Archivos vacíos (0 bytes) y fotos que no se abren.** Suelen ser copias que no se completaron. (Los `.nomedia` del móvil, que le dicen a Android que no enseñe esa carpeta en la galería, y los `.escheck.tmp` están vacíos a propósito: no cuentan como problema ni como diferencia, y no se copian.) Cada escaneo los cuenta y deja la lista en `backend\informes\problemas_<disco>_<fecha>.csv`. Al comparar con otro disco, el CSV dice si allí hay una copia buena (en la misma ruta o con el mismo nombre) para recuperarla.

`estado --una-copia` guarda en un CSV las fotos que solo están en un disco.

### Cobertura: en cuántos discos está cada foto

Con tres discos de backup, comparar de dos en dos se queda corto. `cobertura` mira todos a la vez (por defecto, todos los catalogados menos el del PC) y cuenta las fotos y vídeos distintos que hay en los tres, en dos y en uno solo. También dice cuánto le falta a cada disco para tenerlo todo, que es lo que copiará **Sync disks** (ver más abajo).

```bat
..\.venv\Scripts\python.exe catalog.py cobertura
REM solo algunos discos, o también los archivos que no son fotos ni vídeos:
..\.venv\Scripts\python.exe catalog.py cobertura "WD 4TB azul" "Seagate 2TB" --todos
```

- **Las fotos que están en un solo disco son lo primero que hay que proteger.**
- El CSV (`backend\informes\cobertura_<fecha>.csv`) tiene una fila por cada foto que no está en todos los discos, y una columna por disco con su ruta. Si la copia de un disco no se puede leer o ha desaparecido, la columna lo indica.
- **Los archivos vacíos y las fotos que no se abren no cuentan como fotos:** copiarlas a otro disco solo extendería el daño. Van al final del CSV como «recuperar», con una pista de si otro disco tiene un archivo bueno con el mismo nombre.
- **Si el escaneo de algún disco no ha terminado, `cobertura` te avisa:** lo que aún no se ha leído cuenta como que falta.
- Lo apartado en `_versiones_reducidas\`, `_dañados\`, `_originales_reemplazados\` y `_papelera\` no cuenta.

### Sincronizar los discos (botón «Sync disks»)

Para que todos los discos de backup tengan lo mismo sin ir carpeta a carpeta. Está en **Archive catalog**, botón **Sync disks**. Hace lo mismo que **Copy** de Compare (mismas reglas: carpeta pareja, copia comprobada, nunca sobrescribe ni borra), pero con los discos enteros y todos a la vez.

1. **Cataloga antes cada disco** con `catalog.py escanear` (un disco nuevo, entero; uno ya catalogado, vuelve a escanearlo si lo has tocado fuera de la aplicación). Si un disco tiene cosas que no son fotos (música, películas…), cataloga solo sus carpetas de fotos (`catalog.py escanear D:\Fotos`): lo que no está catalogado no se copia.
2. **Elige qué hace cada disco:**
   - **Gives and receives**: recibe lo que le falta y da lo que solo tiene él.
   - **Gives, receives only favorites**: da lo que solo tiene él y recibe **solo las favoritas**, en las mismas carpetas que en los otros discos. Para un disco pequeño que no puede con todo.
   - **Only gives**: da lo que solo tiene él, pero no recibe nada. Para un disco demasiado pequeño o con mala salud (CrystalDiskInfo).
   - **Left out**: no participa. El del PC y los desconectados empiezan así.
   - **layout reference**: el disco cuya estructura de carpetas se sigue. Lo que se copia sale de él primero, así que las carpetas nuevas quedan como en él.
3. **See what each disk lacks**: compara cada disco con los demás (unos segundos por pareja; con tres discos de 200.000 archivos, alrededor de un minuto) y enseña, para cada disco que recibe, cuántos archivos y cuánto ocupan, de qué disco viene cada uno, su espacio libre y adónde va cada archivo. **No hace falta tener los discos conectados para verlo**, pero sí para copiar.
4. **Copy**: copia disco a disco. **Stop after the current file** la para; al volver a pulsar sigue con lo que falta.

- **Cada foto se copia una sola vez**, del primer disco que la tiene (empezando por el de referencia).
- **Si a un disco le faltan dos versiones de la misma foto** (el original en un disco y una recomprimida en otro), solo se copia la más grande.
- **Si no cabe en un disco, no empieza** (en ninguno) y te dice cuánto falta. Pon ese disco en **Only gives** o haz sitio (por ejemplo, reduciendo vídeos).
- Lo que no se copia se explica en cada disco: vacíos o dañados en el origen, vídeos con una reducción pendiente, nombres ocupados por otro archivo («míralos antes», como en Copy) o un archivo distinto con el mismo nombre que llega de otro disco (vuelve a sincronizar después).
- Al acabar, `catalog.py cobertura` debería decir que todo está en todos los discos. Lo que quede suele ser lo que no se copia a propósito (vacíos, dañados, nombres repetidos): míralo en Compare.
- Cada sincronización queda en el historial de **Archive catalog** y en `catalog.py estado`, con lo copiado a cada disco.

### Pantalla «Archive catalog»: espacio y revisión carpeta a carpeta

En la portada, el botón **Archive catalog** abre los discos catalogados carpeta a carpeta (se elige el disco arriba). No lee los discos, solo el catálogo: funciona con los discos desconectados. Después de escanear un disco con `catalog.py`, pulsa **Reload**.

- **Resumen del disco:** espacio total, fotos y vídeos, tamaño medio por foto, cuántas carpetas has revisado y qué parte de las fotos y vídeos está en todos los discos de backup.
- **Una fila por carpeta**, con todo lo que tiene dentro (subcarpetas incluidas):
  - **Space:** la barra azul es la parte que ocupa dentro de su carpeta madre; así se ve de un vistazo dónde está el espacio.
  - **Photos** y **Avg / photo:** el tamaño medio por foto delata las carpetas de WhatsApp o en baja resolución (medias de unos cientos de KB) frente a los originales de cámara o móvil (varios MB). Ordena por **Avg / photo** para verlas juntas.
  - **Copies:** verde = en todos los discos de backup; ámbar = en algunos; rojo = en un solo disco. Pasa el ratón por encima para ver los números. Cuenta archivos (las copias repetidas dentro del mismo disco cuentan cada una).
  - ⚠ La carpeta tiene archivos ilegibles, vacíos o dañados, o archivos que han desaparecido desde el escaneo anterior.
- **Marca de revisado.** La casilla de cada carpeta marca **sus propios archivos** como revisados (cuando has comprobado que esa carpeta está como quieres y con las copias necesarias). **Una carpeta no cuenta como revisada hasta que lo están todas sus subcarpetas**; las carpetas que solo contienen subcarpetas no tienen casilla propia: el círculo se pone verde cuando todo lo de dentro está revisado. La columna **Reviewed** dice cuántas carpetas de dentro llevas (por ejemplo 5/43).
- **Mark all** marca la carpeta y todo lo que hay dentro (pide confirmación); **Unmark all** lo quita.
- **Si una carpeta cambia después de revisarla** (al volver a escanear aparecen, desaparecen o cambian archivos), la marca pasa a ⚠ **changed** y deja de contar: hay que mirarla otra vez y volver a marcarla.
- **Only not reviewed** oculta lo que ya está revisado, para ver lo que queda.
- Las marcas son de cada disco: revisar «Fotos/Roma» en un disco no marca la carpeta equivalente en otro (las rutas pueden ser distintas). Se guardan en el catálogo; en los discos no se escribe nada.

### Favoritas del archivo

Las favoritas de los discos de backup se marcan **en la foto, no en el archivo**: el catálogo reconoce cada foto por su contenido, así que una favorita marcada mirando un disco es favorita en todos los discos que la tienen, aunque allí esté en otra carpeta o con otro nombre. En los discos no se escribe nada.

- La columna **Favorites** de Archive catalog dice cuántas favoritas tiene cada carpeta y, con la barra, qué parte de sus fotos y vídeos has mirado ya en busca de favoritas (✓ cuando está toda). Al hacer clic se abre la carpeta foto a foto (ver abajo). El resumen de arriba da el total del disco.
- **Look for favorites** abre, foto a foto, la siguiente carpeta que te queda por mirar; **Favorites pending** deja en la tabla solo las que tienen fotos sin mirar.

**Foto a foto, como en un proyecto.** Las fotos antiguas del backup no pasaron por un proyecto, así que se revisan igual que una carpeta del PC:

- La pantalla es la de la galería: la foto grande (del disco si está conectado; si no, su miniatura del PC), el panel de información con cámara, fecha y mapa, la tira de miniaturas y la barra temporal (**Name** / **Date**). Los vídeos se reproducen si el disco está conectado.
- **F** o `*` marca o desmarca favorita. **D** o `Supr` descarta y pasa a la siguiente; la descartada queda tachada en la tira y **Z** o **Undo** la recupera. **D** sobre una descartada te la quedas otra vez.
- **Ctrl+clic** en la tira selecciona varias, para marcarlas favoritas o descartarlas a la vez.
- La **lupa** (`L`, rueda o `+`/`-` para el aumento) funciona igual que en la galería (sección 3). Con el disco desconectado amplía la miniatura, así que se ve borrosa.
- **Similar (N)** abre las **fotos parecidas hechas seguidas** (ráfagas, la misma pose), grupo a grupo, con la pantalla de **Find Duplicates** (sección 4): números `1`–`9` para elegir, **Keep selected, discard others** (`0`), **Discard selected** (`Supr`), **Skip group** (`S`), lupa (`L`) y 5 segundos para deshacer (`Z`). Descartar aquí es lo mismo que **D**: va a la papelera de cada disco al aplicar los cambios. Un grupo resuelto o saltado no se vuelve a proponer en este navegador.
- **Favorites** enseña solo las favoritas; **Subfolders** añade las de las subcarpetas.
- **Grid** pasa a la vista en cuadrícula de la carpeta, donde están **Minimize the rest** y **Apply on the connected disks** (ver abajo). Desde la cuadrícula, **Photo by photo** y **Similar** vuelven aquí.
- **Looked at: next folder** da la carpeta por mirada y abre la siguiente, también foto a foto.

**En la cuadrícula:**

- La **estrella** de cada miniatura la marca o desmarca. Al hacer clic en una foto se ve grande: **F** marca favorita, **← →** pasan de foto, **Esc** cierra.
- **Include subfolders** enseña también las subcarpetas, separadas por título; **Only favorites**, solo las favoritas.
- **Looked at: next folder**: das la carpeta por mirada y pasas a la siguiente que queda. **Not looked at** lo deshace.
- «Mirada» también va en las fotos: si las mismas fotos están en otra carpeta o en otro disco, allí cuentan como miradas.

### Revisar una carpeta: favoritas, descartes y minimizar

La forma de trabajar con una carpeta del archivo:

1. **Marca las favoritas** (estrella o **F**).
2. **Descarta** las repetidas y las que no te gustan: la papelera de la miniatura (aparece al pasar el ratón) o **D** en la foto grande. Se ven en gris con «to the trash»; vuelve a pulsar para quedártela. Para encontrar las repetidas, las fotos **casi iguales hechas seguidas** (ráfagas, la misma pose) llevan debajo una **línea del mismo color**.
3. **Minimize the rest**: las fotos JPEG que no son favoritas (ni descartadas) se reducen en el PC a **3000 px como máximo, calidad 85**, conservando la fecha, el GPS y el resto del EXIF (unos 0,6–0,9 MB en lugar de 2–5 MB). Necesita el disco conectado, porque lee las fotos de él; no escribe nada en él. Las fotos de menos de 300 KB (WhatsApp, cámaras antiguas) y las que no bajarían al menos un 20 % se quedan como están. Salen con «to minimize». **Undo minimize** lo deshace.
4. **Looked at: next folder** y a la siguiente.

**Nada de esto toca los discos hasta que aplicas los cambios.** Arriba de la carpeta, «Not yet on the disks» dice qué falta en cada disco, y **Apply on the connected disks** lo hace:

- La versión pequeña ocupa el sitio de cada original, con el mismo nombre y la misma fecha. El original se mueve a `_originales_reemplazados\` de ese disco.
- Lo descartado se mueve a `_papelera\` de cada disco.
- **No se borra nada**: esas dos carpetas se vacían después con **Free space** (ver más abajo), cuando ya es seguro.
- Se hace **en todos los discos que tienen esas fotos**, también donde la carpeta ya estaba completa y se llama distinto. Un disco desconectado se pone al día la próxima vez: **Sync disks** aplica primero estos cambios en los discos que participan y después copia lo que falta (ya en su versión pequeña).
- Mientras no esté aplicado en ningún disco, todo se puede deshacer. Marcar como favorita una foto minimizada o descartada la deja como estaba.
- Lo descartado ya no se copia a ningún disco ni cuenta en `cobertura`.
- Los **archivos repetidos idénticos** (la misma foto dos veces en el disco) no se resuelven aquí: descartar una descarta la foto entera, en todas sus copias. Para eso está **Free space**.

### Liberar espacio (botón «Free space»)

**Copias idénticas dentro de un disco.** El mismo archivo en dos o más sitios del mismo disco, casi siempre una carpeta entera copiada dos veces (`FaltanPCCurro\2018-Año\2018_Republica checa` y `fotosHD\2018-Año\2018_Republica checa`). En tus discos son unos 40 GB en el Iomega y unos 100 GB en el ScanDisk y en el Seagate.

- Se ven por **grupos de carpetas** que tienen los mismos archivos, de más a menos espacio, con unas miniaturas y cuántos archivos tiene cada carpeta. Elige el disco arriba; **Filter by folder** busca por nombre.
- Marca la carpeta que **se queda** con los archivos. Viene propuesta la que no se llama como una copia («Copia», «Nueva carpeta», «Recolocadas», «FaltanPC», «FotosConEstrella»…) y tiene más archivos; revísala.
- **Keep them there** mueve las otras copias a `_papelera\` de ese disco (con su ruta), y quita las carpetas que se quedan vacías. **Do all as chosen** lo hace con todos los grupos de la lista (o los filtrados).
- **mark them as favorites**: si la carpeta que las pierde era una selección de las mejores («FotosConEstrella», «Mejores», «Imprimir»…), esas fotos quedan como favoritas. Viene marcado cuando el nombre lo sugiere.
- La foto **no se descarta**: sigue en la carpeta elegida, y los otros discos no cambian. Necesita el disco conectado; la lista se ve sin él.
- Un mismo archivo dos veces en la misma carpeta («IMG_1.jpg» e «IMG_1 (2).jpg») se queda con el nombre sin «(2)» ni «copia».

**Vaciar la papelera de cada disco.** Una tarjeta por disco dice qué hay en `_papelera\` y `_originales_reemplazados\`, qué se puede borrar ya y qué tiene que esperar. **Delete … for good** borra de verdad (pide confirmación; no se puede deshacer), solo en un disco conectado y solo lo que es seguro:

- una copia repetida cuya gemela sigue en uso en ese disco;
- algo que descartaste, cuando ningún disco lo tiene ya en uso (los cambios están aplicados en todos);
- un original sustituido por su versión pequeña, cuando ningún disco usa ya el original **y la versión pequeña está al menos en 2 discos** (si solo está en uno, «sync first»).

Lo demás se queda: lo que aún usa otro disco («apply the changes there first») y lo que el catálogo no sabe por qué está allí (puesto a mano). Los dañados apartados (`_dañados\`) no se borran nunca desde aquí.

### Álbum con las favoritas (botón «Album»)

Busca las favoritas de **todos los discos** y copia las que elijas a una carpeta del PC, para hacer un álbum, imprimir o compartir.

- **Filtros:** fechas (**From / To**), **Camera**, **Kind** (fotos o vídeos), **Folder contains** (parte del nombre de la carpeta, en cualquier disco) y **Place**: escribe un lugar, pulsa la lupa y elige; salen las favoritas con GPS dentro de esa zona. La búsqueda del lugar consulta OpenStreetMap con el texto escrito (como en el mapa), nada más.
- Salen todas elegidas; un clic en una la deja fuera (**Choose all / Choose none**).
- Escribe la carpeta del álbum (**name it** la nombra según la búsqueda) y **Copy … to the album**. Cada foto se copia de un disco conectado, en su versión más grande, y se comprueba. Con **names start with the date** se llaman «2019-05-03 10-22-11 IMG_123.jpg» y salen en orden en cualquier programa.
- Las que están en discos desconectados se avisan: conecta el disco y vuelve a copiar; **lo que ya está en la carpeta no se copia otra vez**. Nunca se sobrescribe nada.

### Rescatar fotos dañadas (botón «Rescue»)

Para las fotos dañadas **que no tienen una copia buena en ningún disco**. **Primero prueba Repair** en Compare (coge la copia buena de otro disco si la hay); la página avisa de las que quizá la tengan («Maybe whole»: una foto con el mismo nombre del mismo momento, o en una carpeta del mismo nombre).

Una foto cortada o con parte de los datos machacados aún se ve desde arriba hasta donde empieza el daño, y casi todas las cámaras guardan dentro una vista previa pequeña (160 × 120) de la foto entera. Con eso:

- **sharp + preview**: arriba nítida y, desde donde empieza el daño, la vista previa ampliada (borrosa, pero la foto entera);
- **only the top**: solo la parte nítida, el resto gris (sin vista previa);
- **only its small preview**: no se puede leer nada de la foto; queda la vista previa, ampliada a 640 px.

**Try to rescue** lee del disco (conectado) cada foto dañada y prepara en el PC lo que se puede salvar; no escribe en el disco. Después **mira cada una** (clic para verla grande) y pulsa **Keep** o **Leave**: a veces la vista previa también está dañada (bloques de colores, gris). **Keep the … not left out** se queda con todas las que no has dejado fuera. Lo elegido se pone en los discos con **Apply on the connected disks** (o al sincronizar), en todos los que tienen esa foto dañada: la rescatada ocupa su sitio con el mismo nombre y la dañada se guarda en `_dañados\`, por si algún día aparece una copia buena.

En tus discos: en el Iomega muchas fotos dañadas solo conservan la vista previa (probado con 120 de ellas). En el ScanDisk y el Seagate más de la mitad figuran como **cortadas** y con un tamaño normal de foto de móvil, así que es probable que se salve buena parte de cada una; se verá al rescatarlas, porque esos discos no estaban conectados.

---

## 9. Privacidad

- Todo se hace en tu ordenador: las fotos, la base de datos (`backend/photo_cleaner.db`) y las miniaturas no salen de él.
- El servidor solo escucha en `127.0.0.1`, así que solo tu propio ordenador puede conectarse.
- Puedes abrirlo a tu red local con `PHOTO_CLEANER_HOST=0.0.0.0` en `backend/.env`. **Cuidado:** cualquiera en tu red podría ver fotos de tu disco. No lo hagas en redes que no controlas.
- Conexiones a internet, siempre a OpenStreetMap:
  - **Fondos de mapa** (minimapa del panel de información y pantalla **Map**): se descargan las teselas de la zona que miras.
  - **Búsqueda de lugares** en el mapa: se envía solo el texto que escribes, nunca tus fotos ni sus coordenadas.

---

## 10. Preguntas frecuentes y problemas

**¿Cómo vacío la papelera?**
La aplicación no borra nada de forma definitiva. Cuando estés seguro, borra a mano el contenido de `cancellate/` desde el Explorador de Windows y vuelve a escanear la carpeta para que la aplicación olvide esas fotos.

**¿Cómo recupero una foto descartada hace tiempo?**
**Undo** solo sirve para el último descarte de la galería, y la aplicación no tiene una vista de la papelera desde la que restaurar. Para las demás, muévela a mano desde `cancellate/` a su ubicación original (respetando la subcarpeta) y vuelve a escanear. Aparecerá como foto nueva: si era favorita, tendrás que volver a marcarla. Su miniatura y su versión web se quedan en `cancellate/thumbs/` y `cancellate/web/`; puedes moverlas también o generarlas de nuevo.

**He movido, renombrado o borrado fotos con el Explorador.**
Vuelve a escanear la carpeta. Las que ya no existen se olvidan y las nuevas o renombradas se añaden.

**`/api/health` dice `"ffmpeg": "missing"` o no se generan miniaturas.**
FFmpeg no está instalado o no se encuentra. Instálalo (`winget install Gyan.FFmpeg`) o indica su ruta en `PHOTO_CLEANER_FFMPEG` dentro de `backend/.env`, y **reinicia el backend** (cierra su ventana y vuelve a ejecutar `start.bat`). Sin FFmpeg, la galería sigue funcionando con los originales, y las miniaturas de TIFF, HEIC y RAW se generan igualmente.

**Las fotos no tienen fecha, cámara ni resolución, o no aparecen duplicados.**
El análisis se hace en segundo plano después del escaneo y, con decenas de miles de fotos, tarda un rato. Pasa a otra foto y vuelve. Si cerraste la aplicación antes de que terminara, vuelve a escanear la carpeta o abre **Find Duplicates** para que continúe. Las fotos sin datos EXIF (capturas de pantalla, imágenes de WhatsApp...) no tienen fecha ni cámara. Si un archivo está dañado y no se puede analizar, se vuelve a intentar cada vez que se escanea la carpeta o se abre **Find Duplicates**; no afecta al resto, pero esa foto no entrará en la búsqueda de duplicados.

**Las fotos TIFF, HEIC o RAW van lentas.**
Sin miniaturas ni versión web, cada vista previa se genera al vuelo. Genera las miniaturas y las versiones web: a partir de entonces se usan esos JPEG.

**Al girar una foto sale un error.**
El formato no admite giro sin pérdida (WebP con pérdida, GIF animado, HEIC, RAW...). Consulta la tabla de formatos. El archivo no se ha modificado.

**El puerto 8000 o 3000 está ocupado.**

- Puerto 3000 (frontend): Vite usa automáticamente el siguiente puerto libre (3001...) y abre el navegador en él. No tienes que hacer nada.
- Puerto 8000 (backend): pon otro puerto en `backend/.env`, por ejemplo `PHOTO_CLEANER_PORT=8001`. Como la interfaz busca el backend en el 8000, crea también el archivo `frontend/.env` con `VITE_API_URL=http://127.0.0.1:8001/api`, y vuelve a arrancar con `start.bat`.

**¿Cómo quito un proyecto de «Recent Projects»?**
Desde la interfaz no se puede. La lista es solo un acceso rápido; no afecta a tus fotos.

**Aparece «Something went wrong» o un error inesperado.**
Pulsa **Reload** (recargar) o **Back to Home** (volver al inicio), o recarga la página con `F5`. Si el problema sigue, mira la ventana **Photo Cleaner Backend**: ahí aparecen los errores del servidor.
