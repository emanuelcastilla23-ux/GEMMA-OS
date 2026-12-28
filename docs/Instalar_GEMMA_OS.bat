@echo off
chcp 65001 >nul
title Instalador de GEMMA OS
setlocal EnableExtensions
set "GEMMA_SIN_PAUSA=1"
set "DEST=%USERPROFILE%\GEMMA-OS"
set "REPO_ZIP=https://github.com/emanuelcastilla23-ux/GEMMA-OS/archive/refs/heads/main.zip"
set "INSTALL_PS1_URL=https://raw.githubusercontent.com/emanuelcastilla23-ux/GEMMA-OS/main/install.ps1"
set "ACCESOS_PS1_URL=https://raw.githubusercontent.com/emanuelcastilla23-ux/GEMMA-OS/main/instalador/crear_accesos.ps1"
set "TMP_DIR=%TEMP%\gemma_os_setup_%RANDOM%"
set "PASO=1"

echo.
echo   ========================================
echo    GEMMA OS - Instalador para Windows
echo   ========================================
echo.

:: ---------- 1/4 Descargar paquete oficial via HTTPS (sin Git previo)
echo   [1/4] Preparando archivos oficiales de GEMMA OS...
if exist "%DEST%\lanzar.pyw" goto actualizar_scripts
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; New-Item -ItemType Directory -Force -Path '%TMP_DIR%' | Out-Null; $zip='%TMP_DIR%\gemma.zip'; Invoke-WebRequest -UseBasicParsing -Uri '%REPO_ZIP%' -OutFile $zip; Expand-Archive -Path $zip -DestinationPath '%TMP_DIR%\ext' -Force; $src=Get-ChildItem -Path '%TMP_DIR%\ext' -Directory | Select-Object -First 1; if (-not $src) { throw 'Paquete invalido' }; New-Item -ItemType Directory -Force -Path '%DEST%' | Out-Null; Copy-Item -Path (Join-Path $src.FullName '*') -Destination '%DEST%' -Recurse -Force; Remove-Item -Path '%TMP_DIR%' -Recurse -Force -ErrorAction SilentlyContinue"
if errorlevel 1 goto fallo
goto ejecutar_instalador

:actualizar_scripts
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; New-Item -ItemType Directory -Force -Path '%DEST%\instalador' | Out-Null; Invoke-WebRequest -UseBasicParsing -Uri '%INSTALL_PS1_URL%' -OutFile '%DEST%\install.ps1'; Invoke-WebRequest -UseBasicParsing -Uri '%ACCESOS_PS1_URL%' -OutFile '%DEST%\instalador\crear_accesos.ps1'"
if errorlevel 1 goto fallo

:: ---------- 2/4 Ejecutar install.ps1 oficial
:ejecutar_instalador
set "PASO=2"
echo   [2/4] Instalando o reparando GEMMA OS (puede tardar unos minutos)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%DEST%\install.ps1" -SinAgentes
if errorlevel 1 goto fallo

:: ---------- 3/4 Reparar acceso directo unificado
set "PASO=3"
echo   [3/4] Reparando acceso directo en Escritorio y Menu Inicio...
powershell -NoProfile -ExecutionPolicy Bypass -File "%DEST%\instalador\crear_accesos.ps1"
if errorlevel 1 goto fallo

:: ---------- 4/4 Abrir GEMMA OS
set "PASO=4"
echo   [4/4] Abriendo GEMMA OS...
if exist "%DEST%\.venv\Scripts\pythonw.exe" (
    start "" /D "%DEST%" "%DEST%\.venv\Scripts\pythonw.exe" -X utf8 "%DEST%\lanzar.pyw"
    goto fin
)
if exist "%DEST%\venv\Scripts\pythonw.exe" (
    start "" /D "%DEST%" "%DEST%\venv\Scripts\pythonw.exe" -X utf8 "%DEST%\lanzar.pyw"
    goto fin
)
goto fallo

:fin
echo.
echo   Listo. GEMMA OS ya esta instalado y abriendose.
endlocal
exit /b 0

:fallo
echo.
echo   No se pudo completar el paso %PASO% de 4.
if "%PASO%"=="1" echo   Revisa tu conexion a Internet e intentalo de nuevo.
if "%PASO%"=="2" echo   Revisa "%DEST%\instalacion.log" para ver el detalle.
if "%PASO%"=="3" echo   No se pudo crear el acceso directo.
if "%PASO%"=="4" echo   No se encontro pythonw.exe dentro de "%DEST%".
echo.
if exist "%TMP_DIR%" rmdir /s /q "%TMP_DIR%"
pause
endlocal
exit /b 1
