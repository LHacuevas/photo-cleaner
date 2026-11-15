@echo off
echo ========================================
echo   Photo Cleaner - Inicio rapido
echo ========================================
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

echo [3/4] Arrancando el backend...
start "Photo Cleaner Backend" cmd /k "cd backend && ..\.venv\Scripts\python.exe main.py"

timeout /t 3 /nobreak >nul

echo [4/4] Arrancando el frontend...
start "Photo Cleaner Frontend" cmd /k "cd frontend && npm start"

echo.
echo ========================================
echo   Photo Cleaner se esta iniciando
echo   Backend:  http://localhost:8000
echo   Frontend: http://localhost:3000
echo ========================================
echo.
echo Pulsa una tecla para cerrar esta ventana...
pause >nul
exit /b 0

:error
echo.
echo ERROR: no se ha podido preparar el entorno; revisa los mensajes de arriba.
echo Comprueba que Python y Node.js estan instalados y en el PATH.
pause
exit /b 1
