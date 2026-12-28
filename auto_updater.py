"""Stdlib-only GitHub version checker and hardened zip auto-updater for Maze Battle."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile

REMOTE_VERSION_URL = "https://raw.githubusercontent.com/SimonFrosty/maze-battle/main/VERSION"
REMOTE_ZIP_URL = "https://codeload.github.com/SimonFrosty/maze-battle/zip/refs/heads/main"
DEFAULT_TIMEOUT_SEC = 2.5
MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024

SKIP_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "docs",
    "tools",
    "tests",
    "tasks",
    ".pytest_cache",
})

_ALLOWED_HOSTS = frozenset({"raw.githubusercontent.com", "codeload.github.com", "github.com"})
_ALLOWED_PATH_PREFIX = "/simonfrosty/maze-battle/"
_VERSION_RE = re.compile(r"^\s*[vV]?(\d+)\.(\d+)\.(\d+)\s*$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class UpdateResult:
    updated: bool
    local_version: str
    remote_version: str | None
    status: str
    message: str


def parse_version(version_str: str) -> tuple[int, int, int]:
    """Parse strict SemVer string ('v1.1.0' or '1.1.0') into (major, minor, patch)."""
    if not isinstance(version_str, str):
        raise ValueError("Version must be a string.")
    match = _VERSION_RE.match(version_str)
    if not match:
        raise ValueError(f"Invalid semantic version: {version_str!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def format_version(ver: tuple[int, int, int]) -> str:
    return f"v{ver[0]}.{ver[1]}.{ver[2]}"


def read_local_version(app_dir: Path) -> str:
    version_file = app_dir / "VERSION"
    if version_file.is_file():
        raw = version_file.read_text(encoding="utf-8", errors="replace").strip()
        if raw:
            return format_version(parse_version(raw))
    return "v0.0.0"


def is_allowed_url(url: str) -> bool:
    """Allow only HTTPS URLs on default port without credentials under SimonFrosty/maze-battle."""
    if not isinstance(url, str) or not url:
        return False
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() != "https":
        return False
    if parts.username or parts.password or parts.port not in (None, 443):
        return False
    if (parts.hostname or "").lower() not in _ALLOWED_HOSTS:
        return False
    return parts.path.lower().startswith(_ALLOWED_PATH_PREFIX)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP 3xx redirect target against the GitHub allowlist before connecting."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        if not is_allowed_url(resolved):
            raise ValueError(f"Blocked untrusted redirect target: {resolved}")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


_STDLIB_URLOPEN = urllib.request.urlopen
_SAFE_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _is_dirty_git_repo(app_dir: Path) -> bool:
    if not (app_dir / ".git").exists():
        return False
    git_exe = shutil.which("git")
    if not git_exe:
        fallback = Path(r"D:\antigravity\tools\git\cmd\git.exe")
        git_exe = str(fallback) if fallback.is_file() else "git"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [git_exe, "-C", str(app_dir), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            creationflags=flags,
        )
        if proc.returncode != 0:
            return True
        return bool(proc.stdout.strip())
    except Exception:
        return True


def _download_bytes(url: str, timeout: float, max_bytes: int) -> bytes:
    if not is_allowed_url(url):
        raise ValueError(f"Blocked untrusted URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "MazeBattle-Updater/1.1"})
    open_fn = _SAFE_OPENER.open if urllib.request.urlopen is _STDLIB_URLOPEN else urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:
        final_url = resp.geturl() if hasattr(resp, "geturl") else url
        if isinstance(final_url, str) and final_url and not is_allowed_url(final_url):
            raise ValueError(f"Blocked untrusted redirect target: {final_url}")

        headers = getattr(resp, "headers", None)
        if headers is not None:
            content_len = headers.get("Content-Length")
            if content_len is not None:
                try:
                    if int(content_len) > max_bytes:
                        raise ValueError("Remote payload exceeds maximum allowed size.")
                except ValueError as exc:
                    if "exceeds" in str(exc):
                        raise

        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Remote payload exceeded maximum allowed byte cap.")
            chunks.append(chunk)
        return b"".join(chunks)


def _extract_staged_archive(zip_bytes: bytes, app_dir: Path, stage_dir: Path) -> list[Path]:
    """Validate zip entries against ZipSlip/symlinks and extract runtime files to stage_dir."""
    import io

    app_root = app_dir.resolve()
    stage_root = stage_dir.resolve()
    staged_rel_paths: list[Path] = []
    total_uncompressed = 0

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        infos = zf.infolist()
        parsed_entries: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []

        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if "\x00" in raw_name or raw_name.startswith("/") or _DRIVE_PREFIX_RE.match(raw_name):
                raise ValueError(f"Unsafe archive entry path: {info.filename!r}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"Symlink entries are disallowed: {info.filename!r}")
            parts = tuple(p for p in PurePosixPath(raw_name).parts if p not in ("", "."))
            if any(p == ".." for p in parts):
                raise ValueError(f"ZipSlip traversal rejected: {info.filename!r}")
            if parts:
                parsed_entries.append((info, parts))

        if not parsed_entries:
            raise ValueError("Archive is empty.")

        # GitHub zipballs wrap all files in a single top-level directory (e.g. maze-battle-main/).
        strip_prefix = len({p[0] for _, p in parsed_entries}) == 1 and any(len(p) >= 2 for _, p in parsed_entries)

        for info, parts in parsed_entries:
            rel_parts = parts[1:] if strip_prefix else parts
            if not rel_parts or info.is_dir():
                continue
            if any(part.lower() in SKIP_DIRS for part in rel_parts):
                continue

            rel_path = Path(*rel_parts)
            stage_target = (stage_root / rel_path).resolve()
            dest_target = (app_root / rel_path).resolve()
            if not stage_target.is_relative_to(stage_root) or not dest_target.is_relative_to(app_root):
                raise ValueError(f"Path escapes target directory: {info.filename!r}")

            stage_target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(stage_target, "wb") as dst:
                while True:
                    buf = src.read(65536)
                    if not buf:
                        break
                    total_uncompressed += len(buf)
                    if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                        raise ValueError("Uncompressed archive exceeds safety cap.")
                    dst.write(buf)
            staged_rel_paths.append(rel_path)

    if not (stage_root / "VERSION").is_file() or not (stage_root / "main.py").is_file():
        raise ValueError("Update archive missing required VERSION or main.py.")

    return staged_rel_paths


def check_and_apply_update(
    app_dir: Path | None = None,
    *,
    silent: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    version_url: str = REMOTE_VERSION_URL,
    zip_url: str = REMOTE_ZIP_URL,
) -> UpdateResult:
    """Check GitHub VERSION and safely apply update if remote > local. Fails open cleanly."""
    root = (app_dir or Path(__file__).resolve().parent).resolve()

    def _log(text: str) -> None:
        if not silent:
            print(text)

    try:
        local_ver_str = read_local_version(root)
        local_ver = parse_version(local_ver_str)
    except Exception:
        local_ver_str = "v0.0.0"
        local_ver = (0, 0, 0)

    _log(f"Current version: {local_ver_str}")

    if _is_dirty_git_repo(root):
        msg = "Local git repository has uncommitted changes; skipping auto-update."
        _log(f"[!] {msg}")
        return UpdateResult(False, local_ver_str, None, "dirty_repo", msg)

    try:
        remote_raw = _download_bytes(version_url, timeout=timeout, max_bytes=1024).decode("utf-8", errors="strict")
        remote_ver = parse_version(remote_raw)
        remote_ver_str = format_version(remote_ver)
    except Exception as exc:
        msg = f"Update check skipped (offline or unavailable: {exc})."
        _log("Latest GitHub version: unavailable (offline/timeout)")
        _log(msg)
        return UpdateResult(False, local_ver_str, None, "offline", msg)

    _log(f"Latest GitHub version: {remote_ver_str}")

    if remote_ver <= local_ver:
        msg = "Already up to date!"
        _log(msg)
        return UpdateResult(False, local_ver_str, remote_ver_str, "up_to_date", msg)

    try:
        zip_bytes = _download_bytes(zip_url, timeout=max(timeout, 10.0), max_bytes=MAX_ZIP_BYTES)
        with tempfile.TemporaryDirectory(prefix="mb_update_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            stage_dir = tmp_root / "stage"
            backup_dir = tmp_root / "backup"
            stage_dir.mkdir(parents=True, exist_ok=True)
            backup_dir.mkdir(parents=True, exist_ok=True)
            rel_paths = _extract_staged_archive(zip_bytes, root, stage_dir)
            # Copy non-VERSION files first, then VERSION last; restore originals if any file is locked mid-update.
            ordered = sorted(rel_paths, key=lambda p: 1 if p.as_posix() == "VERSION" else 0)
            backed_up: list[tuple[Path, Path]] = []
            created_new: list[Path] = []
            try:
                for rel_path in ordered:
                    dest = root / rel_path
                    if dest.is_file():
                        bak = backup_dir / rel_path
                        bak.parent.mkdir(parents=True, exist_ok=True)
                        bak.write_bytes(dest.read_bytes())
                        backed_up.append((bak, dest))
                    else:
                        created_new.append(dest)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(stage_dir / rel_path, dest)
            except Exception:
                for dest in reversed(created_new):
                    try:
                        dest.unlink(missing_ok=True)
                    except OSError:
                        pass
                for bak, dest in reversed(backed_up):
                    try:
                        dest.write_bytes(bak.read_bytes())
                    except OSError:
                        pass
                raise
    except Exception as exc:
        msg = f"Update aborted safely: {exc}"
        _log(f"[!] {msg}")
        return UpdateResult(False, local_ver_str, remote_ver_str, "error", msg)

    msg = f"Updated to {remote_ver_str}!"
    _log(msg)
    return UpdateResult(True, local_ver_str, remote_ver_str, "updated", msg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check and apply Maze Battle updates from GitHub.")
    parser.add_argument("--silent", action="store_true", help="Suppress console output.")
    args = parser.parse_args(argv)
    check_and_apply_update(silent=args.silent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
