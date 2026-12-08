@echo off
rem ============================================================================
rem  LIN Monitor - fetch the wheel files into the "packages" folder
rem
rem  Needs internet and Python 3.12. Run it once (on any machine), then copy the
rem  project folder - including packages\ - to the machine without internet and
rem  run setup.bat there. Wheels are chosen for Windows 64-bit and Python 3.12,
rem  whatever machine this runs on.
rem
rem  Usage:  download_packages.bat [/dev] [/nopause]
rem    /dev   also download the development tools (pytest, ruff, mypy ...)
rem ============================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PKG=%~dp0packages"
set "REQ=requirements.txt"
set "NOPAUSE=0"

:parse
if "%~1"=="" goto :parsed
if /I "%~1"=="/dev" set "REQ=requirements-dev.txt"
if /I "%~1"=="/nopause" set "NOPAUSE=1"
shift
goto :parse
:parsed

set "PY="
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=py -3.12"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo [ERROR] Python 3.12 or newer was not found.
    goto :fail
)

if not exist "%PKG%" mkdir "%PKG%"

echo Downloading %REQ% and requirements-build.txt into packages\ ...
%PY% -m pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp ^
    --dest "%PKG%" -r "%REQ%" -r requirements-build.txt
if errorlevel 1 (
    echo [ERROR] Download failed. Check the internet connection and the messages above.
    goto :fail
)

echo.
echo Done. The wheel files are in "%PKG%".
if "%NOPAUSE%"=="0" pause
endlocal & exit /b 0

:fail
echo.
echo Download FAILED.
if "%NOPAUSE%"=="0" pause
endlocal & exit /b 1
