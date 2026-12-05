@echo off
setlocal
cd /d "%~dp0.."
call "%~dp0preparar.bat" --comprobar >nul
if errorlevel 1 (
    call "%~dp0preparar.bat"
    if errorlevel 1 goto error
)
set "PYINSTALLER_CONFIG_DIR=%CD%\.compilacion\cache"
".venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm --onedir --windowed ^
    --name Ciceron --icon "%CD%\assets\ciceron.ico" --add-data "%CD%\assets\ciceron.png;assets" ^
    --collect-data ziamath --collect-data ziafont --collect-data latex2mathml ^
    --add-data "%CD%\paquetes\happy-birthday\*.py;paquetes\happy-birthday" ^
    --add-data "%CD%\paquetes\happy-birthday\*.pyw;paquetes\happy-birthday" ^
    --add-data "%CD%\paquetes\happy-birthday\icono.*;paquetes\happy-birthday" ^
    --add-data "%CD%\paquetes\happy-birthday\ciceron.json;paquetes\happy-birthday" ^
    --add-data "%CD%\paquetes\happy-birthday\LEEME.txt;paquetes\happy-birthday" ^
    --distpath internos --workpath .compilacion --specpath .compilacion src\ciceron.pyw
if errorlevel 1 goto error
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onefile --console --name CiceronHost --icon "%CD%\assets\ciceron.ico" --distpath .salida --workpath .compilacion --specpath .compilacion src\browser_bridge.py
if errorlevel 1 goto error
copy /y ".salida\CiceronHost.exe" "internos\CiceronHost.exe" >nul
if errorlevel 1 goto error
echo Ejecutable actualizado. Usa Instalar.bat -Empaquetado para instalarlo.
pause
exit /b 0
:error
echo No se pudo crear el ejecutable.
pause
exit /b 1
