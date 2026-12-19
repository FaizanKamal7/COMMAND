@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || python -m venv .venv || goto :err
)
.venv\Scripts\python -m pip install -q -r requirements.txt || goto :err
if not exist .env copy .env.example .env >nul
start "" /b cmd /c "timeout /t 3 >nul & start http://localhost:8000"
.venv\Scripts\python -m uvicorn app.main:app --port 8000
goto :eof
:err
echo Setup failed. Check that Python 3.11 or newer is installed.
pause
