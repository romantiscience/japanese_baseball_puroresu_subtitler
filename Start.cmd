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
  echo  Setting up this app's own Python folder (.venv). One-time, takes a few seconds.
  %PY% -m venv .venv || goto fail
)

echo  Checking the one Python library this app needs (requests); installing it locally if missing.
".venv\Scripts\python.exe" -c "import requests" >nul 2>nul || ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto fail

if not exist ".env" (
  copy /y ".env.example" ".env" >nul
  echo  Created the settings file .env (safe to leave empty - you can type keys on the Start Here page).
)

echo.
echo  Opening the guided setup page in your browser. Keep this window open while you use the app.
echo  Close this window when you are finished.
echo.
".venv\Scripts\python.exe" -m jss gui --port 7860
echo.
echo  The local server has stopped. Nothing is running any more.
pause
exit /b 0

:fail
echo.
echo  Startup failed. Check the messages above, then see README.md.
pause
exit /b 1
