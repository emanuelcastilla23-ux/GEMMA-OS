@echo off
chcp 65001 >nul
title Instalador de GEMMA OS
cd /d "%~dp0"
set "LOG=%~dp0instalacion.log"
echo ==========================================
echo   Instalador de GEMMA OS
echo ==========================================
echo.
echo Esto puede tardar varios minutos. No cierres esta ventana.
echo.
echo inicio %date% %time% > "%LOG%"

set "PY="
for %%V in (3.12 3.13 3.11) do (
  if not defined PY (
    py -%%V --version >nul 2>&1
    if not errorlevel 1 set "PY=py -%%V"
  )
)

if not defined PY (
  echo [1/4] Instalando Python 3.12...
  winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements >> "%LOG%" 2>&1
  if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set PY="%LocalAppData%\Programs\Python\Python312\python.exe"
)
if not defined PY goto :sinpython

echo [2/4] Preparando entorno...
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv >> "%LOG%" 2>&1
)
if not exist ".venv\Scripts\python.exe" goto :error

echo [3/4] Instalando componentes. La primera vez tarda...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --upgrade pip >> "%LOG%" 2>&1
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt >> "%LOG%" 2>&1
if errorlevel 1 goto :error

echo [4/4] Creando acceso directo en el escritorio...
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\GEMMA OS.lnk'); $s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='-X utf8 lanzar.pyw'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0assets\gemma_os.ico'; $s.Save()" >> "%LOG%" 2>&1

echo.
echo ==========================================
echo   Listo. Abre "GEMMA OS" desde el escritorio.
echo ==========================================
pause
exit /b 0

:sinpython
echo.
echo No pude instalar Python automaticamente.
echo Se abrira la pagina de descarga.
echo Instalalo, marca "Add python.exe to PATH" y vuelve a ejecutar este instalador.
start https://www.python.org/downloads/
pause
exit /b 1

:error
echo.
echo Algo fallo. El detalle quedo guardado en:
echo %LOG%
echo Envia ese archivo a quien te dio el asistente.
pause
exit /b 1
