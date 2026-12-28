# update.ps1 - Standalone GitHub Auto-Updater for Maze Battle (works with or without Python)
[CmdletBinding()]
param(
    [switch]$Silent
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$isSilent = $Silent.IsPresent -or ($args -contains "--silent")
$rootDir = $PSScriptRoot
$remoteVersionUrl = "https://raw.githubusercontent.com/SimonFrosty/maze-battle/main/VERSION"
$remoteZipUrl = "https://codeload.github.com/SimonFrosty/maze-battle/zip/refs/heads/main"
$maxZipBytes = 25MB
$skipDirs = @(".git", ".venv", "venv", "__pycache__", "docs", "tools", "tests", "tasks", ".pytest_cache")

function Write-UpdaterNote {
    param([string]$Message, [string]$Color = "Gray")
    if (-not $isSilent) {
        Write-Host $Message -ForegroundColor $Color
    }
}

# 1. Delegate to stdlib Python updater when Python + auto_updater.py are available
$updaterPy = Join-Path $rootDir "auto_updater.py"
if (Test-Path -LiteralPath $updaterPy) {
    $candidates = @(
        @{ Exe = (Join-Path (Split-Path $rootDir -Parent) "shared_env\Scripts\python.exe"); Args = @() },
        @{ Exe = (Join-Path $rootDir ".venv\Scripts\python.exe"); Args = @() }
    )
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) { $candidates += @{ Exe = $pyCmd.Source; Args = @() } }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) { $candidates += @{ Exe = $pyLauncher.Source; Args = @("-3") } }

    foreach ($cand in $candidates) {
        if ($cand.Exe -and (Test-Path -LiteralPath $cand.Exe)) {
            try {
                $ok = & $cand.Exe @($cand.Args) -c "import sys; print('ok' if sys.version_info >= (3, 10) else 'no')" 2>$null
                if ($ok -eq "ok") {
                    $pyArgs = @($cand.Args) + @($updaterPy)
                    if ($isSilent) { $pyArgs += "--silent" }
                    & $cand.Exe @pyArgs
                    exit 0
                }
            } catch {
            }
        }
    }
}

# 2. Pure PowerShell fallback (runs even before Python is installed on a fresh PC)
function Parse-SemVer {
    param([string]$Raw)
    if ($Raw -match '^\s*[vV]?(\d+)\.(\d+)\.(\d+)\s*$') {
        return [System.Version]::new([int]$Matches[1], [int]$Matches[2], [int]$Matches[3])
    }
    return $null
}

function Test-AllowedUrl {
    param([string]$Url)
    try {
        $uri = [System.Uri]$Url
        $hostOk = $uri.Host.ToLowerInvariant() -in @("raw.githubusercontent.com", "codeload.github.com", "github.com")
        $pathOk = $uri.AbsolutePath.ToLowerInvariant().StartsWith("/simonfrosty/maze-battle/")
        $authOk = [string]::IsNullOrEmpty($uri.UserInfo) -and $uri.IsDefaultPort
        return ($uri.Scheme -eq "https") -and $hostOk -and $pathOk -and $authOk
    } catch {
        return $false
    }
}

function Invoke-SafeDownload {
    param([string]$Url, [int]$TimeoutMs, [int]$MaxBytes, [string]$OutFile = "")
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $currentUrl = $Url
    $resp = $null

    for ($hop = 0; $hop -le 5; $hop++) {
        if (-not (Test-AllowedUrl $currentUrl)) {
            throw "Blocked untrusted URL: $currentUrl"
        }
        $req = [System.Net.HttpWebRequest]::Create($currentUrl)
        $req.Method = "GET"
        $req.Timeout = $TimeoutMs
        $req.ReadWriteTimeout = $TimeoutMs
        $req.UserAgent = "MazeBattle-Updater/1.1"
        $req.AllowAutoRedirect = $false

        try {
            $resp = [System.Net.HttpWebResponse]$req.GetResponse()
        } catch [System.Net.WebException] {
            if ($_.Exception.Response -is [System.Net.HttpWebResponse]) {
                $resp = [System.Net.HttpWebResponse]$_.Exception.Response
            } else {
                throw
            }
        }

        $code = [int]$resp.StatusCode
        if ($code -in @(301, 302, 303, 307, 308)) {
            $loc = $resp.Headers["Location"]
            $resp.Dispose()
            $resp = $null
            if (-not $loc) { throw "Redirect missing Location header." }
            $resolved = [System.Uri]::new([System.Uri]$currentUrl, $loc).AbsoluteUri
            if (-not (Test-AllowedUrl $resolved)) {
                throw "Blocked untrusted redirect: $resolved"
            }
            $currentUrl = $resolved
            continue
        }
        if ($code -lt 200 -or $code -ge 300) {
            $resp.Dispose()
            throw "HTTP error status: $code"
        }
        break
    }

    if (-not $resp) {
        throw "Too many HTTP redirects."
    }

    try {
        if (-not (Test-AllowedUrl $resp.ResponseUri.AbsoluteUri)) {
            throw "Blocked untrusted redirect: $($resp.ResponseUri.AbsoluteUri)"
        }
        if ($resp.ContentLength -gt $MaxBytes) {
            throw "Remote payload exceeds $MaxBytes byte limit."
        }
        $stream = $resp.GetResponseStream()
        $ms = if ($OutFile) { [System.IO.File]::Create($OutFile) } else { [System.IO.MemoryStream]::new() }
        try {
            $buf = New-Object byte[] 65536
            $total = 0
            while (($read = $stream.Read($buf, 0, $buf.Length)) -gt 0) {
                $total += $read
                if ($total -gt $MaxBytes) {
                    throw "Remote payload exceeded $MaxBytes byte limit."
                }
                $ms.Write($buf, 0, $read)
            }
            if (-not $OutFile) {
                return [System.Text.Encoding]::UTF8.GetString($ms.ToArray())
            }
        } finally {
            $ms.Dispose()
            $stream.Dispose()
        }
    } finally {
        $resp.Dispose()
    }
}

$versionFile = Join-Path $rootDir "VERSION"
$localVerStr = "v0.0.0"
$localVer = [System.Version]::new(0, 0, 0)
if (Test-Path -LiteralPath $versionFile) {
    $rawLocal = (Get-Content -LiteralPath $versionFile -Raw -ErrorAction SilentlyContinue)
    $parsedLocal = Parse-SemVer $rawLocal
    if ($parsedLocal) {
        $localVer = $parsedLocal
        $localVerStr = "v$($parsedLocal.Major).$($parsedLocal.Minor).$($parsedLocal.Build)"
    }
}

Write-UpdaterNote "Current version: $localVerStr" "Cyan"

# Dev-repo dirty guard (fail-closed so local edits are never overwritten if git is unavailable)
if (Test-Path -LiteralPath (Join-Path $rootDir ".git")) {
    $gitCmd = Get-Command git -ErrorAction SilentlyContinue
    $gitExe = if ($gitCmd) { $gitCmd.Source } elseif (Test-Path "D:\antigravity\tools\git\cmd\git.exe") { "D:\antigravity\tools\git\cmd\git.exe" } else { $null }
    if (-not $gitExe) {
        Write-UpdaterNote "[!] Local .git repository detected (git unavailable); skipping auto-update." "Yellow"
        exit 0
    }
    $dirtyOut = & $gitExe -C $rootDir status --porcelain 2>$null
    if ($LASTEXITCODE -ne 0 -or ($dirtyOut | Out-String).Trim()) {
        Write-UpdaterNote "[!] Local git repository has uncommitted changes; skipping auto-update." "Yellow"
        exit 0
    }
}

try {
    $remoteRaw = Invoke-SafeDownload -Url $remoteVersionUrl -TimeoutMs 2500 -MaxBytes 1024
    $remoteVer = Parse-SemVer $remoteRaw
    if (-not $remoteVer) {
        throw "Invalid remote VERSION format."
    }
    $remoteVerStr = "v$($remoteVer.Major).$($remoteVer.Minor).$($remoteVer.Build)"
} catch {
    Write-UpdaterNote "Latest GitHub version: unavailable (offline/timeout)" "Yellow"
    Write-UpdaterNote "Update check skipped cleanly." "Gray"
    exit 0
}

Write-UpdaterNote "Latest GitHub version: $remoteVerStr" "Cyan"

if ($remoteVer -le $localVer) {
    Write-UpdaterNote "Already up to date!" "Green"
    exit 0
}

$tmpRoot = Join-Path $env:TEMP ("mb_ps_update_" + [System.IO.Path]::GetRandomFileName())
$zipPath = Join-Path $tmpRoot "update.zip"
$stageDir = Join-Path $tmpRoot "stage"

try {
    New-Item -ItemType Directory -Path $stageDir -Force | Out-Null
    Invoke-SafeDownload -Url $remoteZipUrl -TimeoutMs 10000 -MaxBytes $maxZipBytes -OutFile $zipPath

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $maxUncompressedBytes = 50MB
    $totalUncompressed = 0L
    $archive = [System.IO.Compression.ZipFile]::OpenRead($zipPath)
    try {
        $validEntries = @()
        foreach ($entry in $archive.Entries) {
            $norm = $entry.FullName.Replace("\", "/")
            if ($norm.Contains([char]0) -or $norm.StartsWith("/") -or ($norm -match '^[A-Za-z]:')) {
                throw "Unsafe archive entry: $($entry.FullName)"
            }
            if ((($entry.ExternalAttributes -shr 16) -band 0xF000) -eq 0xA000) {
                throw "Symlink entries are disallowed: $($entry.FullName)"
            }
            $parts = @($norm.Split("/") | Where-Object { $_ -ne "" -and $_ -ne "." })
            if ($parts -contains ".." -or @($parts | Where-Object { $_ -match ':' }).Count -gt 0) {
                throw "ZipSlip traversal rejected: $($entry.FullName)"
            }
            if ($parts.Count -gt 0) {
                $validEntries += ,@($entry, $parts)
            }
        }

        if ($validEntries.Count -eq 0) {
            throw "Archive is empty."
        }

        $firstParts = @($validEntries | ForEach-Object { $_[1][0] } | Select-Object -Unique)
        $hasNested = @($validEntries | Where-Object { $_[1].Count -ge 2 }).Count -gt 0
        $stripPrefix = ($firstParts.Count -eq 1) -and $hasNested

        $stageFull = ([System.IO.Path]::GetFullPath($stageDir)).TrimEnd('\') + '\'
        $stagedFiles = @()

        foreach ($pair in $validEntries) {
            $entry = $pair[0]
            $parts = $pair[1]
            if ($entry.FullName.EndsWith("/") -or $entry.FullName.EndsWith("\")) { continue }
            $relParts = if ($stripPrefix) { if ($parts.Count -le 1) { @() } else { $parts[1..($parts.Count - 1)] } } else { $parts }
            if ($relParts.Count -eq 0) { continue }

            $shouldSkip = $false
            foreach ($seg in $relParts) {
                if ($skipDirs -contains $seg.ToLowerInvariant()) {
                    $shouldSkip = $true
                    break
                }
            }
            if ($shouldSkip) { continue }

            $relJoin = ($relParts -join '\')
            $targetPath = [System.IO.Path]::GetFullPath((Join-Path $stageDir $relJoin))
            if (-not $targetPath.StartsWith($stageFull, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Path escapes stage directory: $($entry.FullName)"
            }

            $parent = Split-Path $targetPath -Parent
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
            }
            $inStream = $entry.Open()
            $outStream = [System.IO.File]::Create($targetPath)
            try {
                $copyBuf = New-Object byte[] 65536
                while (($nRead = $inStream.Read($copyBuf, 0, $copyBuf.Length)) -gt 0) {
                    $totalUncompressed += $nRead
                    if ($totalUncompressed -gt $maxUncompressedBytes) {
                        throw "Uncompressed archive exceeds 50 MB safety cap."
                    }
                    $outStream.Write($copyBuf, 0, $nRead)
                }
            } finally {
                $outStream.Dispose()
                $inStream.Dispose()
            }
            $stagedFiles += $relJoin
        }

        if (-not (Test-Path -LiteralPath (Join-Path $stageDir "VERSION")) -or -not (Test-Path -LiteralPath (Join-Path $stageDir "main.py"))) {
            throw "Update archive missing required VERSION or main.py."
        }

        $backupDir = Join-Path $tmpRoot "backup"
        New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
        $backedUp = @()
        $createdNew = @()
        $rootFull = ([System.IO.Path]::GetFullPath($rootDir)).TrimEnd('\') + '\'
        $orderedFiles = @($stagedFiles | Where-Object { $_ -ne "VERSION" }) + @($stagedFiles | Where-Object { $_ -eq "VERSION" })
        try {
            foreach ($relJoin in $orderedFiles) {
                $src = Join-Path $stageDir $relJoin
                $dst = [System.IO.Path]::GetFullPath((Join-Path $rootDir $relJoin))
                if (-not $dst.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) {
                    throw "Destination path escapes app root: $relJoin"
                }
                if (Test-Path -LiteralPath $dst -PathType Leaf) {
                    $bak = Join-Path $backupDir $relJoin
                    $bakParent = Split-Path $bak -Parent
                    if (-not (Test-Path -LiteralPath $bakParent)) {
                        New-Item -ItemType Directory -Path $bakParent -Force | Out-Null
                    }
                    Copy-Item -LiteralPath $dst -Destination $bak -Force
                    $backedUp += ,@($bak, $dst)
                } else {
                    $createdNew += $dst
                }
                $dstParent = Split-Path $dst -Parent
                if (-not (Test-Path -LiteralPath $dstParent)) {
                    New-Item -ItemType Directory -Path $dstParent -Force | Out-Null
                }
                Copy-Item -LiteralPath $src -Destination $dst -Force
            }
        } catch {
            foreach ($newFile in $createdNew) {
                Remove-Item -LiteralPath $newFile -Force -ErrorAction SilentlyContinue
            }
            foreach ($pair in $backedUp) {
                Copy-Item -LiteralPath $pair[0] -Destination $pair[1] -Force -ErrorAction SilentlyContinue
            }
            throw
        }
    } finally {
        $archive.Dispose()
    }

    Write-UpdaterNote "Updated to $remoteVerStr!" "Green"
} catch {
    Write-UpdaterNote "[!] Update aborted safely: $_" "Red"
} finally {
    Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}

exit 0
