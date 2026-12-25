@echo off
setlocal
title Bot Control
cd /d "%~dp0"
set "LOG=%~dp0start.log"
echo Started %date% %time% > "%LOG%"
echo.
echo  Bot Control
echo  -----------

if exist ".venv\Scripts\python.exe" goto install

echo  Step 1 of 3: looking for Python...
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >> "%LOG%" 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto venv
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >> "%LOG%" 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto venv
echo.
echo  Python 3.11 or newer was not found. Install it from python.org, then try again.
goto failed

:venv
echo  Step 2 of 3: preparing a private Python folder...
%PY% -m venv .venv >> "%LOG%" 2>&1
if errorlevel 1 goto failed

:install
.venv\Scripts\python.exe -c "import anthropic, fastapi, httpx, imageio_ffmpeg, jsonschema, PIL, psutil, uvicorn, yaml" >nul 2>&1
if not errorlevel 1 goto run
echo  Step 3 of 3: downloading packages. This takes a minute or two the first time...
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt >> "%LOG%" 2>&1
if errorlevel 1 goto failed

:run
echo Setup finished, starting the app >> "%LOG%"
.venv\Scripts\python.exe -m app
echo App stopped with code %errorlevel% >> "%LOG%"
echo.
echo  The app has stopped.
pause
exit /b

:failed
echo FAILED >> "%LOG%"
echo.
echo  It did not work. The details are in start.log:
echo.
type "%LOG%"
echo.
pause
exit /b 1
