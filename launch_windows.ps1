param(
    [string]$Root = $PSScriptRoot,
    [switch]$ForceSetup,
    [string]$Reason = "",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = 'Continue'

# Defensive sanitization against trailing backslashes or stray quotes from CommandLineToArgvW
if ($Root) { $Root = $Root.Trim().Trim('"').TrimEnd('\', '/') }
if (-not $Root -or -not (Test-Path -LiteralPath $Root -PathType Container)) {
    $Root = $PSScriptRoot.Trim().Trim('"').TrimEnd('\', '/')
}

$LaunchPy = Join-Path $Root 'launch_autochemy.py'
$UserData = Join-Path $Root 'AutoChemy_User_Data'
if (-not (Test-Path -LiteralPath $UserData -PathType Container)) {
    New-Item -ItemType Directory -Path $UserData -Force -ErrorAction SilentlyContinue | Out-Null
}
$PsLog = Join-Path $UserData 'autochemy_launcher_ps.log'

function Write-Log([string]$Message) {
    try {
        $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        Add-Content -LiteralPath $PsLog -Value "[$stamp] $Message" -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch {}
}

function Enable-Tls12 {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch {}
}

function Update-SessionPathFromRegistry {
    $parts = @()
    foreach ($regPath in @(
        'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Environment',
        'HKCU:\Environment'
    )) {
        try {
            $p = (Get-ItemProperty -Path $regPath -Name Path -ErrorAction Stop).Path
            if ($p) {
                foreach ($seg in ($p -split ';')) {
                    $exp = [Environment]::ExpandEnvironmentVariables($seg.Trim())
                    if ($exp) { $parts += $exp }
                }
            }
        } catch {}
    }
    if ($parts.Count -gt 0) {
        $cur = ($env:PATH -split ';') | Where-Object { $_ }
        $merged = New-Object System.Collections.Generic.List[string]
        $seen = @{}
        foreach ($item in ($parts + $cur)) {
            $k = $item.ToLowerInvariant()
            if (-not $seen.ContainsKey($k)) {
                $seen[$k] = $true
                $merged.Add($item)
            }
        }
        $env:PATH = ($merged -join ';')
    }
}

function Test-IsStoreStub([string]$ExePath) {
    if (-not $ExePath) { return $true }
    return ($ExePath -match '(?i)\\Microsoft\\WindowsApps\\python.*\.exe$')
}

function Clear-ConflictingPythonVars {
    Remove-Item Env:\PYTHONHOME -ErrorAction SilentlyContinue
    Remove-Item Env:\PYTHONPATH -ErrorAction SilentlyContinue
    Remove-Item Env:\TCL_LIBRARY -ErrorAction SilentlyContinue
    Remove-Item Env:\TK_LIBRARY -ErrorAction SilentlyContinue
}

function Add-CondaDllPath([string]$PyExe) {
    $prefix = Split-Path -Parent $PyExe
    if ((Split-Path -Leaf $prefix) -match '^(?i)(Scripts|bin)$') {
        $prefix = Split-Path -Parent $prefix
    }
    $isConda = (Test-Path -LiteralPath (Join-Path $prefix 'conda-meta')) -or (Test-Path -LiteralPath (Join-Path $prefix 'Library\bin'))
    $extra = @($prefix)
    if ($isConda) {
        $extra += @(
            (Join-Path $prefix 'Library\mingw-w64\bin'),
            (Join-Path $prefix 'Library\usr\bin'),
            (Join-Path $prefix 'Library\bin'),
            (Join-Path $prefix 'Scripts'),
            (Join-Path $prefix 'bin')
        )
    }
    $addList = @()
    foreach ($d in $extra) {
        if ($d -and (Test-Path -LiteralPath $d)) { $addList += $d }
    }
    if ($addList.Count -gt 0) {
        $env:PATH = (($addList -join ';') + ';' + $env:PATH)
    }
}

function Test-PythonExe([string]$PyExe) {
    if (-not $PyExe) { return $false }
    $clean = $PyExe.Trim().Trim('"')
    if (-not (Test-Path -LiteralPath $clean -PathType Leaf)) { return $false }
    if (Test-IsStoreStub $clean) { return $false }
    $oldPath = $env:PATH
    $oldHome = $env:PYTHONHOME
    $oldPyPath = $env:PYTHONPATH
    $oldTcl = $env:TCL_LIBRARY
    $oldTk = $env:TK_LIBRARY
    try {
        Clear-ConflictingPythonVars
        Add-CondaDllPath $clean
        $global:LASTEXITCODE = 1
        & $clean -c "import sys; raise SystemExit(0 if sys.version_info >= (3,6) else 1)" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $env:PATH = $oldPath
        if ($null -ne $oldHome) { $env:PYTHONHOME = $oldHome }
        if ($null -ne $oldPyPath) { $env:PYTHONPATH = $oldPyPath }
        if ($null -ne $oldTcl) { $env:TCL_LIBRARY = $oldTcl }
        if ($null -ne $oldTk) { $env:TK_LIBRARY = $oldTk }
    }
}

function Find-AnyPython {
    $cands = New-Object System.Collections.Generic.List[string]
    $seen = @{}
    function Add-Cand([string]$p) {
        if (-not $p) { return }
        $c = $p.Trim().Trim('"')
        if (-not $c -or (Test-IsStoreStub $c)) { return }
        $k = $c.ToLowerInvariant()
        if (-not $seen.ContainsKey($k)) {
            $seen[$k] = $true
            $cands.Add($c)
        }
    }

    # Saved ready caches + .venv
    foreach ($cfg in @('.autochemy_ready_Windows', '.autochemy_ready')) {
        $cf = Join-Path $UserData $cfg
        if (Test-Path -LiteralPath $cf -PathType Leaf) {
            Add-Cand (Get-Content -LiteralPath $cf -TotalCount 1 -ErrorAction SilentlyContinue)
        }
    }
    Add-Cand (Join-Path $Root '.venv\Scripts\python.exe')

    # Conda environments.txt
    $envTxt = Join-Path $env:UserProfile '.conda\environments.txt'
    if (Test-Path -LiteralPath $envTxt -PathType Leaf) {
        foreach ($line in (Get-Content -LiteralPath $envTxt -ErrorAction SilentlyContinue)) {
            $t = $line.Trim()
            if ($t) { Add-Cand (Join-Path $t 'python.exe') }
        }
    }

    # Conda / Miniforge / Anaconda / Mamba / Micromamba roots & envs
    $bases = @($env:UserProfile, $env:LocalAppData, $env:ProgramData, 'C:\', 'D:\') | Where-Object { $_ }
    $cNames = @('miniforge3', 'Miniforge3', 'mambaforge', 'Mambaforge', 'miniconda3', 'Miniconda3', 'anaconda3', 'Anaconda3', 'micromamba', 'Continuum\anaconda3', '.conda')
    foreach ($b in $bases) {
        foreach ($cn in $cNames) {
            $cr = Join-Path $b $cn
            $envsDir = Join-Path $cr 'envs'
            if (Test-Path -LiteralPath $envsDir -PathType Container) {
                Get-ChildItem -LiteralPath $envsDir -Directory -ErrorAction SilentlyContinue | ForEach-Object {
                    Add-Cand (Join-Path $_.FullName 'python.exe')
                }
            }
            Add-Cand (Join-Path $cr 'python.exe')
        }
    }

    # JupyterLab Desktop & Spyder
    if ($env:AppData) { Add-Cand (Join-Path $env:AppData 'jupyterlab-desktop\jlab_server\python.exe') }
    if ($env:LocalAppData) {
        Add-Cand (Join-Path $env:LocalAppData 'Programs\JupyterLab\resources\jlab_server\python.exe')
        Add-Cand (Join-Path $env:LocalAppData 'Programs\Spyder\Python\python.exe')
    }

    # Windows Registry (PythonCore & ContinuumAnalytics)
    foreach ($regRoot in @(
        'HKCU:\SOFTWARE\Python\PythonCore',
        'HKLM:\SOFTWARE\Python\PythonCore',
        'HKLM:\SOFTWARE\Wow6432Node\Python\PythonCore',
        'HKCU:\SOFTWARE\Python\ContinuumAnalytics',
        'HKLM:\SOFTWARE\Python\ContinuumAnalytics'
    )) {
        if (Test-Path $regRoot -ErrorAction SilentlyContinue) {
            Get-ChildItem -Path $regRoot -ErrorAction SilentlyContinue | ForEach-Object {
                $ip = Join-Path $_.PSPath 'InstallPath'
                if (Test-Path $ip -ErrorAction SilentlyContinue) {
                    $props = Get-ItemProperty -Path $ip -ErrorAction SilentlyContinue
                    if ($props -and $props.ExecutablePath) { Add-Cand $props.ExecutablePath }
                    if ($props -and $props.'(default)') { Add-Cand (Join-Path $props.'(default)' 'python.exe') }
                }
            }
        }
    }

    # py -0p
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $pyOut = & py -0p 2>$null
        foreach ($ln in $pyOut) {
            if ($ln -match '([A-Za-z]:\\[^\r\n]+?python[^\r\n]*\.exe)') {
                Add-Cand $matches[1]
            }
        }
    }

    # Python Install Manager, python.org, uv, pyenv-win, scoop, C:\Python*
    $globList = @('C:\Python*\python.exe')
    if ($env:LocalAppData) {
        $globList += @(
            (Join-Path $env:LocalAppData 'Python\pythoncore-*\python.exe'),
            (Join-Path $env:LocalAppData 'Programs\Python\Python*\python.exe'),
            (Join-Path $env:LocalAppData 'uv\python\*\python.exe')
        )
    }
    if ($env:AppData) { $globList += (Join-Path $env:AppData 'uv\python\*\python.exe') }
    if ($env:ProgramFiles) { $globList += (Join-Path $env:ProgramFiles 'Python*\python.exe') }
    if (${env:ProgramFiles(x86)}) { $globList += (Join-Path ${env:ProgramFiles(x86)} 'Python*\python.exe') }
    $globList += @(
        (Join-Path $env:UserProfile '.pyenv\pyenv-win\versions\*\python.exe'),
        (Join-Path $env:UserProfile 'scoop\apps\python*\current\python.exe')
    )
    foreach ($gp in $globList) {
        Get-Item -Path $gp -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object {
            Add-Cand $_.FullName
        }
    }

    # PATH entries
    foreach ($pd in ($env:PATH -split ';')) {
        $pd = $pd.Trim().Trim('"')
        if ($pd) {
            Add-Cand (Join-Path $pd 'python.exe')
            Add-Cand (Join-Path $pd 'python3.exe')
        }
    }

    Write-Log ("Discovered " + $cands.Count + " candidate Python paths.")
    foreach ($c in $cands) {
        if (Test-PythonExe $c) {
            Write-Log ("Selected working bootstrap Python: " + $c)
            return $c
        }
    }
    Write-Log "No working Python 3.6+ found during PowerShell deep scan."
    return $null
}

function Run-Unified([string]$PyExe) {
    if (-not (Test-Path -LiteralPath $LaunchPy -PathType Leaf)) {
        Write-Log ("ERROR: launch_autochemy.py not found at: " + $LaunchPy)
        Write-Host ("ERROR: launch_autochemy.py not found at: " + $LaunchPy)
        exit 1
    }
    Clear-ConflictingPythonVars
    Add-CondaDllPath $PyExe
    $runArgs = @()
    if ($ForceSetup) { $runArgs += '--recheck' }
    if ($ForwardArgs) { $runArgs += $ForwardArgs }
    Write-Log ("Launching: " + $PyExe + " " + $LaunchPy + " " + ($runArgs -join ' '))
    $global:LASTEXITCODE = 1
    & $PyExe $LaunchPy @runArgs
    $rc = $LASTEXITCODE
    if ($null -eq $rc) { $rc = 1 }
    Write-Log ("launch_autochemy.py exited with code: " + $rc)
    exit $rc
}

try {
    Set-Content -LiteralPath $PsLog -Value ("=== AutoChemy PowerShell Launcher ===`r`nTimestamp: " + (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + "`r`nRoot: " + $Root + "`r`nPSScriptRoot: " + $PSScriptRoot) -Encoding UTF8 -ErrorAction SilentlyContinue

    if (-not (Test-Path -LiteralPath $LaunchPy -PathType Leaf)) {
        Write-Log ("ERROR: Missing launch_autochemy.py at: " + $LaunchPy)
        Write-Host ("ERROR: Missing launch_autochemy.py at: " + $LaunchPy)
        Write-Host "If downloaded as a ZIP, right-click the ZIP and choose 'Extract All...' first."
        exit 1
    }

    if (-not $ForceSetup) {
        $Found = Find-AnyPython
        if ($Found) { Run-Unified $Found }
    }

    if ($ForwardArgs -contains '--no-gui' -or $ForwardArgs -contains '--dry-run') {
        Write-Host 'No compatible Python 3.10+ (with tkinter) was found on this Windows machine.'
        exit 2
    }

    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'AutoChemy - Environment Setup'
    $form.Size = New-Object System.Drawing.Size(590, 325)
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true

    $introText = if ($Reason) { $Reason } else { "No Python installation (3.6+) was detected on this PC." }
    $lbl = New-Object System.Windows.Forms.Label
    $lbl.Text = $introText + [Environment]::NewLine + [Environment]::NewLine + "Choose how AutoChemy should set up Python and required scientific libraries:"
    $lbl.Location = New-Object System.Drawing.Point(20, 16)
    $lbl.Size = New-Object System.Drawing.Size(540, 62)
    $lbl.Font = New-Object System.Drawing.Font('Segoe UI', 10)
    $form.Controls.Add($lbl)

    $script:choice = 0
    $b1 = New-Object System.Windows.Forms.Button
    $b1.Text = 'Route 1 (No Admin, Recommended): Install Miniforge + Conda autochemy Env (One-Click)'
    $b1.Location = New-Object System.Drawing.Point(20, 86)
    $b1.Size = New-Object System.Drawing.Size(525, 40)
    $b1.Add_Click({ $script:choice = 1; $form.Close() })
    $form.Controls.Add($b1)

    $b2 = New-Object System.Windows.Forms.Button
    $b2.Text = 'Route 2 (Standard / Admin): One-Click Install Official Python 3.12 + All Libraries'
    $b2.Location = New-Object System.Drawing.Point(20, 134)
    $b2.Size = New-Object System.Drawing.Size(525, 40)
    $b2.Add_Click({ $script:choice = 2; $form.Close() })
    $form.Controls.Add($b2)

    $b3 = New-Object System.Windows.Forms.Button
    $b3.Text = 'Open python.org Download Page (Install Manually, then Continue)'
    $b3.Location = New-Object System.Drawing.Point(20, 182)
    $b3.Size = New-Object System.Drawing.Size(395, 36)
    $b3.Add_Click({ $script:choice = 3; $form.Close() })
    $form.Controls.Add($b3)

    $b4 = New-Object System.Windows.Forms.Button
    $b4.Text = 'Cancel'
    $b4.Location = New-Object System.Drawing.Point(425, 182)
    $b4.Size = New-Object System.Drawing.Size(120, 36)
    $b4.Add_Click({ $script:choice = 0; $form.Close() })
    $form.Controls.Add($b4)

    [void]$form.ShowDialog()

    if ($script:choice -eq 0) {
        Write-Log "User cancelled setup wizard."
        exit 130
    }

    if ($script:choice -eq 1) {
        $ErrorActionPreference = 'Stop'
        Enable-Tls12
        Write-Host 'Setting up Miniforge + conda autochemy environment (this takes 1-3 minutes)...'
        Write-Log "User selected Route 1 (Miniforge + Conda autochemy env)."
        $conda = $null
        $cmdConda = Get-Command conda -ErrorAction SilentlyContinue
        if ($cmdConda) { $conda = $cmdConda.Source }
        if (-not $conda) {
            foreach ($r in @(
                (Join-Path $env:UserProfile 'miniforge3'),
                (Join-Path $env:UserProfile 'mambaforge'),
                (Join-Path $env:UserProfile 'miniconda3'),
                (Join-Path $env:UserProfile 'anaconda3'),
                (Join-Path $env:LocalAppData 'miniforge3'),
                (Join-Path $env:LocalAppData 'miniconda3'),
                (Join-Path $env:ProgramData 'miniforge3'),
                (Join-Path $env:ProgramData 'miniconda3')
            )) {
                $c = Join-Path $r 'Scripts\conda.exe'
                if (Test-Path -LiteralPath $c -PathType Leaf) { $conda = $c; break }
            }
        }
        if (-not $conda) {
            $url = 'https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe'
            $exe = Join-Path $env:TEMP 'Miniforge3-Windows-x86_64.exe'
            Write-Host ("Downloading " + $url + "...")
            Write-Log ("Downloading Miniforge from " + $url)
            Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing
            $dest = Join-Path $env:UserProfile 'miniforge3'
            Write-Host ("Installing Miniforge into " + $dest + "...")
            Write-Log ("Installing Miniforge into " + $dest)
            Start-Process -FilePath $exe -ArgumentList ('/InstallationType=JustMe', '/RegisterPython=0', '/S', ('/D=' + $dest)) -Wait -NoNewWindow
            Remove-Item -LiteralPath $exe -Force -ErrorAction SilentlyContinue
            $conda = Join-Path $dest 'Scripts\conda.exe'
        }
        if (-not (Test-Path -LiteralPath $conda -PathType Leaf)) {
            Write-Log ("ERROR: conda.exe not found after Miniforge installation: " + $conda)
            [System.Windows.Forms.MessageBox]::Show('conda.exe was not found after Miniforge installation.', 'AutoChemy Setup', 'OK', 'Error') | Out-Null
            exit 1
        }
        $croot = Split-Path (Split-Path $conda -Parent) -Parent
        $envPy = Join-Path $croot 'envs\autochemy\python.exe'
        if (Test-Path -LiteralPath $envPy -PathType Leaf) {
            & $conda install -n autochemy python=3.12 tk pandas numpy matplotlib pillow ase paramiko -c conda-forge -y
        } else {
            & $conda create -n autochemy python=3.12 tk pandas numpy matplotlib pillow ase paramiko -c conda-forge -y
        }
        if (-not (Test-PythonExe $envPy)) {
            Write-Log ("ERROR: Failed to verify conda autochemy python: " + $envPy)
            [System.Windows.Forms.MessageBox]::Show('Failed to create conda autochemy environment.', 'AutoChemy Setup', 'OK', 'Error') | Out-Null
            exit 1
        }
        Run-Unified $envPy
    }

    if ($script:choice -eq 2) {
        Enable-Tls12
        Write-Host 'Installing official Python 3.12...'
        Write-Log "User selected Route 2 (Official Python 3.12)."
        $installed = $false
        if (Get-Command winget -ErrorAction SilentlyContinue) {
            & winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
            if ($LASTEXITCODE -eq 0) { $installed = $true }
        }
        if (-not $installed) {
            try {
                $exe = Join-Path $env:TEMP 'python-3.12-installer.exe'
                Write-Host 'Downloading Python 3.12.8 installer from python.org...'
                Write-Log "Downloading Python 3.12.8 from python.org"
                Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $exe -UseBasicParsing
                Start-Process -FilePath $exe -ArgumentList '/passive', 'PrependPath=1', 'Include_test=0' -Wait
                Remove-Item -LiteralPath $exe -Force -ErrorAction SilentlyContinue
            } catch {
                Write-Log ("ERROR: Python 3.12 installer failed: " + $_)
                [System.Windows.Forms.MessageBox]::Show(("Failed to download/run Python 3.12 installer:`n" + $_), 'AutoChemy Setup', 'OK', 'Error') | Out-Null
                exit 1
            }
        }
        Update-SessionPathFromRegistry
        $Found = Find-AnyPython
        if ($Found) { Run-Unified $Found }
        Write-Log "WARNING: Python installation finished, but python.exe could not be located."
        [System.Windows.Forms.MessageBox]::Show('Python installation finished, but python.exe could not be located automatically. Please reopen Start AutoChemy.bat.', 'AutoChemy Setup', 'OK', 'Warning') | Out-Null
        exit 1
    }

    if ($script:choice -eq 3) {
        Write-Log "User selected Route 3 (Open python.org download page)."
        Start-Process 'https://www.python.org/downloads/'
        $res = [System.Windows.Forms.MessageBox]::Show(
            "Opened https://www.python.org/downloads/ in your browser.`n`nRemember to check 'Add python.exe to PATH' during installation.`n`nClick OK once Python installation finishes to install libraries and open AutoChemy.",
            'AutoChemy - Waiting for Python Install',
            'OKCancel',
            'Information'
        )
        if ($res -ne 'OK') {
            Write-Log "User cancelled waiting for manual Python install."
            exit 130
        }
        Update-SessionPathFromRegistry
        $Found = Find-AnyPython
        if ($Found) { Run-Unified $Found }
        Write-Log "WARNING: Python was still not detected after manual install prompt."
        [System.Windows.Forms.MessageBox]::Show('Python was still not detected. Ensure you checked "Add python.exe to PATH" and run Start AutoChemy.bat again.', 'AutoChemy Setup', 'OK', 'Warning') | Out-Null
        exit 1
    }
} catch {
    Write-Log ("UNHANDLED EXCEPTION: " + $_.Exception.Message + "`r`n" + $_.ScriptStackTrace)
    Write-Host ("AutoChemy PowerShell launcher error: " + $_.Exception.Message)
    exit 1
}
