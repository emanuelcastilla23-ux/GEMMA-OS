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

:: Tesseract OCR y spa.traineddata (opcional, idempotente): un fallo no detiene la instalacion.
echo   [2b/4] Verificando Tesseract OCR (espanol)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Continue'; $cands=@((Get-Command tesseract -ErrorAction SilentlyContinue | ForEach-Object {$_.Source}),'C:\Program Files\Tesseract-OCR\tesseract.exe','C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',\"$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe\"); $tess=$cands | Where-Object {$_ -and (Test-Path $_)} | Select-Object -First 1; if (-not $tess) { if (Get-Command winget -ErrorAction SilentlyContinue) { Write-Host '    Instalando Tesseract OCR (winget)...'; winget install -e --id UB-Mannheim.TesseractOCR --silent --accept-package-agreements --accept-source-agreements 2>&1 } else { Write-Host '    Aviso: winget no disponible; omitiendo instalacion automatica de Tesseract OCR.' }; $tess=$cands | Where-Object {$_ -and (Test-Path $_)} | Select-Object -First 1 }; if (-not $tess) { Write-Host '    Aviso: Tesseract OCR no quedo instalado (OCR local opcional).'; exit 0 }; $dirSys=Join-Path (Split-Path $tess -Parent) 'tessdata'; $dirUsr=Join-Path $env:LOCALAPPDATA 'Tesseract-OCR\tessdata'; $spaOk=(Test-Path (Join-Path $dirSys 'spa.traineddata')) -or (Test-Path (Join-Path $dirUsr 'spa.traineddata')); if (-not $spaOk) { $dest=$dirUsr; try { New-Item -ItemType Directory -Force -Path $dirSys | Out-Null; $t=Join-Path $dirSys '.gemma_write_test'; '' | Out-File $t; Remove-Item $t -Force; $dest=$dirSys } catch { New-Item -ItemType Directory -Force -Path $dirUsr | Out-Null; $dest=$dirUsr }; try { Write-Host '    Descargando idioma espanol (spa.traineddata)...'; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/tesseract-ocr/tessdata_fast/raw/main/spa.traineddata' -OutFile (Join-Path $dest 'spa.traineddata') } catch { Write-Host '    Aviso: no se pudo descargar spa.traineddata (OCR en espanol opcional).' } } else { Write-Host '    Tesseract OCR (spa) listo.' }" >> "%LOG%" 2>&1
if errorlevel 1 echo   Aviso: no se pudo completar la verificacion de Tesseract OCR (ver instalacion.log).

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
start "" /D "%RAIZ%" "%RAIZ%\.venv\Scripts\pythonw.exe" -X utf8 "%RAIZ%\lanzar.pyw"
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
