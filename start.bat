@echo off
rem Starts Swarmer on Windows. The first time, it also installs what it needs.
setlocal
title Swarmer
cd /d "%~dp0"
if not exist start.py goto unzip

set "PY="
call :try py -3
if not defined PY call :try python
if not defined PY call :try python3
if not defined PY goto nopython

%PY% start.py %*
if errorlevel 1 goto failed
exit /b 0

:try
%* -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 set "PY=%*"
exit /b 0

:unzip
echo The rest of Swarmer is not next to this file.
echo If you opened it from inside the ZIP, close this window, right-click the ZIP,
echo choose "Extract All", and open start.bat in the new folder.
goto failed

:nopython
echo Swarmer needs Python 3.10 or newer, and it wasn't found on this computer.
echo Get it from https://www.python.org/downloads/ and run the installer.
echo If it shows a box called "Add python.exe to PATH", tick it. Then open start.bat again.

:failed
echo.
pause
exit /b 1
