# 🚀 Inicio rápido

## 1. Requisitos (una sola vez)

1. **Python 3.12:** <https://www.python.org/downloads/> (marca «Add Python to PATH»)
2. **Node.js 20 o superior:** <https://nodejs.org/>
3. **FFmpeg:**

   ```bat
   winget install Gyan.FFmpeg
   ```

   El backend lo encuentra solo, ya esté en el PATH o instalado con winget o en Program Files. Si lo tienes en otra ruta, indícala en `backend/.env` con `PHOTO_CLEANER_FFMPEG=...`.

## 2. Arrancar

Doble clic en **`start.bat`**, o desde una consola en la carpeta del proyecto:

```powershell
cd C:\dev\photo-cleaner
.\start.bat
```

> En PowerShell escribe `.\start.bat`, no `start`: `start` a secas es el comando de Windows `Start-Process` y te pedirá un `FilePath`. Si te sale esa pregunta, pulsa `Ctrl+C` y escribe `.\start.bat`.

El script no pide ningún dato: prepara el entorno y arranca la aplicación. La primera vez tarda unos minutos porque instala las dependencias. Después se abren dos ventanas, **Photo Cleaner Backend** y **Photo Cleaner Frontend**, que deben quedarse abiertas mientras uses la aplicación, y el navegador en <http://localhost:3000>. La ventana de `start.bat` ya se puede cerrar.

Si quieres abrirla desde el escritorio, con su icono, crea un acceso directo (solo hace falta una vez):

```powershell
powershell -ExecutionPolicy Bypass -File .\create-shortcut.ps1
```

Para comprobar que todo está bien, abre <http://127.0.0.1:8000/api/health>. Debe responder `"database": "connected"` y `"ffmpeg": "available"`.

## 3. Primer uso

1. Pulsa **Examinar…** y elige la carpeta de fotos, o escribe su ruta completa, por ejemplo `C:\Fotos\Vacaciones2024`.
2. Marca **Incluir subcarpetas** si quieres incluir sus subcarpetas.
3. Pulsa **Escanear carpeta**. Las fotos aparecen enseguida; la fecha, la cámara y la detección de duplicados se calculan en segundo plano.
4. En la galería, pulsa **Generar miniaturas**. Con archivos grandes, conviene generar también las versiones web (botón del monitor) para navegar con fluidez.
5. Revisa con el teclado: `→` siguiente, `F` o `*` favorita, `D` descartar, `R` rotar. Pulsa `?` para ver todos los atajos.
6. Pulsa **Buscar duplicados** para revisar duplicados y ráfagas grupo a grupo.

Nada se borra de verdad: lo descartado está en la subcarpeta `cancellate/` y se puede restaurar.

## Arranque manual (sin `start.bat`)

```bat
REM Backend
cd backend
..\.venv\Scripts\python.exe main.py

REM Frontend (en otra consola)
cd frontend
npm install
npm start
```

## Problemas frecuentes

| Problema | Solución |
| --- | --- |
| `/api/health` dice `"ffmpeg": "missing"` | Instala FFmpeg o configura `PHOTO_CLEANER_FFMPEG` en `backend/.env` |
| No aparecen fechas ni cámara tras escanear | El análisis sigue en segundo plano; vuelve a abrir la foto en unos segundos |
| Al escribir `start` la consola pide `FilePath:` | Es otro comando de Windows. Pulsa `Ctrl+C` y escribe `.\start.bat` en la carpeta del proyecto |
| «No se puede conectar con el backend» (o «Network Error») | El backend no está en marcha, u otro programa ocupa el puerto 8000 (`start.bat` avisa). Arranca `start.bat` y deja abierta la ventana «Photo Cleaner Backend»; si se cerró, mira el error que mostraba |
| La consola del navegador muestra errores de `index.tsx`, `vite-plugin-pwa` o `manifest.webmanifest` | Son de otra aplicación que usó antes `localhost:3000` y dejó un *service worker* en el navegador. Photo Cleaner lo elimina solo (`frontend/public/sw.js`): espera unos segundos y la página se recarga sola. Si no, en las herramientas de desarrollo (F12) → **Application** → **Storage** → **Clear site data**, y recarga |
| Puerto 8000 ocupado | Cambia `PHOTO_CLEANER_PORT` en `backend/.env` **y** crea `frontend/.env.local` con `VITE_API_URL=http://127.0.0.1:<puerto>/api` para que el frontend lo encuentre |
| Puerto 3000 ocupado | Vite elige automáticamente otro puerto libre; mira la ventana del frontend |
| Has borrado fotos a mano en el explorador | Vuelve a escanear la carpeta: las fotos que ya no existen desaparecen del índice |

Más detalle en la [guía de usuario](docs/USER_GUIDE.md).
