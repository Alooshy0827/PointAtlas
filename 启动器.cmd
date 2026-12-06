@echo off
rem ============================================================
rem  PointAtlas launcher - ASCII ONLY ON PURPOSE.
rem
rem  Reason: cmd.exe parses a .cmd file with the *current* code page
rem  and `chcp` only affects lines after it runs. If the file contains
rem  any non-ASCII character and the console code page differs from the
rem  file encoding, cmd splits lines mid-way and tries to execute half a
rem  sentence as a command. Symptom: double-click opens a window that
rem  flashes and closes, doing nothing.
rem
rem  Keeping this file pure ASCII removes the whole class of bugs.
rem  All Chinese UI text lives in launcher.py (a real GUI).
rem ============================================================
setlocal EnableExtensions
title PointAtlas Launcher

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "PY=%ROOT%\.venv\Scripts\python.exe"

cd /d "%ROOT%"

if not exist "%PY%" goto no_python
if not exist "%ROOT%\launcher.py" goto no_launcher

rem Prefer pythonw.exe so double-click shows only the GUI, no console window.
set "PYW=%PY:python.exe=pythonw.exe%"
if exist "%PYW%" (
    start "" "%PYW%" "%ROOT%\launcher.py"
    exit /b 0
)

"%PY%" -u launcher.py
if errorlevel 1 pause
exit /b 0

:no_python
echo [ERROR] Python not found:
echo         %PY%
echo Open this file in Notepad and fix the PY line.
pause
exit /b 1

:no_launcher
echo [ERROR] launcher.py not found in:
echo         %ROOT%
pause
exit /b 1
