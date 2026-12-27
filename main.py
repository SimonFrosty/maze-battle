"""Maze Battle entrypoint — configures local tool PATH and runs clean lifecycle shutdown."""
from __future__ import annotations

import atexit
import ctypes
import os
import subprocess
import sys
from pathlib import Path

APP_USER_MODEL_ID = "Antigravity.MazeBattle.TerminalMultiplayer.1"


def _run_startup_update_check() -> bool:
    """Check GitHub for a newer release before loading UI; return True if updated and relaunched."""
    if os.environ.get("MAZE_BATTLE_SKIP_UPDATE") == "1":
        return False
    try:
        import auto_updater

        app_dir = Path(__file__).resolve().parent
        result = auto_updater.check_and_apply_update(app_dir, silent=True)
        if result.updated:
            env = os.environ.copy()
            env["MAZE_BATTLE_SKIP_UPDATE"] = "1"
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve())],
                cwd=str(app_dir),
                env=env,
            )
            return True
    except Exception:
        pass
    return False


def _set_windows_app_id() -> None:
    """Assign a dedicated Windows Taskbar AppUserModelID so shared pythonw.exe never borrows another app's icon."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass


def _inject_tool_paths() -> None:
    """Ensure bundled or workspace cloudflared.exe is discoverable on PATH."""
    root = Path(__file__).resolve().parent
    candidates = [
        root / "tools",
        root.parent / "tools" / "cloudflared",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links",
    ]
    existing = os.environ.get("PATH", "")
    prepend = [str(p) for p in candidates if p.is_dir() and str(p) not in existing]
    if prepend:
        os.environ["PATH"] = os.pathsep.join(prepend + [existing])


def main() -> int:
    _set_windows_app_id()
    _inject_tool_paths()
    if _run_startup_update_check():
        return 0
    from ui_app import MazeBattleApp

    app = MazeBattleApp()
    atexit.register(app.shutdown)
    try:
        app.run()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        app.shutdown()


if __name__ == "__main__":
    sys.exit(main())
