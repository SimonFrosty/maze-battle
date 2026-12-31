"""Low-latency client-side SFX manager for Maze Battle (Yotipo WAV assets + bright A-major arcade chimes)."""
from __future__ import annotations

import io
import math
import struct
import wave
from pathlib import Path
from typing import Sequence

import pygame

SAMPLE_RATE = 44100


def pre_init_mixer() -> None:
    """Configure low-latency 44.1 kHz 16-bit stereo mixer buffer (~11.6 ms) before pygame.init()."""
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.pre_init(SAMPLE_RATE, -16, 2, 512)
    except Exception:
        pass


def _synth_wav_bytes(notes: Sequence[tuple[Sequence[float], float, int]]) -> bytes:
    """Synthesize a bright harmonic bell/arcade chime sequence as 44.1 kHz 16-bit stereo WAV bytes."""
    pcm = bytearray()
    two_pi = 2.0 * math.pi
    attack_samples = max(1, int(0.004 * SAMPLE_RATE))

    for freqs, dur_sec, amp in notes:
        total_samples = max(1, int(dur_sec * SAMPLE_RATE))
        inv_n = 1.0 / max(1, len(freqs))
        for i in range(total_samples):
            t = i / SAMPLE_RATE
            if i < attack_samples:
                env = i / attack_samples
            else:
                progress = (i - attack_samples) / max(1, total_samples - attack_samples)
                env = math.exp(-3.4 * progress) * (1.0 - 0.15 * progress)

            val = 0.0
            for f in freqs:
                w = two_pi * f * t
                # Warm bright arcade bell: fundamental + octave shimmer + soft 3rd harmonic
                val += math.sin(w) + 0.34 * math.sin(2.0 * w) + 0.12 * math.sin(3.0 * w)
            sample = int(max(-32767, min(32767, val * inv_n * 0.72 * amp * env)))
            pcm.extend(struct.pack("<hh", sample, sample))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


class SoundBank:
    """Loads Yotipo WAV clips + bright A-major game chimes; no-ops cleanly if audio hardware is absent."""

    # Calibrated per-cue volumes so movefail (peak 16704) matches harddrop (peak 3786) & erase1 (peak 5488)
    _VOLUMES: dict[str, float] = {
        "move": 0.95,
        "move_fail": 0.28,
        "button": 0.72,
        "fruit": 0.78,
        "wave_spawn": 0.65,
        "game_start": 0.75,
        "countdown_tick": 0.78,
        "countdown_go": 0.85,
        "escaped": 0.82,
        "win": 0.85,
        "game_over": 0.72,
        "dev_unlock": 0.75,
        "laser": 0.68,
        "medkit": 0.78,
        "coin": 0.76,
        "poi_capture": 0.84,
        "poi_capture_ally": 0.84,
        "poi_capture_enemy": 0.84,
        "ko": 0.80,
        "revive": 0.82,
        "defeat": 0.78,
        "stray_spawn": 0.38,
        "ally_hit_poi": 0.78,
        "enemy_hit_poi": 0.84,
        "player_hurt": 0.76,
        "assassin_spawn": 0.84,
        "test_chime": 0.76,
    }

    def __init__(self, sfx_dir: Path | None = None) -> None:
        self.enabled = False
        self.sounds: dict[str, pygame.mixer.Sound] = {}
        self._master_volume: int = 100
        self._sfx_volume: int = 100
        self._muted: bool = False
        self._gain: float = 1.0
        base_dir = sfx_dir or (Path(__file__).resolve().parent / "sfx")

        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(SAMPLE_RATE, -16, 2, 512)
            pygame.mixer.set_num_channels(16)
            self.enabled = True
        except Exception:
            self.enabled = False
            return

        file_cues = {
            "move": (base_dir / "harddrop.wav", [((150.0, 92.0), 0.075, 5200)]),
            "move_fail": (base_dir / "movefail.wav", [((195.0,), 0.060, 4800), ((145.0,), 0.075, 4600)]),
            "button": (base_dir / "erase1.wav", [((440.0, 880.0), 0.095, 5000)]),
            "stray_spawn": (
                base_dir / "stray_spawn.wav",
                [((110.0, 164.81), 0.140, 6200), ((98.0, 146.83), 0.240, 6600)],
            ),
        }
        for cue, (wav_path, fallback_notes) in file_cues.items():
            snd = self._load_file_or_synth(wav_path, fallback_notes)
            if snd is not None:
                self.sounds[cue] = snd

        # Bright A-major musical cues matching Yotipo's A-tuned palette
        synth_cues: dict[str, list[tuple[Sequence[float], float, int]]] = {
            "fruit": [
                ((880.0,), 0.042, 6200),
                ((1108.73,), 0.045, 6400),
                ((1318.51, 1760.0), 0.120, 6800),
            ],
            "wave_spawn": [
                ((659.25,), 0.048, 5200),
                ((987.77, 1318.51), 0.105, 5600),
            ],
            "game_start": [
                ((659.25,), 0.058, 5800),
                ((739.99,), 0.058, 6000),
                ((880.0, 1318.51), 0.165, 6600),
            ],
            "countdown_tick": [
                ((587.33, 880.0), 0.085, 6400),
            ],
            "countdown_go": [
                ((880.0,), 0.045, 6400),
                ((1108.73, 1760.0), 0.185, 7200),
            ],
            "escaped": [
                ((440.0,), 0.052, 6000),
                ((554.37,), 0.052, 6200),
                ((659.25,), 0.055, 6400),
                ((880.0, 1108.73), 0.190, 6800),
            ],
            "win": [
                ((440.0,), 0.072, 6200),
                ((554.37,), 0.072, 6400),
                ((659.25,), 0.072, 6600),
                ((880.0,), 0.090, 6800),
                ((659.25,), 0.062, 6200),
                ((880.0, 1108.73, 1318.51), 0.340, 7200),
            ],
            "game_over": [
                ((659.25,), 0.085, 5600),
                ((554.37,), 0.085, 5400),
                ((440.0, 659.25), 0.220, 5800),
            ],
            "dev_unlock": [
                ((659.25,), 0.045, 5800),
                ((830.61,), 0.045, 6000),
                ((987.77,), 0.045, 6200),
                ((1318.51, 1661.22), 0.150, 6600),
            ],
            "laser": [
                ((1480.0, 880.0), 0.028, 6000),
                ((740.0, 440.0), 0.055, 5200),
            ],
            "medkit": [
                ((554.37,), 0.055, 5800),
                ((659.25,), 0.055, 6000),
                ((880.0, 1108.73), 0.175, 6600),
            ],
            "coin": [
                ((1108.73,), 0.040, 6200),
                ((1760.0,), 0.095, 6600),
            ],
            "poi_capture_ally": [
                ((440.0,), 0.048, 6000),
                ((554.37,), 0.048, 6200),
                ((659.25,), 0.052, 6500),
                ((880.0, 1108.73, 1760.0), 0.220, 7200),
            ],
            "poi_capture_enemy": [
                ((220.0, 164.81), 0.095, 6800),
                ((185.0, 138.59), 0.100, 6800),
                ((146.83, 110.0, 82.41), 0.260, 7200),
            ],
            "ko": [
                ((329.63,), 0.080, 6200),
                ((277.18,), 0.085, 6000),
                ((220.0, 146.83), 0.200, 6400),
            ],
            "revive": [
                ((440.0,), 0.048, 5800),
                ((554.37,), 0.048, 6200),
                ((880.0,), 0.055, 6600),
                ((1108.73, 1318.51), 0.165, 6800),
            ],
            "defeat": [
                ((440.0,), 0.105, 6000),
                ((392.0,), 0.105, 5800),
                ((329.63,), 0.120, 5800),
                ((220.0, 261.63), 0.300, 6200),
            ],
            "ally_hit_poi": [
                ((554.37, 880.0), 0.042, 6000),
                ((659.25, 1108.73), 0.048, 6400),
                ((880.0, 1318.51), 0.115, 6800),
            ],
            "enemy_hit_poi": [
                ((146.83, 110.0), 0.090, 6800),
                ((110.0, 82.41), 0.175, 7000),
            ],
            "player_hurt": [
                ((311.13, 185.0), 0.040, 6400),
                ((196.0, 130.81), 0.065, 6200),
            ],
            "assassin_spawn": [
                ((1318.51, 1760.0), 0.042, 6800),
                ((), 0.024, 0),
                ((1661.22, 2217.46), 0.045, 7000),
                ((1760.0, 2217.46, 2637.02), 0.145, 7400),
            ],
            "test_chime": [
                ((), 0.045, 0),
                ((880.0,), 0.048, 5800),
                ((1108.73, 1318.51), 0.125, 6400),
            ],
        }
        for cue, notes in synth_cues.items():
            snd = self._load_synth(notes)
            if snd is not None:
                self.sounds[cue] = snd
        if "poi_capture_ally" in self.sounds:
            self.sounds["poi_capture"] = self.sounds["poi_capture_ally"]

    def _load_file_or_synth(
        self,
        path: Path,
        fallback_notes: Sequence[tuple[Sequence[float], float, int]],
    ) -> pygame.mixer.Sound | None:
        if path.is_file():
            try:
                return pygame.mixer.Sound(str(path))
            except Exception:
                pass
        return self._load_synth(fallback_notes)

    def _load_synth(self, notes: Sequence[tuple[Sequence[float], float, int]]) -> pygame.mixer.Sound | None:
        try:
            return pygame.mixer.Sound(file=io.BytesIO(_synth_wav_bytes(notes)))
        except Exception:
            return None

    def set_volume(
        self,
        master_pct: int = 100,
        sfx_pct: int = 100,
        muted: bool = False,
    ) -> float:
        """Update mixer master/SFX percentages and mute state; returns effective gain [0.0..1.0]."""
        try:
            m_val = 100 if isinstance(master_pct, bool) else int(round(float(master_pct)))
        except (TypeError, ValueError):
            m_val = 100
        try:
            s_val = 100 if isinstance(sfx_pct, bool) else int(round(float(sfx_pct)))
        except (TypeError, ValueError):
            s_val = 100
        self._master_volume = max(0, min(100, m_val))
        self._sfx_volume = max(0, min(100, s_val))
        self._muted = bool(muted)
        self._gain = (
            0.0
            if self._muted
            else (self._master_volume / 100.0) * (self._sfx_volume / 100.0)
        )
        return self._gain

    def apply_audio_settings(self, audio_dict: dict | None) -> float:
        """Apply an audio settings dict (or full settings dict containing 'audio')."""
        if not isinstance(audio_dict, dict):
            return self.set_volume(100, 100, False)
        src = audio_dict.get("audio") if isinstance(audio_dict.get("audio"), dict) else audio_dict
        return self.set_volume(
            src.get("master_volume", 100),
            src.get("sfx_volume", 100),
            src.get("muted", False),
        )

    def play(self, cue: str, volume_scale: float = 1.0) -> None:
        if not self.enabled or self._gain <= 0.0:
            return
        snd = self.sounds.get(cue)
        if snd is None:
            return
        try:
            base_vol = self._VOLUMES.get(cue, 0.75)
            final_vol = max(0.0, min(1.0, base_vol * self._gain * volume_scale))
            if final_vol <= 0.0:
                return
            ch = snd.play()
            if ch is not None:
                ch.set_volume(final_vol)
        except Exception:
            pass

    def play_test_sfx(self) -> bool:
        """Play UI click + A-major chime at the current effective gain (safe no-op if unavailable/muted)."""
        if not self.enabled or self._gain <= 0.0:
            return False
        self.play("button")
        self.play("test_chime")
        return True
