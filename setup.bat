@echo off
rem ============================================================================
rem  LIN Monitor - offline setup
rem
rem  Creates the virtual environment (.venv) and installs every dependency from
rem  the wheel files in the "packages" folder. No internet access is needed.
rem  (To fill the folder, run download_packages.bat once on a machine with internet.)
rem
rem  Usage:  setup.bat [/dev] [/recreate] [/nopause]
rem    /dev       also install the development tools (pytest, ruff, mypy ...)
rem    /recreate  delete an existing .venv first
rem    /nopause   do not wait for a key at the end
rem ============================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PKG=%~dp0packages"
set "VENV=%~dp0.venv"
set "REQ=requirements.txt"
set "RECREATE=0"
set "NOPAUSE=0"

:parse
if "%~1"=="" goto :parsed
if /I "%~1"=="/dev" set "REQ=requirements-dev.txt"
if /I "%~1"=="/recreate" set "RECREATE=1"
if /I "%~1"=="/nopause" set "NOPAUSE=1"
if /I "%~1"=="/?" goto :help
if /I "%~1"=="-h" goto :help
shift
goto :parse
:parsed

echo.
echo === LIN Monitor setup ===

rem ---- 1. Python 3.12 -------------------------------------------------------
set "PY="
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=py -3.12"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo [ERROR] Python 3.12 was not found. Install it from python.org and tick "Add python.exe to PATH",
    echo         or make sure the "py -3.12" launcher works. The wheels in packages\ are built for 3.12.
    goto :fail
)
for /f "delims=" %%V in ('%PY% -c "import sys; print(sys.version.split()[0])"') do set "PYVER=%%V"
echo [1/4] Using Python %PYVER% (%PY%)

rem ---- 2. wheel files -------------------------------------------------------
dir /b "%PKG%\*.whl" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] No .whl files in "%PKG%".
    echo         Copy the wheel files there, or run download_packages.bat on a machine with internet.
    goto :fail
)
if not exist "%REQ%" (
    echo [ERROR] %REQ% not found next to setup.bat.
    goto :fail
)

rem ---- 3. virtual environment ----------------------------------------------
if "%RECREATE%"=="1" if exist "%VENV%" (
    echo [2/4] Removing the existing .venv
    rmdir /s /q "%VENV%"
    if exist "%VENV%" (
        echo [ERROR] Could not delete .venv - close programs that use it and try again.
        goto :fail
    )
)
if exist "%VENV%\Scripts\python.exe" (
    echo [2/4] Reusing the existing virtual environment .venv
) else (
    echo [2/4] Creating the virtual environment .venv
    %PY% -m venv "%VENV%"
    if errorlevel 1 goto :fail
)
set "VPY=%VENV%\Scripts\python.exe"

rem ---- 4. install from the wheels ------------------------------------------
echo [3/4] Installing the libraries from packages\ (%REQ%)
"%VPY%" -m pip install --no-index --find-links "%PKG%" -r "%REQ%"
if errorlevel 1 (
    echo [ERROR] Installing the libraries failed. A wheel may be missing from packages\ -
    echo         run download_packages.bat again with internet, or copy the missing file.
    goto :fail
)

echo [4/4] Installing LIN Monitor itself (editable)
"%VPY%" -m pip install --no-index --find-links "%PKG%" --no-deps -e .
if errorlevel 1 (
    echo [ERROR] Installing the project failed. packages\ must also contain the build tools
    echo         listed in requirements-build.txt ^(download_packages.bat fetches them^).
    goto :fail
)

rem ---- check ---------------------------------------------------------------
"%VPY%" -c "import PySide6, ldfparser, lin_core, lin_hw, lin_app, lin_gui; print('Imports OK')"
if errorlevel 1 (
    echo [ERROR] The installation finished but the imports failed.
    goto :fail
)

echo.
echo Setup finished. Start the program with run.bat
echo   or:  "%VENV%\Scripts\lin-monitor.exe"
if "%NOPAUSE%"=="0" pause
endlocal & exit /b 0

:help
echo Usage: setup.bat [/dev] [/recreate] [/nopause]
echo   /dev       also install the development tools ^(pytest, ruff, mypy ...^)
echo   /recreate  delete an existing .venv first
echo   /nopause   do not wait for a key at the end
exit /b 0

:fail
echo.
echo Setup FAILED.
if "%NOPAUSE%"=="0" pause
endlocal & exit /b 1
