@echo off
chcp 65001 >nul
title Instalador de GEMMA OS
setlocal
cd /d "%~dp0"
set "RAIZ=%~dp0"
if "%RAIZ:~-1%"=="\" set "RAIZ=%RAIZ:~0,-1%"
set "LOG=%RAIZ%\instalacion.log"
set "PY=%RAIZ%\runtime\python312\python.exe"
set "NODE=%RAIZ%\runtime\node22\node.exe"
set "PASO=1"
echo inicio %date% %time% > "%LOG%"

cls
echo.
echo   GEMMA OS - Instalador
echo   ---------------------
echo.

:: ---------- 1/4 Runtimes incluidos
echo   [1/4] Preparando Python 3.12 y Node.js 22...
if exist "%PY%" if exist "%NODE%" goto runtimes_listos
echo Descargando runtimes... >> "%LOG%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%RAIZ%\instalador\descargar_runtime.ps1" >> "%LOG%" 2>&1
if errorlevel 1 goto fallo
:runtimes_listos
if not exist "%PY%" goto fallo
if not exist "%NODE%" goto fallo
"%PY%" -c "import sys; assert sys.version_info[:2]==(3,12)" >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

:: ---------- 2/4 Dependencias
set "PASO=2"
echo   [2/4] Configurando dependencias de GEMMA OS...
if exist "%RAIZ%\.venv\Scripts\python.exe" goto venv_listo
"%PY%" -m venv "%RAIZ%\.venv" >> "%LOG%" 2>&1
if errorlevel 1 goto fallo
:venv_listo
"%RAIZ%\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check --upgrade pip >> "%LOG%" 2>&1
if errorlevel 1 goto fallo
"%RAIZ%\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "%RAIZ%\requirements.txt" >> "%LOG%" 2>&1
if errorlevel 1 goto fallo
:: Agentes de terminal (opcionales): un fallo aqui no detiene la instalacion.
set "PATH=%RAIZ%\runtime\node22;%PATH%"
"%NODE%" "%RAIZ%\runtime\node22\node_modules\npm\bin\npm-cli.js" install -g @openai/codex @github/copilot >> "%LOG%" 2>&1

:: ---------- 3/4 Accesos directos
set "PASO=3"
echo   [3/4] Creando accesos directos...
powershell -NoProfile -ExecutionPolicy Bypass -File "%RAIZ%\instalador\crear_accesos.ps1" >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

:: ---------- 4/4 Fin
echo   [4/4] Instalación completada.
echo fin correcto >> "%LOG%"
echo.
choice /c SN /n /m "  ¿Abrir GEMMA OS ahora? (S/N): "
if errorlevel 2 goto fin
start "" wscript.exe "%RAIZ%\instalador\lanzar_gemma.vbs"
:fin
endlocal
exit /b 0

:fallo
echo.
echo   La instalación se detuvo en el paso %PASO% de 4.
if "%PASO%"=="1" echo   No se pudieron preparar Python 3.12 y Node.js 22 (revisa tu conexión a Internet).
if "%PASO%"=="2" echo   No se pudieron instalar las dependencias de GEMMA OS.
if "%PASO%"=="3" echo   No se pudieron crear los accesos directos.
echo   El detalle está en: "%LOG%"
echo.
pause
endlocal
exit /b 1
