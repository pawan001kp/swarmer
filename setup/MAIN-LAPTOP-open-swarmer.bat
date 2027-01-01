@echo off
rem For your main laptop with Windows. Opens Swarmer, which runs on your server laptop, in its own window.
rem Double-click it. The first time, it asks for the address. To change it, delete MAIN-LAPTOP-address.txt.
setlocal DisableDelayedExpansion
title Swarmer
cd /d "%~dp0"
set "SWARM_BAT=%~f0"
set "SWARM_DIR=%~dp0."
setlocal EnableDelayedExpansion
set "SAVED=MAIN-LAPTOP-address.txt"
set "CHECK=!TEMP!\swarmer-address-check.txt"

set "ADDR="
if exist "%SAVED%" set /p ADDR=<"%SAVED%"
call :check
if not errorlevel 1 goto open

echo Type the address of your server laptop. Swarmer shows it in Settings, under Devices.
echo It looks like http://192.168.1.20:8080
:ask
set "ADDR="
set /p "ADDR=Address: "
if not defined ADDR goto ask
set "ADDR=!ADDR: =!"
if not defined ADDR goto ask
if "!ADDR:~-1!"=="/" set "ADDR=!ADDR:~0,-1!"
if not defined ADDR goto ask
if /i not "!ADDR:~0,7!"=="http://" set "ADDR=http://!ADDR!"
call :check
if errorlevel 1 (
  echo That doesn't look right. It needs the number after the colon too, like http://192.168.1.20:8080
  goto ask
)
>"%SAVED%" echo(!ADDR!
if not exist "%SAVED%" echo The address couldn't be saved here, so you'll be asked again next time.

set "REPLY="
set /p "REPLY=Put a shortcut on the desktop? (y/n) "
if /i "!REPLY!"=="y" powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'Swarmer.lnk')); $s.TargetPath = $env:SWARM_BAT; $s.WorkingDirectory = $env:SWARM_DIR; $s.WindowStyle = 7; $s.Save()"

:open
for %%P in (
  "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
  "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
  "%ProgramFiles%\Google\Chrome\Application\chrome.exe"
  "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
  "%LocalAppData%\Google\Chrome\Application\chrome.exe"
) do if exist "%%~P" (
  start "" "%%~P" "--app=!ADDR!"
  exit /b 0
)
start "" "!ADDR!"
exit /b 0

rem Succeeds only when ADDR is http://name:number and nothing else. It goes through a file, so Windows never runs any of it.
:check
if not defined ADDR exit /b 1
>"!CHECK!" echo(!ADDR!
findstr /r /x /c:"http://[abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-][abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-]*:[0123456789][0123456789]*" "!CHECK!" >nul
set "RESULT=%ERRORLEVEL%"
del "!CHECK!" >nul 2>&1
exit /b %RESULT%
