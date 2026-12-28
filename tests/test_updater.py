"""Unit tests for auto_updater (TDD: version parsing, offline fallback, ZipSlip, and safe update)."""
from __future__ import annotations

import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

import auto_updater


class _FakeResponse:
    def __init__(self, data: bytes, url: str) -> None:
        self._stream = io.BytesIO(data)
        self._url = url
        self.headers = {"Content-Length": str(len(data))}

    def read(self, n: int = -1) -> bytes:
        return self._stream.read(n)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _build_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in entries.items():
            zf.writestr(arcname, content)
    return buf.getvalue()


class AutoUpdaterTests(unittest.TestCase):
    def test_parse_version_ordering_and_validation(self):
        self.assertEqual(auto_updater.parse_version("v1.1.0"), (1, 1, 0))
        self.assertEqual(auto_updater.parse_version("1.1.0"), auto_updater.parse_version("v1.1.0"))
        self.assertLess(auto_updater.parse_version("v1.1.0"), auto_updater.parse_version("v1.2.0"))
        self.assertGreater(auto_updater.parse_version("v1.10.0"), auto_updater.parse_version("v1.2.0"))

        for bad in ("", "latest", "1.2", "v1.2.x"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    auto_updater.parse_version(bad)

    def test_no_op_when_remote_version_is_same_or_older(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / "VERSION").write_text("v1.2.0\n", encoding="utf-8")
            (app_dir / "main.py").write_text("print('local')\n", encoding="utf-8")

            for remote_ver in (b"v1.2.0\n", b"v1.1.0\n"):
                calls: list[str] = []

                def fake_urlopen(req, timeout=None):
                    url = getattr(req, "full_url", str(req))
                    calls.append(url)
                    return _FakeResponse(remote_ver, url)

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    res = auto_updater.check_and_apply_update(app_dir, silent=True)

                self.assertFalse(res.updated)
                self.assertEqual(len(calls), 1)
                self.assertEqual((app_dir / "VERSION").read_text(encoding="utf-8").strip(), "v1.2.0")
                self.assertEqual((app_dir / "main.py").read_text(encoding="utf-8"), "print('local')\n")

    def test_fast_clean_no_op_on_timeout_or_http_404(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / "VERSION").write_text("v1.1.0", encoding="utf-8")

            seen_timeouts: list[float | None] = []

            def timeout_urlopen(req, timeout=None):
                seen_timeouts.append(timeout)
                raise TimeoutError("timed out")

            with patch("urllib.request.urlopen", side_effect=timeout_urlopen):
                res_timeout = auto_updater.check_and_apply_update(app_dir, silent=True)

            self.assertFalse(res_timeout.updated)
            self.assertEqual(seen_timeouts, [2.5])

            def not_found_urlopen(req, timeout=None):
                url = getattr(req, "full_url", str(req))
                raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=None)

            with patch("urllib.request.urlopen", side_effect=not_found_urlopen):
                res_404 = auto_updater.check_and_apply_update(app_dir, silent=True)

            self.assertFalse(res_404.updated)

    def test_valid_newer_zip_updates_runtime_files_and_preserves_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / "VERSION").write_text("v1.1.0\n", encoding="utf-8")
            (app_dir / "main.py").write_text("# old main\n", encoding="utf-8")
            venv_dir = app_dir / ".venv"
            venv_dir.mkdir()
            (venv_dir / "keep.txt").write_text("local-env", encoding="utf-8")
            tests_dir = app_dir / "tests"
            tests_dir.mkdir()
            (tests_dir / "local_test.py").write_text("# keep local", encoding="utf-8")

            zip_bytes = _build_zip_bytes({
                "maze-battle-main/VERSION": b"v1.2.0\n",
                "maze-battle-main/main.py": b"# new main v1.2.0\n",
                "maze-battle-main/protocol.py": b"APP_VERSION = 'v1.2.0'\n",
                "maze-battle-main/.venv/should_not_copy.txt": b"bad",
                "maze-battle-main/tests/should_skip.py": b"skip",
                "maze-battle-main/tools/should_skip.exe": b"skip",
                "maze-battle-main/tasks/todo.md": b"skip",
                "maze-battle-main/docs/index.html": b"<html>web client</html>",
            })

            def fake_urlopen(req, timeout=None):
                url = getattr(req, "full_url", str(req))
                if url == auto_updater.REMOTE_VERSION_URL:
                    return _FakeResponse(b"v1.2.0\n", url)
                if url == auto_updater.REMOTE_ZIP_URL:
                    return _FakeResponse(zip_bytes, url)
                raise AssertionError(f"Unexpected URL: {url}")

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                res = auto_updater.check_and_apply_update(app_dir, silent=True)

            self.assertTrue(res.updated)
            self.assertEqual((app_dir / "VERSION").read_text(encoding="utf-8").strip(), "v1.2.0")
            self.assertEqual((app_dir / "main.py").read_text(encoding="utf-8"), "# new main v1.2.0\n")
            self.assertEqual((app_dir / "protocol.py").read_text(encoding="utf-8"), "APP_VERSION = 'v1.2.0'\n")
            self.assertEqual((venv_dir / "keep.txt").read_text(encoding="utf-8"), "local-env")
            self.assertFalse((venv_dir / "should_not_copy.txt").exists())
            self.assertFalse((tests_dir / "should_skip.py").exists())
            self.assertFalse((app_dir / "tools").exists())
            self.assertFalse((app_dir / "tasks").exists())
            self.assertFalse((app_dir / "docs").exists())

    def test_zipslip_entry_is_rejected_without_writing_outside_app_dir(self):
        with tempfile.TemporaryDirectory() as outer_tmp:
            outer_root = Path(outer_tmp)
            app_dir = outer_root / "nested" / "app"
            app_dir.mkdir(parents=True)
            (app_dir / "VERSION").write_text("v1.1.0\n", encoding="utf-8")
            (app_dir / "main.py").write_text("# original\n", encoding="utf-8")

            evil_zip = _build_zip_bytes({
                "maze-battle-main/VERSION": b"v1.2.0\n",
                "maze-battle-main/main.py": b"# updated\n",
                "../../evil.bat": b"@echo evil\r\n",
            })

            def fake_urlopen(req, timeout=None):
                url = getattr(req, "full_url", str(req))
                if url == auto_updater.REMOTE_VERSION_URL:
                    return _FakeResponse(b"v1.2.0\n", url)
                return _FakeResponse(evil_zip, url)

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                res = auto_updater.check_and_apply_update(app_dir, silent=True)

            self.assertFalse(res.updated)
            self.assertFalse((outer_root / "evil.bat").exists())
            self.assertFalse((outer_root / "nested" / "evil.bat").exists())
            self.assertEqual((app_dir / "VERSION").read_text(encoding="utf-8").strip(), "v1.1.0")
            self.assertEqual((app_dir / "main.py").read_text(encoding="utf-8"), "# original\n")

    def test_untrusted_url_and_dirty_git_repo_are_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / "VERSION").write_text("v1.1.0", encoding="utf-8")

            with patch("urllib.request.urlopen") as mock_open:
                res_bad_url = auto_updater.check_and_apply_update(
                    app_dir,
                    silent=True,
                    version_url="https://evil.example.com/VERSION",
                )
            self.assertFalse(res_bad_url.updated)
            mock_open.assert_not_called()

            (app_dir / ".git").mkdir()
            dirty_proc = subprocess.CompletedProcess(["git", "status", "--porcelain"], 0, stdout=" M main.py\n", stderr="")
            with patch("subprocess.run", return_value=dirty_proc), patch("urllib.request.urlopen") as mock_open:
                res_dirty = auto_updater.check_and_apply_update(app_dir, silent=True)
            self.assertFalse(res_dirty.updated)
            self.assertEqual(res_dirty.status, "dirty_repo")
            mock_open.assert_not_called()

    def test_oversized_zip_is_rejected_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / "VERSION").write_text("v1.1.0", encoding="utf-8")

            class _HugeHeadersResp(_FakeResponse):
                def __init__(self, url: str) -> None:
                    super().__init__(b"", url)
                    self.headers = {"Content-Length": str(auto_updater.MAX_ZIP_BYTES + 1)}

            def fake_urlopen(req, timeout=None):
                url = getattr(req, "full_url", str(req))
                if url == auto_updater.REMOTE_VERSION_URL:
                    return _FakeResponse(b"v1.2.0\n", url)
                return _HugeHeadersResp(url)

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                res = auto_updater.check_and_apply_update(app_dir, silent=True)

            self.assertFalse(res.updated)
            self.assertEqual(res.status, "error")

    def test_main_startup_update_check_relaunches_only_when_updated(self):
        import os
        import main as app_main

        with patch.dict(os.environ, {"MAZE_BATTLE_SKIP_UPDATE": "1"}):
            with patch("auto_updater.check_and_apply_update") as mock_upd:
                self.assertFalse(app_main._run_startup_update_check())
                mock_upd.assert_not_called()

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAZE_BATTLE_SKIP_UPDATE", None)
            fake_res = auto_updater.UpdateResult(True, "v1.1.0", "v1.2.0", "updated", "Updated to v1.2.0!")
            with patch("auto_updater.check_and_apply_update", return_value=fake_res), patch("subprocess.Popen") as mock_popen:
                self.assertTrue(app_main._run_startup_update_check())
            mock_popen.assert_called_once()
            popen_kwargs = mock_popen.call_args.kwargs
            self.assertEqual(popen_kwargs["env"]["MAZE_BATTLE_SKIP_UPDATE"], "1")

    def test_redirect_handler_blocks_untrusted_redirect_hop_and_dirty_repo_fails_closed(self):
        import urllib.request

        self.assertTrue(hasattr(auto_updater, "_SafeRedirectHandler"))
        handler = auto_updater._SafeRedirectHandler()
        req = urllib.request.Request(auto_updater.REMOTE_VERSION_URL)
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.com/VERSION")
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://raw.githubusercontent.com/SimonFrosty/maze-battle/main/VERSION")

        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / ".git").mkdir()
            with patch("subprocess.run", side_effect=OSError("git missing")):
                self.assertTrue(auto_updater._is_dirty_git_repo(app_dir))

    def test_locked_file_copy_error_rolls_back_partial_writes(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            (app_dir / "VERSION").write_text("v1.1.0\n", encoding="utf-8")
            (app_dir / "main.py").write_text("# v1.1.0 main\n", encoding="utf-8")
            (app_dir / "protocol.py").write_text("# v1.1.0 protocol\n", encoding="utf-8")

            zip_bytes = _build_zip_bytes({
                "maze-battle-main/VERSION": b"v1.2.0\n",
                "maze-battle-main/main.py": b"# v1.2.0 main\n",
                "maze-battle-main/protocol.py": b"# v1.2.0 protocol\n",
            })

            def fake_urlopen(req, timeout=None):
                url = getattr(req, "full_url", str(req))
                if url == auto_updater.REMOTE_VERSION_URL:
                    return _FakeResponse(b"v1.2.0\n", url)
                return _FakeResponse(zip_bytes, url)

            real_copy2 = shutil.copy2
            copy_calls = 0

            def flaky_copy2(src, dst, *args, **kwargs):
                nonlocal copy_calls
                copy_calls += 1
                if copy_calls == 2:
                    raise PermissionError("Simulated locked file")
                return real_copy2(src, dst, *args, **kwargs)

            with patch("urllib.request.urlopen", side_effect=fake_urlopen), patch("shutil.copy2", side_effect=flaky_copy2):
                res = auto_updater.check_and_apply_update(app_dir, silent=True)

            self.assertFalse(res.updated)
            self.assertEqual((app_dir / "VERSION").read_text(encoding="utf-8"), "v1.1.0\n")
            self.assertEqual((app_dir / "main.py").read_text(encoding="utf-8"), "# v1.1.0 main\n")
            self.assertEqual((app_dir / "protocol.py").read_text(encoding="utf-8"), "# v1.1.0 protocol\n")


if __name__ == "__main__":
    unittest.main()
