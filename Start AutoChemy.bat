@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "ROOT=%~dp0"
set "CFG=%ROOT%AutoChemy_User_Data\.autochemy_ready"
set "REQ=%ROOT%requirements.txt"

if not exist "%ROOT%AutoChemy_User_Data" mkdir "%ROOT%AutoChemy_User_Data"

REM One-time migration from older setup flag
if exist "%ROOT%AutoChemy_User_Data\.launcher_setup_ok" if not exist "%CFG%" (
    call :find_python
    if defined PYCMD (
        echo %PYCMD%> "%CFG%"
        del "%ROOT%AutoChemy_User_Data\.launcher_setup_ok" >nul 2>nul
    )
)

REM --- Already set up: try to launch AutoChemy ---
if exist "%CFG%" (
    set "PYCMD="
    set /p PYCMD=<"%CFG%"

    if defined PYCMD (
        call :validate_saved_python
        if not errorlevel 1 (
            start "" "%PYCMD%" "%ROOT%autochemy.py"
            exit /b 0
        )
    )

    REM Saved command is invalid or missing (e.g. copied from another PC)
    del "%CFG%" >nul 2>nul
)

REM --- First time only: Python + Python libraries ---
title AutoChemy - first-time setup

call :find_python
if defined PYCMD goto :first_setup
goto :no_python

:find_python
set "PYCMD="
if exist "%ROOT%.venv\Scripts\python.exe" (
    call :try_python "%ROOT%.venv\Scripts\python.exe"
    if defined PYCMD exit /b 0
)
for %%C in (
    "%UserProfile%\miniforge3\envs\autochemy\python.exe"
    "%UserProfile%\mambaforge\envs\autochemy\python.exe"
    "%UserProfile%\miniconda3\envs\autochemy\python.exe"
    "%UserProfile%\anaconda3\envs\autochemy\python.exe"
) do (
    if exist %%C (
        call :try_python %%C
        if defined PYCMD exit /b 0
    )
)
for %%P in ("py -3.14" "py -3.13" "py -3.12" "py -3.11" "py -3.10" "py -3" "python" "python3") do (
    call :try_python %%~P
    if defined PYCMD exit /b 0
)
for %%D in (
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
    "%UserProfile%\miniforge3\python.exe"
    "%UserProfile%\miniconda3\python.exe"
    "%UserProfile%\anaconda3\python.exe"
) do (
    if exist %%D (
        call :try_python %%D
        if defined PYCMD exit /b 0
    )
)
exit /b 1

:validate_saved_python
if exist "%PYCMD%" (
    "%PYCMD%" -c "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)" >nul 2>nul
    exit /b %errorlevel%
)
%PYCMD% -c "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 exit /b 1
for /f "delims=" %%E in ('%PYCMD% -c "import sys; print(sys.executable)" 2^>nul') do set "PYCMD=%%E"
exit /b 0

:first_setup
echo        _         _         ____  _
echo       / \  _   _^| ^|_ ___  / ___^|^| ^|__   ___ _ __ ___  _   _
echo      / _ \^| ^| ^| ^| __/ _ \^| ^|    ^| '_ \ / _ \ '_ ` _ \^| ^| ^| ^|
echo     / ___ \ ^|_^| ^| ^|^| (_) ^| ^|___ ^| ^| ^| ^|  __/ ^| ^| ^| ^| ^| ^|_^| ^|
echo    /_/   \_\__,_^|\__\___/ \____^|^|_^| ^|_^|\___^|_^| ^|_^| ^|_^|\__, ^|
echo                                                       ^|___/
echo.
echo  AutoChemy - first-time setup
echo  Using Python: %PYCMD%
echo  Checking Python libraries...
echo.

"%PYCMD%" -c "import pandas, numpy, matplotlib, PIL, ase" >nul 2>nul
if errorlevel 1 (
    echo  Some libraries are missing.
    call :ask_install
    if errorlevel 1 (
        echo  Cancelled. Run Start AutoChemy.bat again when ready.
        pause
        exit /b 1
    )
    echo  Launching Setup UI...
    "%PYCMD%" "%ROOT%install_deps.py" "%REQ%"
    if errorlevel 1 (
        echo  Install failed. Check internet and try again.
        pause
        exit /b 1
    )
    "%PYCMD%" -c "import pandas, numpy, matplotlib, PIL, ase" >nul 2>nul
    if errorlevel 1 (
        echo  Libraries still missing after install.
        pause
        exit /b 1
    )
)

echo  Setup complete. Opening AutoChemy...
echo %PYCMD%> "%CFG%"
start "" "%PYCMD%" "%ROOT%autochemy.py"
exit /b 0

:no_python
set "ANY_PY="
set "HELPER_OUT=%ROOT%AutoChemy_User_Data\.helper_python.txt"
if exist "%HELPER_OUT%" del "%HELPER_OUT%" >nul 2>nul

call :find_any_python_tk
if defined ANY_PY if exist "%ROOT%setup_env_helper.py" (
    echo  Compatible Python 3.10+ not found. Launching Environment Setup Assistant...
    "%ANY_PY%" "%ROOT%setup_env_helper.py" "Python 3.10+ (with tkinter) was not found. Choose Route 1 (Admin/Command Line) or Route 2 (Miniforge Conda)." "%HELPER_OUT%"
    if errorlevel 1 exit /b 1
    if exist "%HELPER_OUT%" (
        set /p PYCMD=<"%HELPER_OUT%"
        del "%HELPER_OUT%" >nul 2>nul
        if defined PYCMD goto :first_setup
    )
    exit /b 1
)

echo.
echo  Python 3.10+ (with tkinter) is not installed.
echo  Opening setup options popup...
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $f = New-Object System.Windows.Forms.Form; $f.Text = 'AutoChemy - Environment Setup'; $f.Size = New-Object System.Drawing.Size(560,290); $f.StartPosition = 'CenterScreen'; $f.FormBorderStyle = 'FixedDialog'; $f.MaximizeBox = $false; $f.MinimizeBox = $false; $lbl = New-Object System.Windows.Forms.Label; $lbl.Text = 'Python 3.10+ (with tkinter) was not found on this PC.' + [Environment]::NewLine + [Environment]::NewLine + 'Do you have Administrative rights? Choose a setup route:'; $lbl.Location = New-Object System.Drawing.Point(20,18); $lbl.Size = New-Object System.Drawing.Size(510,55); $lbl.Font = New-Object System.Drawing.Font('Segoe UI',10); $f.Controls.Add($lbl); $tag = 0; $b1 = New-Object System.Windows.Forms.Button; $b1.Text = 'Route 1 (Admin): Install Python 3.12 + All Modules (One-Click)'; $b1.Location = New-Object System.Drawing.Point(20,85); $b1.Size = New-Object System.Drawing.Size(505,36); $b1.Add_Click({ $script:tag = 10; $f.Close() }); $f.Controls.Add($b1); $b2 = New-Object System.Windows.Forms.Button; $b2.Text = 'Route 2 (No Admin): Install Miniforge + Conda autochemy Env (One-Click)'; $b2.Location = New-Object System.Drawing.Point(20,130); $b2.Size = New-Object System.Drawing.Size(505,36); $b2.Add_Click({ $script:tag = 20; $f.Close() }); $f.Controls.Add($b2); $b3 = New-Object System.Windows.Forms.Button; $b3.Text = 'Open python.org Download Page (Install Manually, then Continue)'; $b3.Location = New-Object System.Drawing.Point(20,175); $b3.Size = New-Object System.Drawing.Size(375,32); $b3.Add_Click({ $script:tag = 30; $f.Close() }); $f.Controls.Add($b3); $b4 = New-Object System.Windows.Forms.Button; $b4.Text = 'Cancel'; $b4.Location = New-Object System.Drawing.Point(405,175); $b4.Size = New-Object System.Drawing.Size(120,32); $b4.Add_Click({ $script:tag = 0; $f.Close() }); $f.Controls.Add($b4); $f.Topmost = $true; [void]$f.ShowDialog(); exit $script:tag"
set "CHOICE=%ERRORLEVEL%"

if "%CHOICE%"=="10" goto :route_admin_win
if "%CHOICE%"=="20" goto :route_conda_win
if "%CHOICE%"=="30" goto :route_web_win
echo  Cancelled.
exit /b 1

:route_admin_win
echo  Installing Python 3.12 via command line...
where winget >nul 2>nul
if not errorlevel 1 (
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    call :find_python
    if defined PYCMD goto :first_setup
)
echo  Downloading official Python 3.12 installer from python.org...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $exe = Join-Path $env:TEMP 'python-3.12-installer.exe'; Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $exe -UseBasicParsing; Start-Process -FilePath $exe -ArgumentList '/passive','PrependPath=1','Include_test=0' -Wait; Remove-Item $exe -Force -ErrorAction SilentlyContinue"
call :find_python
if defined PYCMD goto :first_setup
echo  Could not detect newly installed Python automatically. Please reopen Start AutoChemy.bat.
pause
exit /b 1

:route_web_win
echo  Opening https://www.python.org/downloads/ in your browser...
echo  Remember to check "Add python.exe to PATH" during installation.
start "" "https://www.python.org/downloads/"
echo.
echo  After Python installation finishes, press any key to install modules and launch AutoChemy...
pause
call :find_python
if defined PYCMD goto :first_setup
echo  Python 3.10+ with tkinter was still not detected. Reopen Start AutoChemy.bat after installing Python.
pause
exit /b 1

:route_conda_win
echo  Setting up Miniforge + conda 'autochemy' environment (this takes 1-3 minutes)...
set "MF_RES=%ROOT%AutoChemy_User_Data\.miniforge_py.txt"
if exist "%MF_RES%" del "%MF_RES%" >nul 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $conda = (Get-Command conda -ErrorAction SilentlyContinue).Source; if (-not $conda) { foreach ($r in @((Join-Path $env:UserProfile 'miniforge3'), (Join-Path $env:UserProfile 'mambaforge'), (Join-Path $env:UserProfile 'miniconda3'), (Join-Path $env:UserProfile 'anaconda3'), (Join-Path $env:LocalAppData 'miniforge3'), (Join-Path $env:LocalAppData 'miniconda3'))) { $c = Join-Path $r 'Scripts\conda.exe'; if (Test-Path $c) { $conda = $c; break } } }; if (-not $conda) { $url = 'https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe'; $exe = Join-Path $env:TEMP 'Miniforge3-Windows-x86_64.exe'; Write-Host ('Downloading ' + $url + '...'); Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing; $dest = Join-Path $env:UserProfile 'miniforge3'; Write-Host ('Installing Miniforge into ' + $dest + '...'); Start-Process -FilePath $exe -ArgumentList ('/InstallationType=JustMe', '/RegisterPython=0', '/S', ('/D=' + $dest)) -Wait -NoNewWindow; Remove-Item $exe -Force -ErrorAction SilentlyContinue; $conda = Join-Path $dest 'Scripts\conda.exe' }; if (-not (Test-Path $conda)) { throw 'conda.exe not found after install' }; $croot = Split-Path (Split-Path $conda -Parent) -Parent; $envPy = Join-Path $croot 'envs\autochemy\python.exe'; if (Test-Path $envPy) { & $conda install -n autochemy python=3.12 tk pandas numpy matplotlib pillow ase paramiko -c conda-forge -y } else { & $conda create -n autochemy python=3.12 tk pandas numpy matplotlib pillow ase paramiko -c conda-forge -y }; if (-not (Test-Path $envPy)) { throw 'autochemy env python.exe not found' }; Set-Content -Path '%MF_RES%' -Value $envPy -Encoding ASCII"
if errorlevel 1 (
    echo  Miniforge setup failed. Try Route 1 or install Python 3.12 from https://www.python.org/downloads/
    pause
    exit /b 1
)
if exist "%MF_RES%" (
    set /p PYCMD=<"%MF_RES%"
    del "%MF_RES%" >nul 2>nul
)
if defined PYCMD goto :first_setup
pause
exit /b 1

:find_any_python_tk
set "ANY_PY="
for %%P in ("py -3" "python" "python3") do (
    call :try_any_python %%~P
    if defined ANY_PY exit /b 0
)
for %%D in (
    "%LocalAppData%\Programs\Python\Python39\python.exe"
    "%LocalAppData%\Programs\Python\Python38\python.exe"
    "%ProgramFiles%\Python39\python.exe"
    "%ProgramFiles%\Python38\python.exe"
    "%UserProfile%\miniforge3\python.exe"
    "%UserProfile%\miniconda3\python.exe"
    "%UserProfile%\anaconda3\python.exe"
) do (
    if exist %%D (
        call :try_any_python %%D
        if defined ANY_PY exit /b 0
    )
)
exit /b 1

:try_any_python
set "TRY=%~1"
if exist "%TRY%" (
    "%TRY%" -c "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 6) else 1)" >nul 2>nul
    if errorlevel 1 exit /b 1
    set "ANY_PY=%TRY%"
    exit /b 0
)
%TRY% -c "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 6) else 1)" >nul 2>nul
if errorlevel 1 exit /b 1
for /f "delims=" %%E in ('%TRY% -c "import sys; print(sys.executable)" 2^>nul') do set "ANY_PY=%%E"
if not defined ANY_PY exit /b 1
exit /b 0

:try_python
set "TRY=%~1"
if exist "%TRY%" (
    "%TRY%" -c "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)" >nul 2>nul
    if errorlevel 1 exit /b 1
    set "PYCMD=%TRY%"
    exit /b 0
)
%TRY% -c "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 exit /b 1
for /f "delims=" %%E in ('%TRY% -c "import sys; print(sys.executable)" 2^>nul') do set "PYCMD=%%E"
if not defined PYCMD exit /b 1
exit /b 0

:ask_install
powershell -NoProfile -ExecutionPolicy Bypass -Command "Add-Type -AssemblyName System.Windows.Forms; $m = 'Some Python libraries are missing.' + [Environment]::NewLine + [Environment]::NewLine + 'Install them now? (needs internet)'; $r = [System.Windows.Forms.MessageBox]::Show($m, 'AutoChemy', 'YesNo', 'Question'); if ($r -eq 'Yes') { exit 0 } else { exit 1 }"
exit /b %ERRORLEVEL%
