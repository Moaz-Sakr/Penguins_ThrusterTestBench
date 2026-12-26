@echo off
rem Starts the Thruster Bench app. The first start creates .venv and installs the packages.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo First start: creating .venv with Python 3.10 ...
    py -3.10 -m venv .venv
    if errorlevel 1 goto no_python
)

".venv\Scripts\python.exe" -c "import PySide6, pyqtgraph, serial, numpy" 2>nul
if errorlevel 1 (
    echo Installing the packages, this takes a few minutes ...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto failed
)

".venv\Scripts\python.exe" main.py
if errorlevel 1 goto failed
exit /b 0

:no_python
echo.
echo Python 3.10 was not found. Install it from https://www.python.org/downloads/ and try again.
pause
exit /b 1

:failed
echo.
echo The app could not be started. The error is shown above.
pause
exit /b 1
