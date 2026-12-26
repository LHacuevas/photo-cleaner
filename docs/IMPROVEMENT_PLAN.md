# Plan de mejoras — Photo Cleaner

Plan surgido de la revisión del proyecto (2026-10-04). Se sigue fase a fase; marcar cada punto al terminarlo.

**Diagnóstico:** muchas funcionalidades y bastante documentación, pero hay huecos entre lo que se promete y lo que hace el código. Lo "no destructivo" no se cumplía (rotar/voltear reescribía el original y perdía EXIF), "50.000+ fotos" choca con que la galería carga 1.000, el agrupado de similares es O(n²) y el escaneo bloquea el servidor. Comparar no creaba grupos desde la UI. No hay tests.

---

## Fase 0 — Bugs críticos

- [x] **Rotar/voltear destruía el original** (recodificaba JPEG y perdía todo el EXIF). Ahora el original solo cambia la etiqueta EXIF `Orientation` (sin recodificar) y se transforman `thumbs/` y `web/`. Solo JPEG.
- [x] **`frontend/public/` estaba ignorado** por la regla `public` de Gatsby en `.gitignore`: un clon limpio no arrancaba.
- [x] **Comparar no creaba grupos**: `Compare.js` no llamaba a `similarAPI.group()`. Ahora agrupa si no hay grupos pendientes, muestra solo los no revisados y marca el grupo como revisado al borrar.
- [x] **404 convertidos en 500** por `except Exception` que capturaba `HTTPException`.
- [x] **Tarea de hashes con sesión de BD cerrada** (`similar/analyze`): ahora abre su propia sesión y corre en el threadpool.
- [x] **Grupos duplicados en cada agrupado**: se borran los grupos no revisados antes de reagrupar y se excluyen fotos ya revisadas.
- [x] **"Borrar los demás" con lógica de movimiento distinta**: usa la misma función que el resto (`utils/photo_files.py`) y valida que la foto pertenezca al grupo.
- [x] **Favoritos inconsistentes** (individual copiaba a `preferite/`, lote no): una sola función `set_favorite()`.
- [x] **API expuesta en la LAN** (`0.0.0.0`): por defecto `127.0.0.1`, configurable con `PHOTO_CLEANER_HOST`.

## Fase 1 — Escalabilidad real (50k fotos)

- [x] **No bloquear el event loop**: todos los endpoints son `def` (FastAPI los ejecuta en su threadpool); la cola de tareas usa hilos en vez de `asyncio.create_task`. Se usan hilos y no `ProcessPoolExecutor`: FFmpeg ya es un proceso externo y PIL libera el GIL al decodificar. Medido: `/api/health` responde en 3–50 ms mientras se generan 300 miniaturas.
- [x] **Escaneo en segundo plano**: la petición solo registra archivos (0,13 s para 300 fotos) y devuelve `analysis_task_id`; EXIF, dimensiones y hashes se calculan en paralelo en `utils/analysis.py`.
- [x] **Comparar espera al análisis** antes de agrupar (con progreso); un análisis en curso de la misma carpeta se reutiliza en vez de duplicarse.
- [x] **Agrupado vectorizado**: mismo algoritmo voraz (verificado contra la versión original con tests), pero cada fila es un XOR + popcount en numpy. 50.000 hashes en 1,2 s. Sigue siendo O(n²) en C; si hiciera falta más, ventanas por `date_taken` o BK-tree.
- [x] **Galería**: carga todas las páginas (2.000 por petición, la primera se muestra al llegar); la tira de miniaturas solo pinta ±60 alrededor de la foto actual.
- [x] **`/list` sin tocar disco**: devuelve resúmenes desde la BD; los detalles (EXIF, versión web) se piden con `/get` solo para la foto actual. No hizo falta cambiar el esquema.
- [x] Cerrar imágenes (`with Image.open(...)`).
- [x] SQLite: WAL + `busy_timeout`; ruta absoluta de la BD, configurable con `PHOTO_CLEANER_DATABASE_URL`.
- [ ] Opcional: agrupado sub-cuadrático (BK-tree / ventanas por fecha) y union-find, solo si 1,2 s/50k se queda corto.

## Fase 2 — Calidad de procesamiento de imagen

- [x] Miniaturas y versiones web escaladas por el **lado largo** y **sin ampliar** nunca (filtro `scale` con `min(iw,N)`; FFmpeg 8 aplica la orientación EXIF, comprobado).
- [x] Hashes, ancho y alto calculados sobre la imagen **tal como se ve** (`exif_transpose`): la misma foto guardada con otra orientación se detecta como duplicada. Rotar o voltear recalcula hash y dimensiones.
- [x] `extract_exif` ya no falla en fotos sin EXIF; se extrae `lens_model`.
- [x] **HEIC/HEIF** (`pillow-heif`) y **RAW** (CR2, CR3, NEF, ARW, DNG, ORF, RW2, RAF vía `rawpy`, usando la vista previa incrustada): se escanean, analizan, generan miniaturas y versiones web en JPEG, y se sirven como JPEG al navegador. RAW está probado con un `rawpy` simulado; falta probarlo con archivos reales.
- [x] Rotar/voltear **sin pérdida** también en PNG, BMP, TIFF, GIF y WebP lossless (píxeles exactos; se conservan ICC, EXIF, DPI y textos PNG). Se rechazan WebP con pérdida, imágenes animadas, HEIC y RAW.
- [x] FFmpeg: se busca en `PHOTO_CLEANER_FFMPEG`, luego en el PATH y luego en winget/Program Files, sin versión fija; `/api/health` lo comprueba de verdad (y también la BD).
- [x] Escaneo: extensiones sin distinguir mayúsculas; opción **recursiva** («Include subfolders»), donde `filename` es la ruta relativa y thumbs, web, cancellate y preferite replican las subcarpetas; al reescanear se **olvidan las fotos borradas del disco**.
- [x] `backend/reanalyze.py` sustituye a `update_metadata.py`: vuelve a analizar las fotos ya indexadas. Conviene ejecutarlo una vez sobre el índice existente para tener hashes según la orientación y el objetivo.

## Fase 3 — Deuda técnica

- [x] Cola de tareas: `cancel_task` cancela de verdad (`POST /api/photos/tasks/{id}/cancel`) y las tareas viejas se limpian solas.
- [x] Endpoints `generate-*` síncronos y asíncronos comparten una única implementación.
- [x] Código muerto eliminado: `utils/cache.py`, `utils/query_optimizer.py`, `update_metadata.py`, `compare_hashes`, modelos Pydantic sin uso, componentes `EXIFPanel`/`LoadingSpinner`, imports sobrantes (ruff y ESLint limpios) y 5 dependencias que no se usaban (aiosqlite, aiofiles, watchdog, exifread, python-multipart).
- [x] Acciones por lotes conectadas: Ctrl+clic en miniaturas + `BatchActionBar` (favorita / descartar / limpiar).
- [x] `get_web_file_details` unificado en `utils/photo_files.py` (la copia de `similar.py` ignoraba `cancellate/`).
- [x] **Alembic**: migración inicial `0001`; `init_db()` marca las BD antiguas creadas con `create_all` y aplica migraciones. Verificado sobre una copia de la BD real (849 fotos, `alembic check` sin diferencias).
- [x] Configuración en `backend/config.py` + `.env` (`.env.example`): host, puerto, BD, CORS (por defecto cualquier puerto de localhost) y FFmpeg. `start.bat` reescrito: puertos correctos, siempre sincroniza dependencias, CRLF/ASCII.
- [x] Frontend: `PhotoViewer` (con zoom/desplazamiento) y `ThumbnailStrip` extraídos de `Gallery`; **toasts** en vez de `alert()`; **ErrorBoundary**; **CRA → Vite 8** (build en <1 s); React Router 7; `npm audit`: 0 vulnerabilidades; ESLint 9 sin avisos (atajos de teclado registrados una vez vía `ref`).
- [x] Dependencias actualizadas y fijadas (FastAPI 0.142, Starlette 1.7, SQLAlchemy 2.1, Pydantic 2.13, Pillow 12.3); `lifespan` en lugar de `on_event`; sin `datetime.utcnow`; **0 avisos de deprecación** en los tests (antes 551).
- [x] Idioma: documentación, interfaz y mensajes en **español** (la interfaz estuvo en inglés hasta el 2026-12-25); el código y sus comentarios, en inglés. Las carpetas `cancellate`/`preferite` se mantienen a propósito (compatibilidad con archivos existentes) y se documentan. `OVERVIEW.md` y `TODO.md` eliminados (obsoletos; el backlog de ideas está abajo).
- [x] Bug de paso: `H` abría la ayuda de atajos **y** volteaba la foto; la ayuda ahora solo se abre con `?` y lista los atajos reales.

### Revisión con agentes (al documentar) — corregido

Al escribir la guía de usuario y la especificación técnica, dos agentes leyeron todo el código y encontraron estos fallos, ya corregidos y con tests:

- [x] **Grave:** rotar un RAW con estructura TIFF (NEF, DNG…) podía sobrescribirlo con un TIFF pequeño. Ahora HEIC y RAW se rechazan siempre.
- [x] TIFF: miniaturas y versiones web en JPEG (los navegadores no muestran TIFF) y originales servidos como JPEG.
- [x] Las versiones web conservan el EXIF del original (FFmpeg lo perdía pese a `-map_metadata`); WebP salía con calidad ínfima (`-q:v` de libwebp es 0–100).
- [x] La home mostraba siempre «0 favorites / 0 deleted»; `has_thumbs` contaba fotos descartadas.
- [x] Undo oculto con el panel de información plegado; el zoom con rueda hacía scroll (listener pasivo); teclas activas con la ayuda abierta; `useBackgroundTask` sondeaba para siempre tras un error.
- [x] Escanear la carpeta padre de otra ya indexada daba 500; la misma carpeta con otras mayúsculas creaba un duplicado.
- [x] Grupos pendientes obsoletos tras escanear o `reanalyze.py`; agrupado no determinista (sin `ORDER BY`).
- [x] Estadísticas de metadatos >100 %, `date_to` excluía el último día, filtros numéricos a 0 ignorados, `GET /tasks?status=` no filtraba, altitud bajo el nivel del mar positiva, ISO en tupla, tarea cancelada marcada como fallida.

### Pendiente detectado en la revisión

- [ ] Vista de papelera: ver y restaurar lo que hay en `cancellate/` (la API ya admite `only_deleted`); quitar un proyecto de la lista.
- [ ] Comparar no usa `POST /similar/group/{id}/select/{photo_id}`, así que no guarda `selected_photo_id`.
- [x] Mapa de fotos y búsqueda por posición (2026-10-04): pantalla **Map** con *clusters* (Leaflet), selección de zona → galería filtrada, «Nearby photos» con radio, búsqueda de lugares (proxy a Nominatim) y filtros `min/max_lat/lon` y `near_lat/near_lon/radius_km` en `/api/photos/list` (función SQL `distance_km`).
- [x] Filtro «solo favoritas» en la galería (botón **Favorites**, `?favorites=1`, combinable con los filtros de posición).
- [x] Fechas de archivo conservadas: versiones web y copias favoritas heredan las del original (también la de creación en Windows) y rotar ya no las cambia (antes las ponía en el día de hoy).
- [ ] Endpoints de metadatos (búsqueda por cámara/fecha, por mes) y cancelación de tareas sin interfaz.
- [ ] Columnas `folders.favorites_count/deleted_count` sin uso (los recuentos se calculan al vuelo): eliminarlas con una migración.
- [ ] Fotos cuyo análisis falla se reintentan en cada análisis: marcarlas para no repetir.
- [x] Cancelar un análisis permite lanzar otro de la misma carpeta antes de que el primero se detenga (corregido el 2026-11-15: `Task.done`).

### Revisión de errores (2026-11-15) — corregido

Tres agentes revisaron API, núcleo y frontend. Corregidos, con 17 tests nuevos (184 en total):

- [x] Borrar/restaurar nunca sobrescribe otra foto con el mismo nombre (409) y deshace los movimientos si uno falla; reescanear repara una foto que está en la otra ubicación en vez de olvidarla.
- [x] Rotar JPEG cambia solo los 2 bytes de la orientación (antes piexif reescribía todo el EXIF: orden de bytes, MakerNotes, etiquetas desconocidas). Las versiones web rotadas conservan EXIF e ICC.
- [x] Seguridad: otras webs no pueden borrar o mover fotos a través del navegador (CSRF) ni usar DNS rebinding (`LocalRequestGuard`). Los 500 llevan cabeceras CORS.
- [x] EXIF: un racional 0/0 ya no borra todos los metadatos; TIFF: metadatos extraídos y conservados al rotar; TIFF de 16 bits sin miniaturas blancas; PNG/WebP con orientación EXIF bien girados; ICC en derivados de HEIC/TIFF.
- [x] FFmpeg: salida a archivo temporal, UTF-8, timeout, `-nostdin`; nombres con `%` funcionan.
- [x] Interfaz: Ctrl+D/R/F ya no borran, rotan ni marcan favoritas; «Delete Others» de Compare ya no puede borrar un grupo entero; el checkbox de Compare funciona; Undo visible tras borrar la última foto; imágenes con la orientación nueva tras rotar (URL versionada con el `phash`); fallos parciales de lotes se informan.
- [ ] Gallery sigue solo una tarea en segundo plano: si lanzas versiones web mientras se generan miniaturas, no se refresca al acabar las miniaturas.
- [ ] `ruff check` sin opciones (ruff 0.16) muestra ~150 avisos de estilo; el comando documentado (`--select F,E9`) está limpio. Valorar un `ruff.toml`.

## Fase 4 — Tests y CI

- [x] pytest del ciclo de archivos (borrar, restaurar, favorito, rotar) comprobando que el original no cambia (hash/píxeles).
- [x] Tests de escaneo y agrupado con imágenes sintéticas (incluye equivalencia del agrupado vectorizado con el original).
- [x] Tests de endpoints con `TestClient` (157 tests; `cd backend && pytest`, dependencias en `requirements-dev.txt`).
- [ ] GitHub Actions: ruff + pytest + build del frontend.

## Fase 5 — Funcionalidades

- [ ] Sugerir la mejor foto de cada grupo (nitidez por varianza del Laplaciano, resolución, tamaño).
- [ ] Detección de fotos borrosas.
- [ ] Vista de línea de tiempo (los endpoints `by-month` ya existen).
- [ ] Papelera con "vaciar definitivamente" y confirmación.

## Fase 6 — Archivo y catálogo (2026-12-20)

Objetivo: saber en todo momento dónde está cada foto (el PC, que solo es zona de trabajo, y **tres discos de
backup**), con el mapa y la línea temporal funcionando aunque los discos estén desconectados, y no borrar nunca
un original que no tenga copias verificadas en al menos dos discos.

Modelo: se separa **la foto** (`assets`, identificada por el sha256 de su contenido) de **sus copias**
(`copies`: volumen + ruta relativa + variante + sha256 de esa copia + estado). Los discos (`volumes`) se
identifican por el número de serie del volumen de Windows, no por la letra ni con archivos marcadores.

Principios de seguridad:

- Catalogar es **solo lectura**: no se escribe nada en los discos catalogados.
- Las rutas desaparecidas se marcan como `falta`; el catálogo nunca olvida una foto.
- Los archivos que no se pueden leer se registran como `error` (señal de disco que empieza a fallar).
- La comparación entre discos es por contenido, no por nombre ni estructura de carpetas.
- **No usar el botón «Scan» de la app sobre los discos de archivo**: crea `thumbs/`, `web/` y `preferite/` y mueve
  los descartes a `cancellate/`, con lo que el disco deja de ser igual a su pareja.
- Las fotos antiguas **no se modifican** (ni favoritas en el EXIF ni reducción): un byte distinto cambia el hash y
  la copia deja de coincidir con la del otro disco. Las marcas viven en el catálogo (y como mucho en un `.xmp` al lado).

Modelo de sincronización (2026-12-20, al pasar a tres discos): **el catálogo manda y los discos son réplicas**.
Lo que debe existir son todas las fotos del catálogo menos las descartadas, y cada disco de backup debe tenerlas
todas (en la variante acordada). Sincronizar es solo **completar lo que falta**, copiando desde un disco (o el PC)
con una copia verificada; nunca se borra ni se sobrescribe. Los borrados solo los hace `aplicar-descartes`.
No se usan sincronizadores genéricos (FreeFileSync, `robocopy /MIR`, rsync): un espejo propaga borrados y
corrupciones, comparan por ruta y no por contenido, y no saben qué fotos están en peligro.

Estructura: las fotos antiguas **no se reorganizan** (los nombres de carpeta, como «CADIZ Junio_2021», son
información). Se elige un disco como estructura de referencia y lo que falte en los otros se copia con la misma
ruta relativa, así que con el tiempo los tres convergen. Fotos nuevas: `Fotos/AAAA/AAAA-MM evento/`.

Reglas: borrar del PC y del móvil solo con copias verificadas en ≥ 2 discos (el tercero se pone al día después);
uno de los tres discos, fuera de casa (regla 3-2-1); el catálogo se copia a los tres discos tras cada sincronización;
un disco con mala salud (CrystalDiskInfo) se trata solo como origen, no como réplica de confianza.

Orden acordado (2026-12-20): catalogar los tres discos → `cobertura` → `sincronizar` hasta que los tres tengan la
unión → limpiar desde el catálogo, sin tocar archivos → `aplicar-descartes` en los tres discos a la vez. Mientras
tanto, las fotos nuevas del móvil siguen el flujo normal (no esperan a lo antiguo).

Pasos:

- [x] 1. Tablas `volumes`, `assets` y `copies` (migración 0002). `catalog.py escanear` cataloga un disco
      (sha256, EXIF, GPS, zona horaria, phash) y se puede retomar; `comparar` informa de qué hay solo en un disco,
      de las rutas con contenido distinto y de los archivos ilegibles (CSV para Excel); `estado` lista los discos
      y las fotos con una sola copia.
- [ ] 2. Catalogar los tres discos antiguos (el SanDisk 1T, solo `D:\Fotos`, en marcha).
- [x] 2a. `catalog.py cobertura`: en cuántos discos está cada foto (en 3, en 2, en 1, sin copia legible), qué le
      falta a cada disco y cuánto ocupa, con CSV (una columna por disco con su ruta).
- [x] 2b. Copiar lo que le falta a un disco, **desde la pantalla Compare** (decisión del 2026-12-23, en lugar de
      `catalog.py sincronizar`): `utils/catalog_sync.py`. Por carpeta, a uno o varios discos; vista previa antes de
      copiar; temporal → releer y comprobar el hash → renombrar → registrar en `copies`; conserva fechas; nunca
      sobrescribe ni borra; se puede parar y relanzar. Decisiones del usuario: lo que falta va a la **carpeta pareja**
      del destino (si no existe, se crea con el mismo nombre); si el destino tiene una **versión recomprimida** más
      pequeña, se copia el original en su sitio y la pequeña se aparta a `_versiones_reducidas/` (y los vacíos o
      dañados a `_dañados/`); los archivos cuyo nombre está ocupado por otro contenido no se copian salvo que se pida
      (entonces «nombre (2)»). Además: **renombrar** una carpeta para que tenga el mismo nombre en los dos discos
      (eligiendo cuál se queda) y **validar** una pareja de carpetas idénticas (marca de revisado en los dos discos).
      Queda pendiente: una versión de consola (`catalog.py`) si hace falta, y copiar desde el PC.
- [x] 2c. **Sync disks** en Archive catalog (2026-12-23): `catalog_sync.plan_sync` / `sync_disks`, `POST
      /api/catalog/sync/plan|run`. Discos enteros: cada uno «da y recibe», «solo da» (pequeño o con mala salud) o no
      participa; un disco de referencia da primero, así que las carpetas nuevas siguen su estructura. Cada contenido
      se copia una vez, del primer disco que lo tiene; de dos versiones de una foto (mismo phash y fecha), la más
      grande. No empieza si a algún destino no le cabe lo que le falta. `cobertura` ya no cuenta lo apartado.
- [ ] 2d. Sincronizar de verdad hasta que `cobertura` diga «todas en los 3 discos» (catalogar el tercero, el Iomega
      de 335 GB: no le cabe todo, de momento como «solo da»).
- [x] 2e. **Enviar a los backups** (2026-12-25), en cada proyecto y en la galería: `utils/project_backup.py`, `POST
      /api/catalog/project/plan|run`. Copia un proyecto del PC a los discos conectados: lo que a cada uno le falta (por
      contenido), sin los descartes, a una carpeta que se propone y se puede cambiar. Copia comprobada, sin sobrescribir,
      apuntada en `copies` al momento; las favoritas del proyecto lo son también en el archivo. Dice si todo está ya en
      2 o más discos (parte del paso 5, por proyecto). No reduce: para eso, `backup.ps1 -Modo ligero` o Minimize después.
      Colores por disco en la ventana y por proyecto en las tarjetas de inicio: la última comprobación se guarda en
      `folders.backup_check` (migración 0009) y caduca si cambian las fotos o un disco que las tiene (`last_checks`).
      Botón «Comprobar los backups» para todos los proyectos (`POST /api/catalog/project/check`).
      - [x] Descartes posteriores al envío (2026-12-25): la ventana y la tarjeta dicen cuántas fotos descartadas en el
            proyecto siguen en los discos (`find_discards`, por contenido) y un botón las descarta también allí
            (`POST /api/catalog/project/discard`): marca `assets.discarded` y las mueve a `_papelera/` de los discos
            conectados. Se dejan las idénticas a una que se conserva, las favoritas y las que están en otras carpetas.
      - [x] Lo que ya está en los discos (2026-12-26): pantalla `/in-backup/:id` (`utils/project_in_backup.py`, `POST
            /api/catalog/project/in-backup[/remove|/restore]`), con cada archivo al lado de su copia, para quitarlo del
            proyecto. Va a `cancellate/` marcado con `photos.in_backup` (migración 0014), que lo distingue de un
            descarte: `find_discards` nunca lo ofrece para quitarlo de los discos. Live Photos solo enteras.
- [ ] 3. Enlazar el flujo actual (`photos`) con `assets`: cada foto del PC pasa a ser un asset con una copia en el
      volumen «PC». Al reescanear, marcar las copias como `falta` en lugar de olvidar la foto.
- [ ] 4. `backup.py` registra cada copia en `copies`, escribe el uuid del asset en el EXIF (`ImageUniqueID`) de las
      copias reducidas, escribe `Rating=5` en las favoritas y verifica por hash. Copia a los discos conectados; los que
      no lo estén quedan pendientes y se completan con **Sync disks**.
- [ ] 5. Vista «se puede borrar»: fotos con copias verificadas en al menos 2 de los 3 discos de backup.
- [x] 6a. Miniaturas en una caché central (`backend/catalog_cache/thumbs`, por sha256 del contenido), generadas en el
      mismo escaneo: la foto se descomprime una sola vez a escala reducida y de ahí salen la miniatura y el phash
      (unas 4 veces más rápido que antes: 65 fotos/s con 8 hilos).
- [x] 6c. El escaneo reconoce archivos movidos de carpeta dentro del mismo disco (nombre + tamaño + fecha de
      modificación, y nada en la ruta antigua) y no los vuelve a leer.
- [ ] 6b. Mapa y línea temporal sobre `assets`, con los filtros «en qué disco está» y «menos de 2 copias».
- [x] 6d. Pantalla «Archive catalog» (`/archive`): cada disco carpeta a carpeta con espacio (barra = parte de la
      carpeta madre), fotos, tamaño medio por foto y en cuántos discos de backup están sus fotos y vídeos.
      Marca de revisado por carpeta (tabla `folder_reviews`, migración 0003): marca los archivos propios de la
      carpeta y guarda cuántos eran y cuánto ocupaban; si cambian al reescanear, la marca pasa a «changed». Una
      carpeta solo está revisada cuando lo están todas sus subcarpetas. Las marcas son por disco y ruta.
- [x] 6e. Comparación carpeta a carpeta (pantalla «Compare» y resumen al final de `comparar`): por cada carpeta de un
      disco, cuánto está en el otro, qué solo está en él, los vacíos/dañados (y si el otro tiene uno bueno), las copias
      repetidas y su **carpeta pareja** en el otro disco (la más concreta con ≥ 80 % de su contenido), para emparejar
      estructuras distintas. Lista de archivos por carpeta, con el tamaño de la otra versión cuando es la misma foto
      recomprimida.
- [x] 6f. Ver las fotos al comparar: miniaturas centrales en la lista de archivos y visor con las dos versiones lado a
      lado (a tamaño completo si su disco está conectado). Detección de discos conectados por número de serie
      (`connected_roots`), visible en las pestañas de discos. Aviso «name differs» cuando la carpeta pareja se llama
      distinto.
- [x] 6g. Reparar archivos vacíos o dañados desde el otro disco (`plan_repair` / `repair_folder`, botón **Repair**):
      copia buena = mismo nombre en la carpeta pareja o misma ruta; en otro sitio, solo con el mismo tamaño. Lo roto se
      aparta a `_dañados/`; si el disco ya tiene la foto entera en otra carpeta, solo se aparta. Opción de limpiar lo que
      no tiene copia buena: vacíos borrados, dañados apartados. Hallazgo (2026-12-23): de los ~4.000 rotos de cada disco,
      4.016 están rotos igual en los dos (se copiaron ya rotos): 2.276 en «iPhoneMinerva» y 1.260 en «movil archivos»;
      solo se pueden recuperar de otra fuente (iCloud, copias del móvil).
- [x] 6h. Vídeos al comparar (2026-12-23): miniatura de un fotograma (FFmpeg, segundo 1) en la caché central, hecha
      en el escaneo o, para los ya catalogados, la primera vez que se pide con un disco que lo tenga conectado; en el
      visor se reproducen desde su disco. Selector **Photos / Videos / Other files** en Compare para ver las diferencias
      de un solo tipo (los de A se filtran; se buscan entre todos los de B); **Copy y Repair respetan el filtro** (la
      carpeta de destino se sigue calculando con todos los archivos, así los vídeos van junto a sus fotos). La columna de problemas dice cuánto ocupan
      los dañados y cuántos están vacíos (los 670 de «WhatsApp Images» de Seagate son archivos de 0 bytes).
- [ ] 7. `catalog.py verificar`: volver a leer un disco y comparar hashes (deterioro silencioso). Una vez al año
      por disco; importante con el SanDisk, que lee a 20–40 MB/s.
- [ ] 8. Vídeos: fecha y GPS con ffprobe.

Limpieza del archivo antiguo (después del paso 2, con los tres discos completos):

- [ ] 9. Marcas en `assets`: favorita y descartada (y motivo: duplicado, WhatsApp, ráfaga, manual). Como la foto
      se identifica por su contenido, una marca vale para todas sus copias en todos los discos.
      - [x] 9a. **Favoritas** (2026-12-23, migración 0006: `assets.favorite`, `favorite_at`,
            `favorites_reviewed_at`; `utils/catalog_favorites.py`; pantalla `/archive/folder`). Se marcan en el visor
            de una carpeta de un disco (estrella o tecla F) y valen en todos los discos. **Carpeta mirada en busca de
            favoritas** (decisión del usuario: la marca va en las fotos, no en la ruta): cualquier carpeta de cualquier
            disco dice qué parte está mirada; columna «Favorites» en Archive, filtro «Favorites pending», botones
            «Look for favorites» y «Looked at: next folder».
      - [x] 9b. **Álbum** (2026-12-23, `utils/catalog_album.py`, pantalla `/archive/favorites`, botón «Album»):
            favoritas de todos los discos por fechas, cámara, tipo, texto de la carpeta y lugar (caja de Nominatim
            sobre el GPS); se copian a una carpeta del PC desde un disco conectado (la copia más grande), comprobadas
            por hash, con el nombre empezando por la fecha si se quiere. Nunca sobrescribe y no repite lo ya exportado.
      - [x] 9c. **«Gives, receives only favorites»** en Sync disks (2026-12-23, `plan_sync(favorites_only=...)`): un
            disco pequeño recibe solo las favoritas, en la misma estructura. El usuario lo quiere aunque hoy quepa
            todo, por si el archivo crece.
      Flujo de trabajo del usuario (2026-12-23): revisar una carpeta marcando favoritas y descartando duplicadas o
      las que no gustan; al acabar, **minimizar**: las no favoritas se reducen y sustituyen a las grandes; después
      eso (reducciones y borrados) se aplica en todos los discos, también donde la carpeta ya estaba completa.
      - [x] 9d. **Descartar y minimizar** (2026-12-23, migración 0007: `assets.discarded`, `video_reductions.kind`;
            `utils/photo_reduce.py`). Decisiones del usuario: lo descartado y los originales sustituidos se
            **mueven** (`_papelera/`, `_originales_reemplazados/`), no se borran; reducción a **3000 px, calidad 85**
            con EXIF. Las fotos minimizadas son filas `kind='photo'` de `video_reductions` ya aceptadas, así que
            `apply_reductions` las aplica igual que los vídeos (ahora también mueve los descartes y admite una lista
            de discos). **Sync disks aplica primero** las decisiones en los discos que participan. Copy/Sync no copian
            lo descartado; `cobertura` no lo cuenta. Fotos casi iguales seguidas (phash ≤ 12 bits, ≤ 15 min) marcadas
            con una línea de color en el visor.
      - [x] 9e. **Vaciar la papelera** (2026-12-23, `utils/catalog_cleanup.py`, pantalla `/archive/cleanup`, botón
            «Free space»): borra de `_papelera/` y `_originales_reemplazados/` de un disco conectado solo lo seguro:
            una copia cuya gemela sigue en uso en ese disco; un descarte que ya no usa ningún disco; un original
            sustituido que ya no usa ningún disco y cuya versión pequeña está en ≥ 2 discos. Lo desconocido se queda;
            `_dañados/` nunca. Historial: orden `vaciar`.
      - [x] 9f. **Copias idénticas dentro de un disco** (2026-12-23, misma pantalla): grupos de carpetas con los
            mismos archivos (de más a menos espacio), carpeta que se queda propuesta (la que no se llama como copia y
            tiene más archivos), las demás copias a `_papelera/` del disco, carpetas vacías quitadas; opción de marcar
            como favoritas lo que sale de una carpeta «FotosConEstrella»/«Mejores». Historial: orden `duplicados`.
            Medido: ~42 GB repetidos en el Iomega, ~105 GB en el ScanDisk y ~98 GB en el Seagate.
      - [x] 9g. **Rescatar fotos dañadas sin copia buena** (2026-12-23, `utils/photo_rescue.py`, pantalla
            `/archive/rescue`, botón «Rescue»; idea del usuario: «aunque se pierdan algunos píxeles»). La parte que aún
            decodifica (de arriba abajo) más la vista previa del EXIF (160 × 120) ampliada para el resto; dónde empieza
            el daño se mide comparando con la vista previa. Filas `kind='rescue'` de `video_reductions` (`codec` =
            método, `duration` = parte nítida), pendientes hasta que el usuario elige; se aplican como una reducción
            pero lo dañado va a `_dañados/`. Avisa de las que quizá tengan copia buena (mismo nombre y fecha, o carpeta
            del mismo nombre): primero Repair. Probado con 120 dañadas reales del Iomega: 35 % nada, 34 % solo la vista
            previa, 31 % con parte nítida; muchas vistas previas también están dañadas, por eso se elige a ojo.
- [x] 10. Vista «Archivo» en la galería sobre el catálogo en lugar de una carpeta: tira, línea temporal, mapa y
      favoritas con las miniaturas centrales; la foto completa se abre del disco que esté conectado. **Hecho el
      2026-12-23** a petición del usuario («look for favorites tendría que ser como en un proyecto: el backup es de
      antes del programa»): pantalla `/archive/review` (ArchiveReview.jsx) con los componentes de la galería
      (PhotoViewer, ThumbnailStrip, Timeline, BatchActionBar, ahora con la URL de la imagen como parámetro), por
      carpeta de un disco; F favorita, D descarta y pasa a la siguiente, Z deshace; «Look for favorites» y la columna
      Favorites la abren. Las fotos parecidas (`similar` de `folder_files`) se revisan con la pantalla de Find
      Duplicates, que pasa a ser `DuplicateReview` con una «fuente» (`projectSource` / `archiveSource`): descartar =
      `assets.discarded`; endpoint `POST /catalog/discard/on-page-hide` para el descarte al cerrar la pestaña.
      Sin mapa general del archivo (el minimapa del panel sí).
- [ ] 11. Limpieza por rendimiento, de más a menos:
      1. duplicados exactos (mismo sha256 en el mismo disco): quedarse con una copia — **hecho en 9f** (por grupos
         de carpetas, desde «Free space»);
      2. copias de WhatsApp o en baja resolución cuando existe el original (phash + fecha);
      3. ráfagas y fotos casi iguales, con la vista de duplicados sobre `assets` — **hecho en 10** (botón
         «Similar» de la revisión foto a foto, por carpeta);
      4. favoritas por viajes o años, sin prisa (no bloquea nada).
- [x] 12. ~~`catalog.py aplicar-descartes`~~: cubierto desde la web por 9d (aplicar los cambios / Sync disks mueven
      lo descartado a `_papelera/` de cada disco; un disco desconectado los aplica la próxima vez) y 9e (vaciarla).
- [ ] 13. Catálogo (`photo_cleaner.db` + caché) copiado a los tres discos al final de cada sincronización.
- [x] 14. Reducir vídeos (H.264 → H.265) eligiendo, vídeo a vídeo, entre el original y el reducido. **Hecho el
      2026-12-23** (pantalla «Reduce videos», `utils/video_reduce.py`, tabla `video_reductions`, migración 0005): el
      reducido se registra como variante `reducida` del mismo asset, así que comparaciones y cobertura lo tratan como el
      mismo vídeo; Copy no copia un original con su reducido elegido. Vaciar `_originales_reemplazados/`: hecho en
      9e. Pendiente: la pasada sobre los ~1.464 candidatos del archivo.
      Medido el 2026-12-23 con ffprobe sobre los 2.898 vídeos (44 GB): 1.464 tienen una tasa de bits alta para su
      resolución (1080p > 5 Mbps, 720p > 3, SD > 1,5) y ocupan 37 GB; reducidos, **unos 28 GB menos por disco** (~7 %
      del archivo; ×3 discos). 193 vídeos de más de 50 MB dan 19 GB de eso. 1.424 de los 1.464 ya están en 2 discos.
      Prueba real: VID_20230702_013008.mp4 (1080p, 20 Mbps, 120 MB) → x265 CRF 26: 12 MB en 167 s; **QuickSync**
      (`hevc_qsv`, gráfica Intel del PC) `-global_quality 26`: 9 MB en 13 s (13 veces más rápido: el archivo entero en
      unas 3–4 h). Se conservan fecha de grabación, GPS y orientación (`-map_metadata 0 -movflags use_metadata_tags`).
      Hecho a mano con ese vídeo: el reducido en su sitio (con la fecha de modificación del original) y el original en
      `_originales_reemplazados/` (nueva carpeta de apartados, que la comparación ignora).
      Diseño propuesto:
      1. Candidatos por carpeta (disco o proyecto del PC), ordenados por ahorro, con el total estimado.
      2. Reducir en una carpeta de trabajo del PC (nunca en los discos) como tarea de fondo; comprobar duración,
         que se decodifica entero y que conserva los metadatos.
      3. Revisión: los dos vídeos lado a lado (miniatura, reproducción sincronizada, tamaños) → «me quedo el reducido» /
         «el original» / «aceptar el resto».
      4. Aplicar en **todos los discos conectados que tengan ese contenido**: original → `_originales_reemplazados/`,
         reducido en su sitio; el catálogo guarda «el sha original fue sustituido por este» para que la comparación los
         trate como el mismo vídeo y para aplicarlo después en los discos que no estaban conectados.
      5. Vaciar `_originales_reemplazados/` a mano cuando el reducido esté en todos los discos.
      6. Flujo del PC: el mismo paso para los vídeos de un proyecto antes de pasarlo a los backups. **Hecho el
         2026-12-25** (pantalla `/videos/:id`, `utils/project_videos.py`, migración 0012): la elección se aplica al
         momento y el original va a `cancellate/_originales_reemplazados/`. Incluye H.265 de 8 bits (iPhone) con calidad 30:
         con 26 engordaban (104 → 134 MB). Fuera: Live Photos y HDR de 10 bits.
         2026-12-26: «Dejar como están» en la lista, para los que ya son los buenos: no se reducen ni se vuelven a
         ofrecer (fila `rejected` sin reducido); debajo se ven y se pueden volver a ofrecer.

## Ideas a más largo plazo (backlog del antiguo TODO.md)

- Reconocimiento facial y agrupación por persona; reconocimiento de objetos y escenas.
- Puntuación de calidad (enfoque, exposición) y selección automática de "lo mejor de".
- Soporte de vídeo (miniaturas, reproducción, metadatos).
- Sistema de plugins.
- Interfaz: tema claro/oscuro, atajos personalizables, varios idiomas, accesibilidad, uso en tablet/táctil.
- Distribución: empaquetado como aplicación de escritorio (Electron o similar) con instalador.
