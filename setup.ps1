# setup.ps1 - 1-Click Installer for Maze Battle
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Host.UI.RawUI.WindowTitle = "Maze Battle - 1-Click Setup"

$rootDir = $PSScriptRoot
Set-Location -LiteralPath $rootDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "           [ MAZE BATTLE - 1-CLICK INSTALLER ]" -ForegroundColor Yellow
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Checking device requirements..." -ForegroundColor Gray
Write-Host ""

# ============================================================
# 0. Validate System Requirements (Windows 10 22H2+ / 11, 64-Bit)
# ============================================================
$os = Get-CimInstance Win32_OperatingSystem
$osCaption = $os.Caption
$buildNumber = [int]$os.BuildNumber
$is64Bit = [Environment]::Is64BitOperatingSystem

Write-Host "  * Detected OS    : $osCaption" -ForegroundColor Gray
Write-Host "  * Windows Build  : $buildNumber" -ForegroundColor Gray
Write-Host "  * Architecture   : $(if ($is64Bit) {'64-bit'} else {'32-bit'})" -ForegroundColor Gray

$minBuild = 19045 # Windows 10 Version 22H2 minimum

if (-not $is64Bit) {
    Write-Host "`n[ERROR] Unsupported Architecture!" -ForegroundColor Red
    Write-Host "Maze Battle requires a 64-bit (x64) Windows operating system." -ForegroundColor Yellow
    Write-Host "`nPress any key to exit..."
    $null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
    exit 1
}

if ($buildNumber -lt $minBuild) {
    Write-Host "`n[ERROR] Incompatible Windows Version!" -ForegroundColor Red
    Write-Host "Maze Battle requires an up-to-date Windows 10 (Build 19045 / 22H2+) or Windows 11." -ForegroundColor Yellow
    Write-Host "Your device build ($buildNumber) is out of date. Please run Windows Update first." -ForegroundColor Yellow
    Write-Host "`nPress any key to exit..."
    $null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
    exit 1
}

Write-Host "[OK] Device meets system requirements (Up-to-date 64-bit Windows 10+)." -ForegroundColor Green
Write-Host ""

function Refresh-SessionPath {
    $machinePath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $localTools = Join-Path $rootDir "tools"
    $sharedCf = Join-Path (Split-Path $rootDir -Parent) "tools\cloudflared"
    $env:Path = "$localTools;$sharedCf;$machinePath;$userPath"
}

Refresh-SessionPath

# ============================================================
# 1. Locate or Auto-Install 64-bit Python 3.10 - 3.14 (Wheel-Supported)
# ============================================================
function Test-CompatiblePython {
    param([string]$Exe, [string[]]$PrefixArgs = @())
    try {
        $probe = & $Exe @PrefixArgs -c "import struct, sys; v = sys.version_info; print('OK' if (struct.calcsize('P') == 8 and v.major == 3 and 10 <= v.minor <= 14) else 'NO')" 2>$null
        return ($probe -eq "OK")
    } catch {
        return $false
    }
}

function Find-Python {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($tag in @("-3.12-64", "-3.13-64", "-3.14-64", "-3.11-64", "-3.10-64", "-3")) {
            if (Test-CompatiblePython -Exe "py" -PrefixArgs @($tag)) {
                return "py $tag"
            }
        }
    }

    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py -and (Test-CompatiblePython -Exe $py.Source)) {
        return $py.Source
    }

    $localCandidates = @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe",
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python313\python.exe",
        "C:\Program Files\Python314\python.exe",
        "C:\Program Files\Python311\python.exe",
        "C:\Program Files\Python310\python.exe"
    )
    foreach ($cand in $localCandidates) {
        if ((Test-Path $cand) -and (Test-CompatiblePython -Exe $cand)) {
            return $cand
        }
    }
    return $null
}

$pythonExe = Find-Python

if (-not $pythonExe) {
    Write-Host "[!] Python 3.10+ was not found on this computer." -ForegroundColor Yellow
    Write-Host "[*] Automatically downloading and installing Python 3.12..." -ForegroundColor Cyan

    $installed = $false
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "  -> Installing Python via Windows Package Manager (winget)..." -ForegroundColor Gray
        Start-Process "winget" -ArgumentList "install --exact --id Python.Python.3.12 --silent --accept-source-agreements --accept-package-agreements" -Wait
        Refresh-SessionPath
        $pythonExe = Find-Python
        if ($pythonExe) { $installed = $true }
    }

    if (-not $installed) {
        Write-Host "  -> Downloading official Python 3.12 installer from python.org..." -ForegroundColor Gray
        $installerUrl = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
        $tmpSubDir = Join-Path $env:TEMP ("mb_setup_" + [System.IO.Path]::GetRandomFileName())
        New-Item -ItemType Directory -Path $tmpSubDir -Force | Out-Null
        $installerPath = Join-Path $tmpSubDir "python-3.12.8-amd64.exe"
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $installerUrl -OutFile $installerPath -UseBasicParsing
            $sig = Get-AuthenticodeSignature $installerPath
            if ($sig.Status -ne 'Valid') {
                throw "Downloaded Python installer failed Authenticode signature verification ($($sig.Status))."
            }
            Write-Host "  -> Installing Python silently (Authenticode verified, PATH enabled)..." -ForegroundColor Gray
            Start-Process $installerPath -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" -Wait
        } catch {
            Write-Host "[!] Automatic Python download failed: $_" -ForegroundColor Red
        } finally {
            Remove-Item $tmpSubDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        Refresh-SessionPath
        $pythonExe = Find-Python
    }
}

if (-not $pythonExe) {
    Write-Host "`n[ERROR] Python 3.10+ could not be installed automatically." -ForegroundColor Red
    Write-Host "Please install Python 3.12 from https://www.python.org/downloads/ (check 'Add Python to PATH') and run setup again." -ForegroundColor Yellow
    exit 1
}

Write-Host "[OK] Python is ready: $pythonExe" -ForegroundColor Green

# ============================================================
# 2. Locate or Auto-Install cloudflared (For Overseas Quick Tunnels)
# ============================================================
function Find-Cloudflared {
    $parentTools = Join-Path (Split-Path $rootDir -Parent) "tools\cloudflared\cloudflared.exe"
    $candidates = @(
        $parentTools,
        "D:\antigravity\tools\cloudflared\cloudflared.exe",
        (Join-Path $rootDir "tools\cloudflared.exe"),
        (Join-Path $rootDir "cloudflared.exe"),
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe",
        "$env:ProgramFiles\cloudflared\cloudflared.exe",
        "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe"
    )
    foreach ($cand in $candidates) {
        if ($cand -and (Test-Path $cand)) {
            return $cand
        }
    }
    $cfCmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cfCmd) {
        return $cfCmd.Source
    }
    return $null
}

$cfExe = Find-Cloudflared
if (-not $cfExe) {
    Write-Host "[!] cloudflared was not found (required for hosting overseas Quick Tunnel rooms)." -ForegroundColor Yellow
    Write-Host "[*] Automatically installing Cloudflare Tunnel client (cloudflared)..." -ForegroundColor Cyan

    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "  -> Installing Cloudflare.cloudflared via winget..." -ForegroundColor Gray
        Start-Process "winget" -ArgumentList "install --exact --id Cloudflare.cloudflared --silent --accept-source-agreements --accept-package-agreements" -Wait
        Refresh-SessionPath
        $cfExe = Find-Cloudflared
    }

    if (-not $cfExe) {
        Write-Host "  -> Fallback: downloading pinned signed cloudflared 2026.12.2 from GitHub..." -ForegroundColor Gray
        $toolsDir = Join-Path $rootDir "tools"
        $targetCf = Join-Path $toolsDir "cloudflared.exe"
        $cfUrl = "https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/cloudflared-windows-amd64.exe"
        try {
            New-Item -ItemType Directory -Path $toolsDir -Force | Out-Null
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $cfUrl -OutFile $targetCf -UseBasicParsing
            if (Test-Path $targetCf) {
                $cfSig = Get-AuthenticodeSignature $targetCf
                if ($cfSig.Status -ne 'Valid') {
                    Remove-Item $targetCf -Force -ErrorAction SilentlyContinue
                    throw "Downloaded cloudflared.exe failed Authenticode signature verification ($($cfSig.Status))."
                }
                $cfExe = Find-Cloudflared
            }
        } catch {
            Write-Host "[!] Could not download cloudflared fallback: $_" -ForegroundColor Yellow
        }
    }

    if (-not $cfExe) {
        Write-Host "[!] Warning: cloudflared is not installed. Joining rooms and Local/LAN hosting still work." -ForegroundColor Yellow
    }
}

if ($cfExe) {
    Write-Host "[OK] Cloudflare Quick Tunnel client is ready: $cfExe" -ForegroundColor Green
}

# ============================================================
# 3. Reuse Shared Env (if present) or Build Local .venv
# ============================================================
$sharedPython = Join-Path (Split-Path $rootDir -Parent) "shared_env\Scripts\python.exe"
$venvDir = Join-Path $rootDir ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$targetPython = $null

if (Test-Path $sharedPython) {
    $testShared = & $sharedPython -c "import sys; print('ok')" 2>$null
    if ($testShared -eq "ok") {
        $targetPython = $sharedPython
        Write-Host "[OK] Reusing shared workspace environment: $sharedPython" -ForegroundColor Green
    }
}

if (-not $targetPython) {
    $needVenv = $false
    if (-not (Test-Path $venvPython)) {
        $needVenv = $true
    } else {
        $testVenv = & $venvPython -c "import sys; print('ok')" 2>$null
        if ($testVenv -ne "ok") {
            Write-Host "[*] Existing .venv has broken paths (likely copied from another PC). Rebuilding..." -ForegroundColor Yellow
            $needVenv = $true
        }
    }

    if ($needVenv) {
        if (Test-Path $venvDir) {
            $item = Get-Item $venvDir -Force
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                cmd /c rmdir "$venvDir" | Out-Null
            } else {
                Remove-Item $venvDir -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        Write-Host "[*] Creating fresh isolated virtual environment (.venv)..." -ForegroundColor Cyan
        if ($pythonExe -like "py *") {
            $pyTag = $pythonExe.Substring(3).Trim()
            & py $pyTag -m venv $venvDir
        } else {
            & $pythonExe -m venv $venvDir
        }
    }

    if (-not (Test-Path $venvPython)) {
        Write-Host "[ERROR] Could not create virtual environment in .venv." -ForegroundColor Red
        exit 1
    }
    $targetPython = $venvPython
}

# ============================================================
# 4. Install Python Dependencies (Prebuilt Binary Wheels Only)
# ============================================================
& $targetPython -c "import pygame, websockets" 2>$null
if ($LASTEXITCODE -eq 0 -and $targetPython -eq $sharedPython) {
    Write-Host "[OK] Shared dependencies (pygame, websockets) are already installed!" -ForegroundColor Green
} else {
    Write-Host "[*] Installing dependencies (pygame-ce, websockets)..." -ForegroundColor Cyan
    $reqFile = Join-Path $rootDir "requirements.txt"
    & $targetPython -m pip install -r $reqFile --prefer-binary --only-binary=pygame-ce --quiet --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Failed to install Python dependencies from requirements.txt." -ForegroundColor Red
        exit 1
    }
}

& $targetPython -c "import pygame, websockets" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Dependency verification failed after install." -ForegroundColor Red
    exit 1
}
Write-Host "[OK] Dependencies installed and verified!" -ForegroundColor Green

# ============================================================
# 5. Register Windows Start Menu & Taskbar Search Shortcut
# ============================================================
Write-Host "[*] Registering shortcut in Windows Start Menu & Taskbar Search..." -ForegroundColor Cyan
$installShortcutScript = Join-Path $rootDir "install_shortcut.ps1"
if (Test-Path $installShortcutScript) {
    & powershell -ExecutionPolicy Bypass -File $installShortcutScript
}

Write-Host "`n[OK] Setup complete! Launching Maze Battle...`n" -ForegroundColor Green
Start-Sleep -Seconds 1
& $targetPython (Join-Path $rootDir "main.py")
