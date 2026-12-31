@echo off
rem First run: installs everything and asks for your keys. After that it just starts.
cd /d "%~dp0"
set PY=py -3
%PY% --version >nul 2>&1 || set PY=python
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
  echo Python 3.10 or newer is needed. Get it from python.org/downloads and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist venv\Scripts\python.exe %PY% -m venv venv
fc /b requirements.txt venv\installed.txt >nul 2>&1
if errorlevel 1 (
  echo Installing. This takes a few minutes the first time.
  venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo The install didn't finish. Check your internet and run this again.
    pause
    exit /b 1
  )
  copy /y requirements.txt venv\installed.txt >nul
)
if not exist .env (
  venv\Scripts\python manage.py keys
  venv\Scripts\python manage.py check
)
venv\Scripts\python manage.py run
pause
