@echo off
setlocal EnableExtensions
title AutoChemy Launcher

pushd "%~dp0" >nul 2>nul
if errorlevel 1 (
    echo.
    echo ========================================================================
    echo   AutoChemy could not access its folder:
    echo   "%~dp0"
    echo ========================================================================
    echo.
    echo   If you downloaded AutoChemy as a ZIP file, right-click the ZIP file,
    echo   choose "Extract All...", and run "Start AutoChemy.bat" from inside
    echo   the extracted folder.
    echo.
    pause
    exit /b 1
)

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
if "%ROOT_DIR:~-1%"==":" set "ROOT_DIR=%ROOT_DIR%\"
set "LAUNCH_PY=%~dp0launch_autochemy.py"
set "APP_PY=%~dp0autochemy.py"
set "USER_DATA=%~dp0AutoChemy_User_Data"
set "RC=1"
set "LAUNCH_DONE="

echo.
echo Starting AutoChemy... Please wait while your Python environment is detected.
echo.

REM Guard against launching directly inside an unextracted ZIP or incomplete copy
if not exist "%LAUNCH_PY%" goto :missing_files
if not exist "%APP_PY%" goto :missing_files

if not exist "%USER_DATA%" mkdir "%USER_DATA%" >nul 2>nul

REM Clear potentially conflicting external Python / Tcl / Tk environment variables
set "PYTHONHOME="
set "PYTHONPATH="
set "TCL_LIBRARY="
set "TK_LIBRARY="

REM 1. Fast path: previously verified Python on Windows
if exist "%USER_DATA%\.autochemy_ready_Windows" (
    set "CAND="
    set /p CAND=<"%USER_DATA%\.autochemy_ready_Windows"
    call :try_python %*
    if defined LAUNCH_DONE goto :handle_rc
)

REM 2. Project local .venv
set "CAND=%~dp0.venv\Scripts\python.exe"
call :try_python %*
if defined LAUNCH_DONE goto :handle_rc

REM 3. Windows Python Launcher (py -3)
call :try_py_launcher %*
if defined LAUNCH_DONE goto :handle_rc

REM 4. Standard python on PATH (excluding Windows Store stub via pure batch substitution)
for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined LAUNCH_DONE (
        set "CAND=%%~P"
        call :try_python %*
    )
)
if defined LAUNCH_DONE goto :handle_rc

REM 5. Common off-PATH Conda / Miniforge / Anaconda and python.org installs
for %%C in (
    "%UserProfile%\miniforge3\envs\autochemy\python.exe"
    "%UserProfile%\mambaforge\envs\autochemy\python.exe"
    "%UserProfile%\miniconda3\envs\autochemy\python.exe"
    "%UserProfile%\anaconda3\envs\autochemy\python.exe"
    "%LocalAppData%\miniforge3\envs\autochemy\python.exe"
    "%LocalAppData%\miniconda3\envs\autochemy\python.exe"
    "%ProgramData%\miniforge3\envs\autochemy\python.exe"
    "%ProgramData%\miniconda3\envs\autochemy\python.exe"
    "%ProgramData%\anaconda3\envs\autochemy\python.exe"
    "%UserProfile%\miniforge3\python.exe"
    "%UserProfile%\mambaforge\python.exe"
    "%UserProfile%\miniconda3\python.exe"
    "%UserProfile%\anaconda3\python.exe"
    "%LocalAppData%\miniforge3\python.exe"
    "%LocalAppData%\miniconda3\python.exe"
    "%ProgramData%\miniforge3\python.exe"
    "%ProgramData%\miniconda3\python.exe"
    "%ProgramData%\anaconda3\python.exe"
    "%LocalAppData%\Programs\Python\Python314\python.exe"
    "%LocalAppData%\Programs\Python\Python313\python.exe"
    "%LocalAppData%\Programs\Python\Python312\python.exe"
    "%LocalAppData%\Programs\Python\Python311\python.exe"
    "%LocalAppData%\Programs\Python\Python310\python.exe"
    "%ProgramFiles%\Python314\python.exe"
    "%ProgramFiles%\Python313\python.exe"
    "%ProgramFiles%\Python312\python.exe"
    "%ProgramFiles%\Python311\python.exe"
    "%ProgramFiles%\Python310\python.exe"
    "C:\Python314\python.exe"
    "C:\Python313\python.exe"
    "C:\Python312\python.exe"
    "C:\Python311\python.exe"
    "C:\Python310\python.exe"
) do (
    if not defined LAUNCH_DONE (
        set "CAND=%%~C"
        call :try_python %*
    )
)
if defined LAUNCH_DONE goto :handle_rc

REM 6. Deep PowerShell scan (Registry, py -0p, uv, pyenv, Jupyter, Conda envs) + zero-Python setup wizard
REM    NOTE: Do NOT pass -Root "%ROOT%" with a trailing backslash (breaks Windows CommandLineToArgvW quote parsing).
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"
echo No standard Python found yet. Running deep scan and setup wizard...
"%PS_EXE%" -STA -NoProfile -ExecutionPolicy Bypass -File "%~dp0launch_windows.ps1" %*
set "RC=%ERRORLEVEL%"
goto :handle_rc

:try_python
if defined LAUNCH_DONE exit /b 0
if not defined CAND exit /b 0
set "CAND=%CAND:"=%"
if not exist "%CAND%" exit /b 0
REM Pure batch check to skip Windows Store App Execution Alias stubs (never invokes external find.exe)
if /I not "%CAND:\Microsoft\WindowsApps\=%"=="%CAND%" exit /b 0
"%CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,6) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
echo Using Python: "%CAND%"
"%CAND%" "%LAUNCH_PY%" %*
set "RC=%ERRORLEVEL%"
set "LAUNCH_DONE=1"
exit /b 0

:try_py_launcher
if defined LAUNCH_DONE exit /b 0
where py >nul 2>nul
if errorlevel 1 exit /b 0
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,6) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
echo Using Windows Python Launcher (py -3)...
py -3 "%LAUNCH_PY%" %*
set "RC=%ERRORLEVEL%"
set "LAUNCH_DONE=1"
exit /b 0

:missing_files
echo ========================================================================
echo   AutoChemy files are missing or still inside an unextracted ZIP file!
echo ========================================================================
echo.
echo   Could not find:
echo     - launch_autochemy.py
echo     - autochemy.py
echo.
echo   Fix:
echo     1. Right-click the downloaded AutoChemy ZIP file.
echo     2. Choose "Extract All..." and extract to a normal folder
echo        (for example, C:\AutoChemy or Desktop\AutoChemy).
echo     3. Open the extracted folder and double-click "Start AutoChemy.bat".
echo.
set "RC=1"
pause
popd >nul 2>nul
exit /b %RC%

:handle_rc
if not defined RC set "RC=1"
if "%RC%"=="0" goto :finish_ok
if "%RC%"=="130" goto :finish_cancel

echo.
echo ========================================================================
echo   AutoChemy setup or launch encountered an issue (exit code %RC%).
echo ========================================================================
echo.
echo   Please check these logs (if they exist):
echo     - "%USER_DATA%\autochemy_launcher.log"
echo     - "%USER_DATA%\autochemy_launch.log"
echo     - "%USER_DATA%\autochemy_setup.log"
echo     - "%USER_DATA%\autochemy_launcher_ps.log"
echo.
call :show_log_tail "%USER_DATA%\autochemy_launch.log"
call :show_log_tail "%USER_DATA%\autochemy_launcher.log"
call :show_log_tail "%USER_DATA%\autochemy_launcher_ps.log"
echo   Quick manual fix if Python is missing or broken:
echo     winget install -e --id Python.Python.3.12
echo     or download from https://www.python.org/downloads/
echo     (be sure to check "Add python.exe to PATH" during installation).
echo.
pause
popd >nul 2>nul
exit /b %RC%

:show_log_tail
if not exist "%~1" exit /b 0
echo   --- %~nx1 ---
type "%~1"
echo.
exit /b 0

:finish_ok
popd >nul 2>nul
exit /b 0

:finish_cancel
echo.
echo Setup cancelled by user.
popd >nul 2>nul
exit /b 0
