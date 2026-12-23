@echo off
setlocal
cd /d "%~dp0"
set "HERE=%~dp0"
if not "%HERE:~90,1%"=="" (
  echo This folder path is too long for Windows Python packages:
  echo   %HERE%
  echo Copy the project to a short path such as C:\food-rescue-matcher and run start.bat there.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -c "import fastapi, uvicorn, psycopg_pool, pymongo, sklearn" 2>nul
if errorlevel 1 (
  echo Installing Python packages, first run only...
  python -m venv .venv || goto failed
  .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto failed
)
if "%~1"=="" (.venv\Scripts\python.exe manage.py start) else (.venv\Scripts\python.exe manage.py %*)
if errorlevel 1 goto failed
exit /b 0
:failed
echo Something went wrong. Read the message above.
pause
exit /b 1
