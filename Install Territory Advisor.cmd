@echo off
rem Territory Advisor installer for new players. Installs the app for this Windows user only
rem (no administrator rights), adds a Start menu entry and starts it; the Setup page opens.
rem It downloads nothing. It needs Python 3.11 or newer from python.org.
setlocal
cd /d "%~dp0"
title Territory Advisor installer

set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 3)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 3)" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY goto nopython

echo Installing Territory Advisor for %USERNAME%...
echo.
%PY% -I "%~dp0tools\install.py" app install --start
if errorlevel 1 goto failed
echo.
echo Done. Territory Advisor is running: its icon is by the clock, and the Setup page shows
echo what works and what is missing. Start it later from the Start menu: Territory Advisor.
echo.
pause
exit /b 0

:nopython
echo Territory Advisor needs Python 3.11 or newer, and none was found.
echo.
echo  1. Get Python from https://www.python.org/downloads/windows/
echo  2. In its installer, tick "Add python.exe to PATH".
echo  3. Run this file again.
echo.
pause
exit /b 1

:failed
echo.
echo The install did not finish; the lines above say why. Nothing else on this PC was changed.
echo.
pause
exit /b 1
