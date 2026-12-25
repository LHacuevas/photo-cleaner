@echo off
echo ========================================
echo   Photo Cleaner - Inicio rapido
echo ========================================
echo.
echo Este script no pide nada: prepara el entorno y arranca la aplicacion.
echo   1. Crea el entorno de Python (.venv) si no existe
echo   2. Instala o actualiza las dependencias (la primera vez tarda unos minutos)
echo   3. Abre la ventana "Photo Cleaner Backend"  (servidor, puerto 8000)
echo   4. Abre la ventana "Photo Cleaner Frontend" (interfaz, puerto 3000)
echo      y el navegador en http://localhost:3000
echo.
echo La carpeta de fotos se elige despues, en la aplicacion (boton "Examinar...").
echo.

REM Trabajar siempre en la carpeta del proyecto, aunque se lance desde otro sitio
REM (acceso directo o "Ejecutar como administrador", que empieza en System32)
cd /d "%~dp0"

REM Entorno virtual de Python
if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creando entorno virtual de Python...
    python -m venv .venv
    if errorlevel 1 goto :error
)

REM Siempre se sincronizan las dependencias: es rapido si ya estan al dia
REM y evita errores tras actualizar el proyecto.
echo [2/4] Comprobando dependencias...
call .venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -r backend\requirements.txt
if errorlevel 1 goto :error
pushd frontend
call npm install --no-audit --no-fund --loglevel=error
if errorlevel 1 (
    popd
    goto :error
)
popd

REM Otro programa en el puerto 8000 (por ejemplo un "python -m http.server" olvidado o un
REM backend anterior) puede quedarse las peticiones a la API sin que se note nada aqui.
netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul
if not errorlevel 1 (
    echo.
    echo AVISO: ya hay un programa usando el puerto 8000.
    echo   Si es una ventana "Photo Cleaner Backend" anterior, cierrala.
    echo   Si es otro programa, cierralo o cambia PHOTO_CLEANER_PORT en backend\.env.
    echo   Para ver cual es: netstat -ano ^| findstr :8000   y busca el PID en el Administrador de tareas.
    echo.
    pause
)

echo [3/4] Arrancando el backend...
start "Photo Cleaner Backend" cmd /k "cd backend && ..\.venv\Scripts\python.exe main.py"

timeout /t 3 /nobreak >nul

echo [4/4] Arrancando el frontend...
start "Photo Cleaner Frontend" cmd /k "cd frontend && npm start"

echo.
echo ========================================
echo   Photo Cleaner se esta iniciando
echo   Backend:  http://127.0.0.1:8000
echo   Frontend: http://localhost:3000
echo ========================================
echo.
echo Deja abiertas las ventanas "Backend" y "Frontend" mientras uses la aplicacion;
echo para cerrarla, cierra esas dos ventanas. Si la del backend muestra un error,
echo la aplicacion dira "No se puede conectar con el backend".
echo.
echo Esta ventana ya no hace falta. Pulsa una tecla para cerrarla...
pause >nul
exit /b 0

:error
echo.
echo ERROR: no se ha podido preparar el entorno; revisa los mensajes de arriba.
echo Comprueba que Python y Node.js estan instalados y en el PATH.
pause
exit /b 1
