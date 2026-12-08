@echo off
chcp 65001 >nul
cd /d "%~dp0"
:: Doble clic en Windows: ejecuta install.ps1 (un solo instalador).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
