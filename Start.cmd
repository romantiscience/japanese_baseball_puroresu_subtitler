@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Chinese/Japanese Sports English Subtitler

echo.
echo  Chinese/Japanese Sports English Subtitler
echo  ---------------------
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
where python >nul 2>nul && set "PY=python"
if not defined PY goto nopython

if not exist ".venv\Scripts\python.exe" (
  echo  Setting up this app's own Python folder. One-time, a few seconds.
  %PY% -m venv .venv
  if errorlevel 1 goto fail
)

echo  Checking the Python library the app needs ^(requests^) ...
".venv\Scripts\python.exe" -c "import requests" >nul 2>nul
if errorlevel 1 (
  echo  Installing requests from the normal Python package index ...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo.
    echo  Could not install requests from pypi.org.
    echo  Slow or blocked connection? Use the Tsinghua mirror instead:
    echo    .venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple requests
    echo  Then run Start.cmd again.
    goto fail
  )
)

if not exist ".env" (
  copy /y ".env.example" ".env" >nul
  echo  Created .env. It may stay empty; you can type API keys on the Start Here page.
)

set "PORT=7860"
echo.
echo  Starting the local server. Keep this window open while you work.
echo.
echo    Workspace : http://127.0.0.1:%PORT%/webgui.html
echo    Setup     : http://127.0.0.1:%PORT%/starthere.html
echo.
echo  If the browser does not open on its own, copy one of those addresses.
echo.
".venv\Scripts\python.exe" -m jss gui --port %PORT%
echo.
echo  The server has stopped. Nothing is running any more.
pause
exit /b 0

:nopython
echo  Python was not found on this machine.
echo.
echo  Install Python 3.10 or newer:
echo    https://www.python.org/downloads/windows/
echo  During installation, tick "Add python.exe to PATH".
echo  Then run Start.cmd again.
echo.
pause
exit /b 1

:fail
echo.
echo  Startup failed. Read the messages above, or see README.md.
pause
exit /b 1
