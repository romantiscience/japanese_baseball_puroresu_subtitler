@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv || goto fail
)
.venv\Scripts\python.exe -c "import requests; assert tuple(map(int,requests.__version__.split('.')[:3])) >= (2,32,5)" >nul 2>&1 || .venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
if not exist .env copy /y .env.example .env >nul
.venv\Scripts\python.exe -m jss gui || goto fail
exit /b 0
:fail
echo Startup failed. Install Python 3.10+ with Add python.exe to PATH, then check README.md.
pause
exit /b 1
