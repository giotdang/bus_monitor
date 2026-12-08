@echo off
rem Starts LIN Monitor from the virtual environment created by setup.bat.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\lin-monitor.exe" (
    echo The program is not installed yet. Run setup.bat first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\lin-monitor.exe"
endlocal
