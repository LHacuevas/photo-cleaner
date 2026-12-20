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
- [x] Idioma: documentación en **español**; interfaz y código en inglés (se tradujeron los textos en italiano de la galería). Las carpetas `cancellate`/`preferite` se mantienen a propósito (compatibilidad con archivos existentes) y se documentan. `OVERVIEW.md` y `TODO.md` eliminados (obsoletos; el backlog de ideas está abajo).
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

Objetivo: saber en todo momento dónde está cada foto (PC, Backup A, Backup B, discos antiguos), con el mapa
y la línea temporal funcionando aunque los discos estén desconectados, y no borrar nunca un original que no
tenga dos copias verificadas.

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

Orden acordado (2026-12-20): primero catalogar y comparar los dos discos antiguos y dejarlos iguales; después
limpiar desde el catálogo, sin tocar archivos, y aplicar los descartes a los dos discos a la vez en un paso
explícito. Mientras tanto, las fotos nuevas del móvil siguen el flujo normal (no esperan a lo antiguo).

Pasos:

- [x] 1. Tablas `volumes`, `assets` y `copies` (migración 0002). `catalog.py escanear` cataloga un disco
      (sha256, EXIF, GPS, zona horaria, phash) y se puede retomar; `comparar` informa de qué hay solo en un disco,
      de las rutas con contenido distinto y de los archivos ilegibles (CSV para Excel); `estado` lista los discos
      y las fotos con una sola copia.
- [ ] 2. Comparar los dos discos antiguos y corregir las diferencias hasta que los dos tengan lo mismo.
- [ ] 3. Enlazar el flujo actual (`photos`) con `assets`: cada foto del PC pasa a ser un asset con una copia en el
      volumen «PC». Al reescanear, marcar las copias como `falta` en lugar de olvidar la foto.
- [ ] 4. `backup.py` registra cada copia en `copies`, escribe el uuid del asset en el EXIF (`ImageUniqueID`) de las
      copias reducidas, escribe `Rating=5` en las favoritas y verifica por hash. Copia del catálogo a los dos discos.
- [ ] 5. Vista «se puede borrar»: fotos con al menos 2 copias verificadas en volúmenes de backup distintos.
- [x] 6a. Miniaturas en una caché central (`backend/catalog_cache/thumbs`, por sha256 del contenido), generadas en el
      mismo escaneo: la foto se descomprime una sola vez a escala reducida y de ahí salen la miniatura y el phash
      (unas 4 veces más rápido que antes: 65 fotos/s con 8 hilos).
- [x] 6c. El escaneo reconoce archivos movidos de carpeta dentro del mismo disco (nombre + tamaño + fecha de
      modificación, y nada en la ruta antigua) y no los vuelve a leer.
- [ ] 6b. Mapa y línea temporal sobre `assets`, con los filtros «en qué disco está» y «menos de 2 copias».
- [ ] 7. `catalog.py verificar`: volver a leer un disco y comparar hashes (deterioro silencioso).
- [ ] 8. Vídeos: fecha y GPS con ffprobe.

Limpieza del archivo antiguo (después del paso 2, con los dos discos iguales):

- [ ] 9. Marcas en `assets`: favorita y descartada (y motivo: duplicado, WhatsApp, ráfaga, manual). Como la foto
      se identifica por su contenido, una marca vale para todas sus copias en todos los discos.
- [ ] 10. Vista «Archivo» en la galería sobre el catálogo en lugar de una carpeta: tira, línea temporal, mapa y
      favoritas con las miniaturas centrales; la foto completa se abre del disco que esté conectado.
- [ ] 11. Limpieza por rendimiento, de más a menos:
      1. duplicados exactos (mismo sha256 en el mismo disco): quedarse con una copia, sin revisar;
      2. copias de WhatsApp o en baja resolución cuando existe el original (phash + fecha);
      3. ráfagas y fotos casi iguales, con la vista de duplicados sobre `assets`;
      4. favoritas por viajes o años, sin prisa (no bloquea nada).
- [ ] 12. `catalog.py aplicar-descartes`: solo con los dos discos verificados como iguales; mueve las descartadas a
      una papelera en cada disco (nunca borra), vuelve a comparar para confirmar que siguen idénticos y deja vaciar
      la papelera para otro paso posterior.
- [ ] 13. Catálogo (`photo_cleaner.db` + caché) copiado a los dos discos al final de cada sesión.

## Ideas a más largo plazo (backlog del antiguo TODO.md)

- Reconocimiento facial y agrupación por persona; reconocimiento de objetos y escenas.
- Puntuación de calidad (enfoque, exposición) y selección automática de "lo mejor de".
- Soporte de vídeo (miniaturas, reproducción, metadatos).
- Sistema de plugins.
- Interfaz: tema claro/oscuro, atajos personalizables, varios idiomas, accesibilidad, uso en tablet/táctil.
- Distribución: empaquetado como aplicación de escritorio (Electron o similar) con instalador.
