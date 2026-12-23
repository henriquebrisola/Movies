@echo off
setlocal
chcp 65001 >nul 2>&1

:: Double-click to open the interactive menu,
:: drag-and-drop a movie file or folder onto this script to process it,
:: or pass CLI commands (e.g. AddSubToMovie.bat sync).
set "SCRIPT_DIR=%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python was not found in PATH.
    echo Install Python 3.10+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

python "%SCRIPT_DIR%AddSubToMovie.py" %*
set "EXIT_CODE=%ERRORLEVEL%"

:: Keep window open when launched by double-click or drag-and-drop (no explicit CLI subcommand)
if "%~1"=="" (
    pause
) else if exist "%~1" (
    echo.
    pause
)

exit /b %EXIT_CODE%
