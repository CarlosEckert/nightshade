@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem ==========================================================================
rem  Nightshade - autostart setup
rem
rem  Put this file in the same folder as dimmer.py and double-click it. It:
rem    1. finds Python on this PC
rem    2. installs the two packages Nightshade needs: pystray and pillow
rem    3. adds a "Nightshade" shortcut to your Windows Startup folder, so the
rem       dimmer starts automatically, without a console window, when you log in
rem    4. starts Nightshade right away
rem
rem  Run it again to repair or to remove the autostart entry.
rem  If you move the folder with dimmer.py, run it again from the new place.
rem  Command line use:  install_autostart.bat /install   or   /uninstall
rem ==========================================================================
title Nightshade - autostart setup

set "SCRIPT=%~dp0dimmer.py"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LINK=%STARTUP%\Nightshade.lnk"
set "MODE=%~1"

if /i "%MODE%"=="/uninstall" goto :uninstall
if /i "%MODE%"=="/install" goto :install
if exist "%LINK%" goto :menu
goto :install

:menu
echo Nightshade already starts automatically when you log in.
echo.
echo   [R] Repair / reinstall
echo   [U] Remove from autostart
echo   [C] Cancel
echo.
choice /c RUC /n /m "Your choice: "
if errorlevel 3 goto :end
if errorlevel 2 goto :uninstall
goto :install

rem --------------------------------------------------------------------------
:install
if not exist "%SCRIPT%" (
    echo ERROR: dimmer.py was not found next to this file.
    echo Put install_autostart.bat in the same folder as dimmer.py and run it again.
    goto :fail
)

echo Looking for Python...
set "PY="
rem ("call" keeps this script running even if python is a .bat shim, e.g. pyenv-win)
call py -3 -c "import sys" >nul 2>&1 && set "PY=py -3"
if not defined PY (call python -c "import sys" >nul 2>&1 && set "PY=python")
if not defined PY (call python3 -c "import sys" >nul 2>&1 && set "PY=python3")
if not defined PY (
    echo ERROR: Python was not found.
    echo Install Python 3 from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup. Then run this file again.
    goto :fail
)

call %PY% -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Nightshade needs Python 3.8 or newer with tkinter.
    echo Reinstall Python from python.org and keep "tcl/tk and IDLE" ticked.
    goto :fail
)

rem pythonw.exe runs Python without a console window
set "PYW="
for /f "usebackq delims=" %%P in (`%PY% -c "import sys, os; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))"`) do set "PYW=%%P"
if not exist "%PYW%" (
    for /f "usebackq delims=" %%P in (`%PY% -c "import sys; print(sys.executable)"`) do set "PYW=%%P"
    echo Note: pythonw.exe was not found, so a console window will stay open while Nightshade runs.
)
echo Using: %PYW%

echo Installing required packages: pystray, pillow ...
call %PY% -m pip install --quiet --disable-pip-version-check "pystray>=0.19" "pillow>=10"
call %PY% -c "import pystray, PIL" >nul 2>&1
if errorlevel 1 (
    echo ERROR: the packages could not be installed. Check your internet connection
    echo and run this file again.
    goto :fail
)

echo Adding Nightshade to autostart...
set "NS_LINK=%LINK%"
set "NS_TARGET=%PYW%"
set "NS_SCRIPT=%SCRIPT%"
set "NS_DIR=%~dp0"
powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:NS_LINK); $s.TargetPath = $env:NS_TARGET; $s.Arguments = [char]34 + $env:NS_SCRIPT + [char]34; $s.WorkingDirectory = $env:NS_DIR; $s.Description = 'Nightshade screen dimmer'; $s.Save()"
if not exist "%LINK%" (
    echo ERROR: the autostart shortcut could not be created.
    goto :fail
)

echo Starting Nightshade...
start "" "%PYW%" "%SCRIPT%"

echo.
echo Done! Nightshade now starts automatically when you log in.
echo  - Its icon is on the right side of the taskbar. It may be hidden behind the ^^ arrow;
echo    drag it onto the taskbar to keep it visible.
echo  - Ctrl+Esc closes it. Run this file again to remove it from autostart.
goto :end

rem --------------------------------------------------------------------------
:uninstall
if exist "%LINK%" (
    del "%LINK%"
    echo Nightshade was removed from autostart.
) else (
    echo Nightshade was not in autostart.
)
echo If Nightshade is running right now, press Ctrl+Esc to close it.
goto :end

rem --------------------------------------------------------------------------
:fail
echo.
echo Setup did not finish.
if "%MODE%"=="" pause
exit /b 1

:end
echo.
if "%MODE%"=="" pause
exit /b 0
