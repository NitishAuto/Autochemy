param(
    [string]$Root = $PSScriptRoot,
    [switch]$ForceSetup,
    [string]$Reason = "",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = 'SilentlyContinue'
$Root = $Root.TrimEnd('\', '/')
$LaunchPy = Join-Path $Root 'launch_autochemy.py'
$UserData = Join-Path $Root 'AutoChemy_User_Data'
if (-not (Test-Path $UserData)) { New-Item -ItemType Directory -Path $UserData -Force | Out-Null }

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

function Add-CondaDllPath([string]$PyExe) {
    $prefix = Split-Path -Parent $PyExe
    if ((Split-Path -Leaf $prefix) -match '^(?i)(Scripts|bin)$') {
        $prefix = Split-Path -Parent $prefix
    }
    $isConda = (Test-Path (Join-Path $prefix 'conda-meta')) -or (Test-Path (Join-Path $prefix 'Library\bin'))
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
        if ($d -and (Test-Path $d)) { $addList += $d }
    }
    if ($addList.Count -gt 0) {
        $env:PATH = (($addList -join ';') + ';' + $env:PATH)
    }
}

function Test-PythonExe([string]$PyExe) {
    if (-not $PyExe) { return $false }
    $clean = $PyExe.Trim().Trim('"')
    if (-not (Test-Path $clean -PathType Leaf)) { return $false }
    if (Test-IsStoreStub $clean) { return $false }
    $oldPath = $env:PATH
    $oldHome = $env:PYTHONHOME
    try {
        Remove-Item Env:\PYTHONHOME -ErrorAction SilentlyContinue
        Add-CondaDllPath $clean
        & $clean -c "import sys; raise SystemExit(0 if sys.version_info >= (3,6) else 1)" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $env:PATH = $oldPath
        if ($null -ne $oldHome) { $env:PYTHONHOME = $oldHome }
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
        if (Test-Path $cf) {
            Add-Cand (Get-Content -Path $cf -TotalCount 1)
        }
    }
    Add-Cand (Join-Path $Root '.venv\Scripts\python.exe')

    # Conda environments.txt
    $envTxt = Join-Path $env:UserProfile '.conda\environments.txt'
    if (Test-Path $envTxt) {
        foreach ($line in (Get-Content -Path $envTxt)) {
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
            if (Test-Path $envsDir -PathType Container) {
                Get-ChildItem -Path $envsDir -Directory | ForEach-Object {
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
        if (Test-Path $regRoot) {
            Get-ChildItem -Path $regRoot | ForEach-Object {
                $ip = Join-Path $_.PSPath 'InstallPath'
                if (Test-Path $ip) {
                    $props = Get-ItemProperty -Path $ip
                    if ($props.ExecutablePath) { Add-Cand $props.ExecutablePath }
                    if ($props.'(default)') { Add-Cand (Join-Path $props.'(default)' 'python.exe') }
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

    foreach ($c in $cands) {
        if (Test-PythonExe $c) { return $c }
    }
    return $null
}

function Run-Unified([string]$PyExe) {
    Remove-Item Env:\PYTHONHOME -ErrorAction SilentlyContinue
    Add-CondaDllPath $PyExe
    $runArgs = @()
    if ($ForceSetup) { $runArgs += '--recheck' }
    if ($ForwardArgs) { $runArgs += $ForwardArgs }
    & $PyExe $LaunchPy @runArgs
    exit $LASTEXITCODE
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

if ($script:choice -eq 0) { exit 2 }

if ($script:choice -eq 1) {
    $ErrorActionPreference = 'Stop'
    Write-Host 'Setting up Miniforge + conda autochemy environment (this takes 1-3 minutes)...'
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
            if (Test-Path $c) { $conda = $c; break }
        }
    }
    if (-not $conda) {
        $url = 'https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe'
        $exe = Join-Path $env:TEMP 'Miniforge3-Windows-x86_64.exe'
        Write-Host ("Downloading " + $url + "...")
        Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing
        $dest = Join-Path $env:UserProfile 'miniforge3'
        Write-Host ("Installing Miniforge into " + $dest + "...")
        Start-Process -FilePath $exe -ArgumentList ('/InstallationType=JustMe', '/RegisterPython=0', '/S', ('/D=' + $dest)) -Wait -NoNewWindow
        Remove-Item $exe -Force -ErrorAction SilentlyContinue
        $conda = Join-Path $dest 'Scripts\conda.exe'
    }
    if (-not (Test-Path $conda)) {
        [System.Windows.Forms.MessageBox]::Show('conda.exe was not found after Miniforge installation.', 'AutoChemy Setup', 'OK', 'Error') | Out-Null
        exit 1
    }
    $croot = Split-Path (Split-Path $conda -Parent) -Parent
    $envPy = Join-Path $croot 'envs\autochemy\python.exe'
    if (Test-Path $envPy) {
        & $conda install -n autochemy python=3.12 tk pandas numpy matplotlib pillow ase paramiko -c conda-forge -y
    } else {
        & $conda create -n autochemy python=3.12 tk pandas numpy matplotlib pillow ase paramiko -c conda-forge -y
    }
    if (-not (Test-PythonExe $envPy)) {
        [System.Windows.Forms.MessageBox]::Show('Failed to create conda autochemy environment.', 'AutoChemy Setup', 'OK', 'Error') | Out-Null
        exit 1
    }
    Run-Unified $envPy
}

if ($script:choice -eq 2) {
    Write-Host 'Installing official Python 3.12...'
    $installed = $false
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        & winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -eq 0) { $installed = $true }
    }
    if (-not $installed) {
        try {
            $exe = Join-Path $env:TEMP 'python-3.12-installer.exe'
            Write-Host 'Downloading Python 3.12.8 installer from python.org...'
            Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $exe -UseBasicParsing
            Start-Process -FilePath $exe -ArgumentList '/passive', 'PrependPath=1', 'Include_test=0' -Wait
            Remove-Item $exe -Force -ErrorAction SilentlyContinue
        } catch {
            [System.Windows.Forms.MessageBox]::Show(("Failed to download/run Python 3.12 installer:`n" + $_), 'AutoChemy Setup', 'OK', 'Error') | Out-Null
            exit 1
        }
    }
    Update-SessionPathFromRegistry
    $Found = Find-AnyPython
    if ($Found) { Run-Unified $Found }
    [System.Windows.Forms.MessageBox]::Show('Python installation finished, but python.exe could not be located automatically. Please reopen Start AutoChemy.bat.', 'AutoChemy Setup', 'OK', 'Warning') | Out-Null
    exit 1
}

if ($script:choice -eq 3) {
    Start-Process 'https://www.python.org/downloads/'
    $res = [System.Windows.Forms.MessageBox]::Show(
        "Opened https://www.python.org/downloads/ in your browser.`n`nRemember to check 'Add python.exe to PATH' during installation.`n`nClick OK once Python installation finishes to install libraries and open AutoChemy.",
        'AutoChemy - Waiting for Python Install',
        'OKCancel',
        'Information'
    )
    if ($res -ne 'OK') { exit 2 }
    Update-SessionPathFromRegistry
    $Found = Find-AnyPython
    if ($Found) { Run-Unified $Found }
    [System.Windows.Forms.MessageBox]::Show('Python was still not detected. Ensure you checked "Add python.exe to PATH" and run Start AutoChemy.bat again.', 'AutoChemy Setup', 'OK', 'Warning') | Out-Null
    exit 1
}
