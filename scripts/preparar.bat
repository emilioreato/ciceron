@echo off
setlocal
if /i "%~1"=="--comprobar" (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0preparar_entorno.ps1" -Comprobar
) else (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0preparar_entorno.ps1"
)
exit /b %errorlevel%
