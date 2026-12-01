@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Japan Sports Subtitler

echo.
echo  Japan Sports Subtitler
echo  ---------------------
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo  Python was not found.
  echo  Install Python 3.10 or newer from https://www.python.org/downloads/windows/
  echo  and tick "Add python.exe to PATH", then run Start.cmd again.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo  Creating private Python environment .venv ...
  %PY% -m venv .venv || goto fail
)

echo  Ensuring the local requests library is installed ...
".venv\Scripts\python.exe" -c "import requests" >nul 2>nul || ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto fail

if not exist ".env" (
  copy /y ".env.example" ".env" >nul
  echo  Created .env - add your API keys there, or type them on the Start Here page.
)

echo.
echo  Opening the guided setup page. The console window must stay open.
echo  Close this window when you are finished.
echo.
".venv\Scripts\python.exe" -m jss gui --port 7860
echo.
echo  Server stopped.
pause
exit /b 0

:fail
echo.
echo  Startup failed. Check the messages above, then see README.md.
pause
exit /b 1
