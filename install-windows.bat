@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Nocturne - Windows Setup

rem ----------------------------------------------------------------
rem  Automatic installer for Nocturne on Windows:
rem   1. Creates virtual environment "venv"
rem   2. Installs dependencies from requirements.txt
rem   3. Creates "Nocturne" shortcut on Desktop with assets\icon.ico
rem      and target venv\Scripts\pythonw.exe -m desktop.app (no console)
rem ----------------------------------------------------------------

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

echo ============================================================
echo   Nocturne - Windows Setup
echo ============================================================
echo.

rem --- 1. Find Python (py launcher first, then python) ---
where py >nul 2>nul
if errorlevel 1 goto TRY_PYTHON
set "PY_CMD=py -3"
goto FOUND_PYTHON

:TRY_PYTHON
where python >nul 2>nul
if errorlevel 1 goto NO_PYTHON
set "PY_CMD=python"

:FOUND_PYTHON
echo [1/4] Python command: %PY_CMD%
if not exist "%ROOT%\venv\Scripts\python.exe" goto CREATE_VENV
echo       Virtual environment already exists: %ROOT%\venv
goto VENV_READY

:CREATE_VENV
echo       Creating virtual environment: %ROOT%\venv
%PY_CMD% -m venv "%ROOT%\venv"
if errorlevel 1 goto VENV_FAIL

:VENV_READY
set "VENV_PY=%ROOT%\venv\Scripts\python.exe"
set "VENV_PYW=%ROOT%\venv\Scripts\pythonw.exe"

echo [2/4] Installing dependencies from requirements.txt ...
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 goto PIP_FAIL
"%VENV_PY%" -m pip install -r "%ROOT%\requirements.txt"
if errorlevel 1 goto PIP_FAIL

echo [3/4] Checking icon and entry point ...
if not exist "%ROOT%\assets\icon.ico" echo       WARNING: assets\icon.ico not found, shortcut will use default icon.

echo [4/4] Creating "Nocturne" shortcut on Desktop (pythonw.exe, no console) ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $root='%ROOT%'; $pyw='%VENV_PYW%'; $ico=Join-Path $root 'assets\icon.ico'; $desktop=[Environment]::GetFolderPath('Desktop'); if (-not $desktop) { throw 'Desktop folder not found' }; $ws=New-Object -ComObject WScript.Shell; $lnk=$ws.CreateShortcut((Join-Path $desktop 'Nocturne.lnk')); $lnk.TargetPath=$pyw; $lnk.Arguments='-m desktop.app'; $lnk.WorkingDirectory=$root; if (Test-Path $ico) { $lnk.IconLocation=($ico + ',0') }; $lnk.Description='Nocturne'; $lnk.Save()"
if errorlevel 1 goto SHORTCUT_FAIL

echo.
echo ============================================================
echo   DONE! Shortcut "Nocturne" created on your Desktop.
echo   Start the app by double-clicking it (runs via pythonw.exe).
echo.
echo   For music playback install mpv (https://mpv.io/installation/)
echo   or run: winget install mpv
echo ============================================================
pause
exit /b 0

:NO_PYTHON
echo ERROR: Python 3 was not found (neither "py" nor "python" in PATH).
echo Install Python 3.11+ from https://www.python.org/downloads/
echo Enable "Add python.exe to PATH" during setup, then run this file again.
goto FAIL

:VENV_FAIL
echo ERROR: failed to create virtual environment.
goto FAIL

:PIP_FAIL
echo ERROR: failed to install packages from requirements.txt.
goto FAIL

:SHORTCUT_FAIL
echo ERROR: failed to create Desktop shortcut via PowerShell.
goto FAIL

:FAIL
echo.
pause
exit /b 1
