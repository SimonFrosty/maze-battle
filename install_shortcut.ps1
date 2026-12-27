# Script to register Maze Battle in Windows Start Menu & Taskbar Search
$scriptDir = $PSScriptRoot
$WshShell = New-Object -ComObject WScript.Shell
$programsFolder = [System.Environment]::GetFolderPath('Programs')
if (-not $programsFolder -and $env:APPDATA) {
    $programsFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
}
if (-not $programsFolder -or -not (Test-Path $programsFolder)) {
    Write-Host "[!] Could not locate Start Menu Programs directory." -ForegroundColor Yellow
    exit 1
}

$pywExe = Join-Path $scriptDir ".venv\Scripts\pythonw.exe"
$sharedPyw = Join-Path (Split-Path $scriptDir -Parent) "shared_env\Scripts\pythonw.exe"
$pyExe = Join-Path $scriptDir ".venv\Scripts\python.exe"
$sharedPy = Join-Path (Split-Path $scriptDir -Parent) "shared_env\Scripts\python.exe"

$targetPy = $null
foreach ($cand in @($pywExe, $sharedPyw, $pyExe, $sharedPy)) {
    if ($cand -and (Test-Path $cand)) {
        $targetPy = $cand
        break
    }
}

$lnkPath = Join-Path $programsFolder "Maze Battle.lnk"
$shortcut = $WshShell.CreateShortcut($lnkPath)
if ($targetPy) {
    $shortcut.TargetPath = $targetPy
    $shortcut.Arguments = "main.py"
} else {
    $shortcut.TargetPath = Join-Path $scriptDir "run.bat"
}
$shortcut.WorkingDirectory = $scriptDir
$iconPath = Join-Path $scriptDir "app.ico"
if (Test-Path $iconPath) {
    $shortcut.IconLocation = "$iconPath,0"
}
$shortcut.Description = "Maze Battle - 2-9 Player Multiplayer Retro Maze Arena"
$shortcut.Save()

# Stamp explicit AppUserModelID onto Maze Battle.lnk so Windows Taskbar never groups it with other shared_env pythonw apps
try {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class ShortcutAppId {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    private class CShellLink {}

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    private interface IPropertyStore {
        int GetCount(out uint cProps);
        int GetAt(uint iProp, out PROPERTYKEY pkey);
        int GetValue(ref PROPERTYKEY key, [Out] PROPVARIANT pv);
        int SetValue(ref PROPERTYKEY key, [In] PROPVARIANT pv);
        int Commit();
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private struct PROPERTYKEY {
        public Guid fmtid;
        public uint pid;
    }

    [StructLayout(LayoutKind.Explicit)]
    private class PROPVARIANT : IDisposable {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr ptr;
        public PROPVARIANT(string val) {
            vt = 31; // VT_LPWSTR
            ptr = Marshal.StringToCoTaskMemUni(val);
        }
        public void Dispose() {
            if (ptr != IntPtr.Zero) { Marshal.FreeCoTaskMem(ptr); ptr = IntPtr.Zero; }
        }
    }

    public static void Stamp(string lnkPath, string appId) {
        object link = new CShellLink();
        ((IPersistFile)link).Load(lnkPath, 2);
        var store = (IPropertyStore)link;
        var key = new PROPERTYKEY { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
        using (var pv = new PROPVARIANT(appId)) {
            store.SetValue(ref key, pv);
            store.Commit();
        }
        ((IPersistFile)link).Save(lnkPath, true);
    }
}
"@ -ErrorAction Stop
    [ShortcutAppId]::Stamp($lnkPath, "Antigravity.MazeBattle.TerminalMultiplayer.1")
} catch {
    # Non-fatal fallback: SetCurrentProcessExplicitAppUserModelID + WM_SETICON still isolates the running window icon
}

Write-Host "[OK] Registered Maze Battle shortcut in Windows Start Menu!" -ForegroundColor Green
