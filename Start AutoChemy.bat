@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "ROOT=%~dp0"
set "LAUNCH_PY=%ROOT%launch_autochemy.py"
set "USER_DATA=%ROOT%AutoChemy_User_Data"
if not exist "%USER_DATA%" mkdir "%USER_DATA%" >nul 2>nul

REM 1. Fast path: previously verified Python on Windows
if exist "%USER_DATA%\.autochemy_ready_Windows" (
    set "BOOT_PY="
    set /p BOOT_PY=<"%USER_DATA%\.autochemy_ready_Windows"
    call :try_boot_saved %*
    if defined BOOT_DONE goto :handle_rc
)

REM 2. Project local .venv
if exist "%ROOT%.venv\Scripts\python.exe" (
    "%ROOT%.venv\Scripts\python.exe" "%LAUNCH_PY%" %*
    set "RC=%ERRORLEVEL%"
    goto :handle_rc
)

REM 3. Windows Python Launcher (py -3)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,6) else 1)" >nul 2>nul
    if not errorlevel 1 (
        py -3 "%LAUNCH_PY%" %*
        set "RC=%ERRORLEVEL%"
        goto :handle_rc
    )
)

REM 4. Standard python on PATH (excluding Windows Store stub)
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo "%%~P" | find /I "\Microsoft\WindowsApps\" >nul
    if errorlevel 1 (
        "%%~P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,6) else 1)" >nul 2>nul
        if not errorlevel 1 (
            "%%~P" "%LAUNCH_PY%" %*
            set "RC=%ERRORLEVEL%"
            goto :handle_rc
        )
    )
)

REM 5. Deep scan (Conda, Miniforge, Anaconda, Jupyter, Registry, uv, pyenv) + zero-Python setup UI
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%ROOT%launch_windows.ps1" -Root "%ROOT%" %*
set "RC=%ERRORLEVEL%"
goto :handle_rc

:try_boot_saved
set "BOOT_DONE="
if not defined BOOT_PY exit /b 0
set "BOOT_PY=%BOOT_PY:"=%"
if not exist "%BOOT_PY%" exit /b 0
echo "%BOOT_PY%" | find /I "\Microsoft\WindowsApps\" >nul
if not errorlevel 1 exit /b 0
"%BOOT_PY%" "%LAUNCH_PY%" %*
set "RC=%ERRORLEVEL%"
set "BOOT_DONE=1"
exit /b 0

:handle_rc
if "%RC%"=="0" exit /b 0
if "%RC%"=="2" exit /b 2
echo.
echo AutoChemy setup or launch encountered an issue (exit code %RC%).
echo Check logs in: "%USER_DATA%\autochemy_launch.log" and "%USER_DATA%\autochemy_setup.log"
echo.
pause
exit /b %RC%
