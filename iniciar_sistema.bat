@echo off
setlocal

TITLE Lanzador Automatizado - Sistema Matinal 2.0

REM ============================================================
REM CONFIGURACION
REM ============================================================
set "PROYECTO=C:\Proyectos\MATINAL ONLINE"
set "PYTHON=C:\Python314\python.exe"
set "PUERTO=8501"

cd /d "%PROYECTO%"
if errorlevel 1 (
    echo ERROR: No se pudo acceder a %PROYECTO%
    pause
    exit /b 1
)

if not exist "%PYTHON%" (
    echo ERROR: No se encontro Python en %PYTHON%
    pause
    exit /b 1
)

where cloudflared >nul 2>&1
if errorlevel 1 (
    echo ERROR: cloudflared no esta disponible en PATH.
    pause
    exit /b 1
)

echo [1/2] Levantando servidor local de Streamlit...
start "Streamlit_Matinal" /min cmd /c "cd /d "%PROYECTO%" && "%PYTHON%" -m streamlit run app.py --server.port %PUERTO%"

echo Esperando a que Streamlit responda en el puerto %PUERTO%...

:ESPERAR_STREAMLIT
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:%PUERTO%/_stcore/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
    timeout /t 2 /nobreak >nul
    goto ESPERAR_STREAMLIT
)

echo Streamlit disponible.

echo [2/2] Generando tunel cifrado de Cloudflare...
start "Cloudflare_Tunnel" /min cmd /c "cloudflared tunnel --url http://127.0.0.1:%PUERTO%"

echo Sistema iniciado correctamente.
timeout /t 2 /nobreak >nul
exit /b 0
