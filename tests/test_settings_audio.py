"""Unit tests for settings_store persistence/validation and SoundBank volume mixer."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

import settings_store
import sound_fx


class _FakeChannel:
    def __init__(self) -> None:
        self.volumes: list[float] = []

    def set_volume(self, vol: float) -> None:
        self.volumes.append(vol)


class _FakeSound:
    def __init__(self) -> None:
        self.play_count = 0
        self.channels: list[_FakeChannel] = []

    def play(self) -> _FakeChannel:
        self.play_count += 1
        ch = _FakeChannel()
        self.channels.append(ch)
        return ch


class SettingsStoreTests(unittest.TestCase):
    def test_default_settings_schema_and_isolation(self) -> None:
        s1 = settings_store.default_settings()
        s2 = settings_store.default_settings()
        self.assertEqual(s1, settings_store.DEFAULT_SETTINGS)
        self.assertEqual(s1["audio"], {"master_volume": 100, "sfx_volume": 100, "muted": False})
        self.assertEqual(
            s1["controls"],
            {
                "move_up": "W",
                "move_down": "S",
                "move_left": "A",
                "move_right": "D",
                "shoot": "SPACE",
                "medkit": "1",
                "reinforcement": "2",
                "fullscreen": "F11",
                "camera_mode": "F",
                "aim_mode": "mouse_and_arrows",
            },
        )
        self.assertEqual(
            s1["camera"],
            {
                "mode": "lock_player",
                "default_zoom": 1.0,
                "scroll_step_pct": 25,
                "max_zoom": 4.0,
                "smooth_follow": True,
            },
        )
        self.assertEqual(s1["display"], {"font_scale": 100, "show_gd_tutorial": True})

        s1["audio"]["master_volume"] = 12
        self.assertEqual(s2["audio"]["master_volume"], 100)
        self.assertEqual(settings_store.DEFAULT_SETTINGS["audio"]["master_volume"], 100)

    def test_sanitize_settings_clamping_and_valid_values(self) -> None:
        raw = {
            "audio": {"master_volume": 150, "sfx_volume": -20, "muted": True},
            "controls": {
                "move_up": " up ",
                "move_down": "down",
                "move_left": "q",
                "move_right": "e",
                "shoot": "r",
                "medkit": "tab",
                "reinforcement": "lshift",
                "fullscreen": "f10",
                "camera_mode": "c",
                "aim_mode": "arrows_only",
            },
            "camera": {
                "mode": "full_maze",
                "default_zoom": 2.34,
                "scroll_step_pct": 99,
                "max_zoom": 9.9,
                "smooth_follow": False,
            },
            "display": {"font_scale": 130},
        }
        clean = settings_store.sanitize_settings(raw)
        self.assertEqual(clean["audio"], {"master_volume": 100, "sfx_volume": 0, "muted": True})
        self.assertEqual(clean["controls"]["move_up"], "UP")
        self.assertEqual(clean["controls"]["move_down"], "DOWN")
        self.assertEqual(clean["controls"]["move_left"], "Q")
        self.assertEqual(clean["controls"]["move_right"], "E")
        self.assertEqual(clean["controls"]["shoot"], "R")
        self.assertEqual(clean["controls"]["medkit"], "TAB")
        self.assertEqual(clean["controls"]["reinforcement"], "SHIFT")
        self.assertEqual(clean["controls"]["fullscreen"], "F10")
        self.assertEqual(clean["controls"]["camera_mode"], "C")
        self.assertEqual(clean["controls"]["aim_mode"], "arrows_only")
        self.assertEqual(clean["camera"]["mode"], "full_maze")
        self.assertEqual(clean["camera"]["default_zoom"], 2.3)
        self.assertEqual(clean["camera"]["scroll_step_pct"], 35)
        self.assertEqual(clean["camera"]["max_zoom"], 5.0)
        self.assertFalse(clean["camera"]["smooth_follow"])
        self.assertEqual(clean["display"]["font_scale"], 130)

        # Lower clamps + default_zoom capped at max_zoom
        low = settings_store.sanitize_settings(
            {
                "camera": {
                    "default_zoom": 3.0,
                    "max_zoom": 2.5,
                    "scroll_step_pct": 1,
                },
                "display": {"font_scale": 115},
            }
        )
        self.assertEqual(low["camera"]["max_zoom"], 2.5)
        self.assertEqual(low["camera"]["default_zoom"], 2.5)
        self.assertEqual(low["camera"]["scroll_step_pct"], 5)
        self.assertEqual(low["display"]["font_scale"], 115)

    def test_sanitize_settings_corrupt_and_type_safety(self) -> None:
        for bad_root in (None, [], "corrupt", 123, True):
            self.assertEqual(settings_store.sanitize_settings(bad_root), settings_store.DEFAULT_SETTINGS)

        bad_fields = {
            "audio": {
                "master_volume": True,
                "sfx_volume": float("nan"),
                "muted": "not-a-bool",
            },
            "controls": {
                "move_up": "",
                "move_down": 999,
                "shoot": "NOT_A_REAL_KEY_XYZ",
                "aim_mode": "joystick_only",
            },
            "camera": {
                "mode": "free_fly",
                "default_zoom": float("inf"),
                "scroll_step_pct": False,
                "max_zoom": "huge",
                "smooth_follow": "maybe",
            },
            "display": {"font_scale": 120},
        }
        clean = settings_store.sanitize_settings(bad_fields)
        self.assertEqual(clean, settings_store.DEFAULT_SETTINGS)

        # Boolean font_scale must not be coerced as int(True)==1
        clean_bool_fs = settings_store.sanitize_settings({"display": {"font_scale": True}})
        self.assertEqual(clean_bool_fs["display"]["font_scale"], 100)

    def test_load_and_save_settings_round_trip_and_fail_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "settings.json"

            # Missing file -> defaults
            self.assertEqual(settings_store.load_settings(cfg_path), settings_store.DEFAULT_SETTINGS)

            # Corrupt JSON -> defaults
            cfg_path.write_text("{broken json", encoding="utf-8")
            self.assertEqual(settings_store.load_settings(cfg_path), settings_store.DEFAULT_SETTINGS)

            # Non-dict JSON -> defaults
            cfg_path.write_text("[1, 2, 3]", encoding="utf-8")
            self.assertEqual(settings_store.load_settings(cfg_path), settings_store.DEFAULT_SETTINGS)

            # Round-trip save & load
            custom = settings_store.default_settings()
            custom["audio"]["master_volume"] = 75
            custom["audio"]["sfx_volume"] = 60
            custom["audio"]["muted"] = False
            custom["controls"]["camera_mode"] = "TAB"
            custom["camera"]["default_zoom"] = 1.6
            custom["camera"]["smooth_follow"] = False
            custom["display"]["font_scale"] = 115

            self.assertTrue(settings_store.save_settings(custom, cfg_path))
            loaded = settings_store.load_settings(cfg_path)
            self.assertEqual(loaded, custom)

            # Atomic write leaves no stray temp files
            files = list(Path(tmpdir).iterdir())
            self.assertEqual(files, [cfg_path])

            # Saved JSON is valid and sanitized even if out-of-range input was passed
            custom["audio"]["master_volume"] = 999
            self.assertTrue(settings_store.save_settings(custom, cfg_path))
            on_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["audio"]["master_volume"], 100)

    def test_show_gd_tutorial_default_legacy_and_persistence(self) -> None:
        # Default is strictly True
        defaults = settings_store.default_settings()
        self.assertIs(defaults["display"]["show_gd_tutorial"], True)

        # Strict bool coercion & invalid fallback
        self.assertIs(
            settings_store.sanitize_settings({"display": {"show_gd_tutorial": False}})["display"]["show_gd_tutorial"],
            False,
        )
        self.assertIs(
            settings_store.sanitize_settings({"display": {"show_gd_tutorial": "false"}})["display"]["show_gd_tutorial"],
            False,
        )
        self.assertIs(
            settings_store.sanitize_settings({"display": {"show_gd_tutorial": "maybe"}})["display"]["show_gd_tutorial"],
            True,
        )
        self.assertIs(
            settings_store.sanitize_settings({"display": {"show_gd_tutorial": None}})["display"]["show_gd_tutorial"],
            True,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "settings.json"

            # Legacy settings.json without show_gd_tutorial cleanly defaults to True
            legacy_payload = {
                "audio": {"master_volume": 80, "sfx_volume": 90, "muted": False},
                "camera": {"mode": "lock_player", "smooth_follow": False},
                "display": {"font_scale": 115},
            }
            cfg_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
            loaded_legacy = settings_store.load_settings(cfg_path)
            self.assertEqual(loaded_legacy["display"]["font_scale"], 115)
            self.assertIs(loaded_legacy["display"]["show_gd_tutorial"], True)

            # Saving False persists across reload
            loaded_legacy["display"]["show_gd_tutorial"] = False
            self.assertTrue(settings_store.save_settings(loaded_legacy, cfg_path))
            reloaded = settings_store.load_settings(cfg_path)
            self.assertIs(reloaded["display"]["show_gd_tutorial"], False)
            self.assertEqual(reloaded["display"]["font_scale"], 115)

    def test_effective_volume_math_and_mute(self) -> None:
        self.assertAlmostEqual(settings_store.effective_volume(settings_store.default_settings()), 1.0)

        cfg = settings_store.default_settings()
        cfg["audio"]["master_volume"] = 50
        cfg["audio"]["sfx_volume"] = 50
        self.assertAlmostEqual(settings_store.effective_volume(cfg), 0.25)

        cfg["audio"]["master_volume"] = 80
        cfg["audio"]["sfx_volume"] = 50
        self.assertAlmostEqual(settings_store.effective_volume(cfg), 0.40)

        cfg["audio"]["muted"] = True
        self.assertEqual(settings_store.effective_volume(cfg), 0.0)

        # Also works when passed an audio sub-dict directly
        self.assertAlmostEqual(
            settings_store.effective_volume({"master_volume": 40, "sfx_volume": 50, "muted": False}),
            0.20,
        )
        self.assertEqual(
            settings_store.effective_volume({"master_volume": 100, "sfx_volume": 100, "muted": True}),
            0.0,
        )

    def test_find_keybind_conflicts(self) -> None:
        defaults = settings_store.default_settings()
        self.assertEqual(settings_store.find_keybind_conflicts(defaults["controls"]), {})
        self.assertEqual(settings_store.find_keybind_conflicts(defaults), {})

        conflicting = dict(defaults["controls"])
        conflicting["camera_mode"] = "w"  # conflicts with move_up="W"
        conflicting["reinforcement"] = "1"  # conflicts with medkit="1"
        conflicts = settings_store.find_keybind_conflicts(conflicting)
        self.assertEqual(
            conflicts,
            {
                "W": ["move_up", "camera_mode"],
                "1": ["medkit", "reinforcement"],
            },
        )

    def test_key_name_pygame_code_mapping_with_and_without_pygame(self) -> None:
        expected_pairs = [
            ("W", pygame.K_w),
            ("A", pygame.K_a),
            ("S", pygame.K_s),
            ("D", pygame.K_d),
            ("SPACE", pygame.K_SPACE),
            ("1", pygame.K_1),
            ("2", pygame.K_2),
            ("F", pygame.K_f),
            ("F11", pygame.K_F11),
            ("UP", pygame.K_UP),
            ("DOWN", pygame.K_DOWN),
            ("LEFT", pygame.K_LEFT),
            ("RIGHT", pygame.K_RIGHT),
            ("Q", pygame.K_q),
            ("E", pygame.K_e),
            ("R", pygame.K_r),
            ("TAB", pygame.K_TAB),
            ("SHIFT", pygame.K_LSHIFT),
            ("CTRL", pygame.K_LCTRL),
            ("ALT", pygame.K_LALT),
            ("ENTER", pygame.K_RETURN),
            ("ESC", pygame.K_ESCAPE),
        ]
        for name, code in expected_pairs:
            self.assertEqual(settings_store.key_name_to_pygame_code(name), code)
            self.assertEqual(settings_store.key_name_to_pygame_code(name.lower()), code)
            self.assertEqual(settings_store.pygame_code_to_key_name(code), name)

        # Verify pure-stdlib fallback works identically when pygame cannot be imported
        with mock.patch.dict(sys.modules, {"pygame": None}):
            for name, code in expected_pairs:
                self.assertEqual(settings_store.key_name_to_pygame_code(name), code)
                self.assertEqual(settings_store.pygame_code_to_key_name(code), name)
            self.assertIsNone(settings_store.key_name_to_pygame_code("NO_SUCH_KEY"))
            self.assertIsNone(settings_store.pygame_code_to_key_name(-999999))
            self.assertIsNone(settings_store.pygame_code_to_key_name(True))  # type: ignore[arg-type]


class SoundBankAudioTests(unittest.TestCase):
    def test_soundbank_gain_scaling_preserves_base_volumes(self) -> None:
        bank = sound_fx.SoundBank()
        bank.enabled = True
        fake_move_fail = _FakeSound()
        fake_stray = _FakeSound()
        fake_assassin = _FakeSound()
        bank.sounds["move_fail"] = fake_move_fail  # type: ignore[assignment]
        bank.sounds["stray_spawn"] = fake_stray  # type: ignore[assignment]
        bank.sounds["assassin_spawn"] = fake_assassin  # type: ignore[assignment]

        # Default gain 1.0 preserves exact calibrated base volumes
        self.assertAlmostEqual(bank._gain, 1.0)
        bank.play("move_fail")
        bank.play("stray_spawn")
        bank.play("assassin_spawn")
        self.assertAlmostEqual(fake_move_fail.channels[-1].volumes[-1], 0.28)
        self.assertAlmostEqual(fake_stray.channels[-1].volumes[-1], 0.38)
        self.assertAlmostEqual(fake_assassin.channels[-1].volumes[-1], sound_fx.SoundBank._VOLUMES["assassin_spawn"])

        # Half master * half SFX -> 0.25 gain applied on top of base_vol
        gain = bank.set_volume(50, 50, False)
        self.assertAlmostEqual(gain, 0.25)
        bank.play("move_fail")
        bank.play("stray_spawn")
        self.assertAlmostEqual(fake_move_fail.channels[-1].volumes[-1], 0.28 * 0.25)
        self.assertAlmostEqual(fake_stray.channels[-1].volumes[-1], 0.38 * 0.25)

        # apply_audio_settings works with full settings dict and audio sub-dict
        self.assertAlmostEqual(
            bank.apply_audio_settings({"audio": {"master_volume": 80, "sfx_volume": 50, "muted": False}}),
            0.40,
        )
        bank.play("move_fail")
        self.assertAlmostEqual(fake_move_fail.channels[-1].volumes[-1], 0.28 * 0.40)

        # Muted -> gain 0.0, play() is a no-op
        prev_count = fake_move_fail.play_count
        self.assertEqual(bank.set_volume(100, 100, True), 0.0)
        bank.play("move_fail")
        self.assertEqual(fake_move_fail.play_count, prev_count)

    def test_play_test_sfx_and_assassin_spawn_headless(self) -> None:
        bank = sound_fx.SoundBank()
        self.assertIn("assassin_spawn", sound_fx.SoundBank._VOLUMES)
        self.assertIn("test_chime", sound_fx.SoundBank._VOLUMES)
        if bank.enabled:
            self.assertIn("assassin_spawn", bank.sounds)
            self.assertIn("test_chime", bank.sounds)
            # Play real cues in headless dummy audio without raising
            bank.play("assassin_spawn")
            self.assertTrue(bank.play_test_sfx())

        # Verify play_test_sfx triggers button + test_chime at current effective gain
        bank.enabled = True
        fake_button = _FakeSound()
        fake_chime = _FakeSound()
        bank.sounds["button"] = fake_button  # type: ignore[assignment]
        bank.sounds["test_chime"] = fake_chime  # type: ignore[assignment]

        bank.set_volume(60, 50, False)  # gain = 0.30
        self.assertTrue(bank.play_test_sfx())
        self.assertEqual(fake_button.play_count, 1)
        self.assertEqual(fake_chime.play_count, 1)
        self.assertAlmostEqual(fake_button.channels[0].volumes[0], 0.72 * 0.30)
        self.assertAlmostEqual(fake_chime.channels[0].volumes[0], 0.76 * 0.30)

        # Muted -> no-op
        bank.set_volume(100, 100, True)
        self.assertFalse(bank.play_test_sfx())
        self.assertEqual(fake_button.play_count, 1)
        self.assertEqual(fake_chime.play_count, 1)

        # Disabled mixer -> no-op
        bank.set_volume(100, 100, False)
        bank.enabled = False
        self.assertFalse(bank.play_test_sfx())
        self.assertEqual(fake_button.play_count, 1)
        self.assertEqual(fake_chime.play_count, 1)


if __name__ == "__main__":
    unittest.main()
