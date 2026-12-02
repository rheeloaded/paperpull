@echo off
setlocal
cd /d "%~dp0"
echo === Santander 1Plus Visa Card Documents setup ===

set "PYEXE="
where py >nul 2>&1 && set "PYEXE=py -3"
if not defined PYEXE where python >nul 2>&1 && set "PYEXE=python"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE (
    echo Python 3 was not found. Install it from https://www.python.org/downloads/
    pause
    exit /b 1
)

%PYEXE% -m venv .venv || goto :fail
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip || goto :fail
pip install -r requirements.txt || goto :fail

rem  The shared core. In a repo checkout it lives two levels up; a standalone
rem  install ships a vendored wheel in core\ instead.
if exist "..\..\core\pyproject.toml" (
    pip install -e "..\..\core" || goto :fail
) else (
    for %%W in ("core\paperpull_core-*.whl") do pip install "%%W" || goto :fail
)
rem The 400 MB browser download is NOT part of setup. Any Chromium-based
rem browser already on this computer can be used, and on Windows Edge
rem always is. If none is found, login.bat offers the download then, when
rem somebody is present to agree to it.

echo.
echo Setup complete. Then run login.bat, sign in and keep the browser open,
echo then press Record steps in the panel and click your way to one document.
pause
exit /b 0

:fail
echo.
echo Setup FAILED - see messages above.
pause
exit /b 1
