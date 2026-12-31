"""Maze Battle entrypoint — configures local tool PATH and runs clean lifecycle shutdown."""
from __future__ import annotations

import atexit
import ctypes
from datetime import datetime, timezone
import os
import subprocess
import sys
import traceback
from pathlib import Path

APP_USER_MODEL_ID = "Antigravity.MazeBattle.TerminalMultiplayer.1"


def _write_crash_log(exc: BaseException) -> Path:
    """Append a timestamped crash report with runtime versions to crash.log next to main.py."""
    log_path = Path(__file__).resolve().parent / "crash.log"
    try:
        import protocol

        app_ver = getattr(protocol, "APP_VERSION", "unknown")
    except Exception:
        app_ver = "unknown"
    try:
        import pygame

        pygame_ver = getattr(pygame, "__version__", "unknown")
    except Exception:
        pygame_ver = "not-installed"
    try:
        import websockets

        ws_ver = getattr(websockets, "__version__", "unknown")
    except Exception:
        ws_ver = "not-installed"

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = (
        f"=== Maze Battle Crash Report ({ts}) ===\n"
        f"App: {app_ver} | Python: {sys.version.split()[0]} | "
        f"pygame: {pygame_ver} | websockets: {ws_ver}\n"
    )
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(header + tb + "\n")
    except Exception:
        pass
    return log_path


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
    app = None
    try:
        from ui_app import MazeBattleApp

        app = MazeBattleApp()
        atexit.register(app.shutdown)
        app.run()
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        log_path = _write_crash_log(exc)
        print(f"[Maze Battle] Fatal error logged to: {log_path}", file=sys.stderr)
        return 1
    finally:
        if app is not None:
            try:
                app.shutdown()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
