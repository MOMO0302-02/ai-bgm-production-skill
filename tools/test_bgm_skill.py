#!/usr/bin/env python3
"""Zero-binary synthetic test suite for ai-bgm-production (supports --strict)."""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skill" / "ai-bgm-production"
KIT_PATH = SKILL_DIR / "scripts" / "bgm_kit.py"
VALIDATE_PATH = REPO_ROOT / "tools" / "validate_skill.py"
BUILD_PATH = REPO_ROOT / "tools" / "build_release.py"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bgm_kit = _load_module("bgm_kit_under_test", KIT_PATH)
validate_skill = _load_module("validate_skill_under_test", VALIDATE_PATH)
build_release = _load_module("build_release_under_test", BUILD_PATH)


# ---------------------------------------------------------------------------
# Zero-Binary Synthetic WAV Generators
# ---------------------------------------------------------------------------


def _write_wav_16bit(path: Path, channels: list[list[float]], sr: int = 44100) -> None:
    n_ch = len(channels)
    n_frames = len(channels[0])
    pcm = bytearray()
    for i in range(n_frames):
        for ch in range(n_ch):
            v = max(-1.0, min(1.0, channels[ch][i]))
            pcm.extend(struct.pack("<h", int(round(v * 32767.0))))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(n_ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(pcm))


def _make_sine(path: Path, *, freq: float = 1000.0, dur: float = 2.0, sr: int = 44100, amp: float = 0.4, stereo_mode: str = "mono") -> None:
    n = int(round(dur * sr))
    sig = [amp * math.sin(2.0 * math.pi * freq * i / sr) for i in range(n)]
    if stereo_mode == "mono":
        _write_wav_16bit(path, [sig], sr)
    elif stereo_mode == "copy":
        _write_wav_16bit(path, [sig, sig], sr)
    elif stereo_mode == "neg_phase":
        _write_wav_16bit(path, [sig, [-x for x in sig]], sr)
    else:
        raise ValueError(stereo_mode)


def _make_lofi_chords(path: Path, *, dur: float = 3.0, sr: int = 44100, amp: float = 0.28, add_45ms_beep_at: float | None = None) -> None:
    """Rich multi-harmonic stereo chord progression with natural decorrelation (safe L/R correlation ~0.35-0.75)."""
    n = int(round(dur * sr))
    rng = random.Random(42)
    chords = [
        [261.63, 329.63, 392.00, 493.88, 587.33],  # Cmaj9
        [220.00, 261.63, 329.63, 392.00, 493.88],  # Am9
        [174.61, 220.00, 261.63, 329.63, 392.00],  # Fmaj9
    ]
    left = [0.0] * n
    right = [0.0] * n
    for i in range(n):
        t = i / sr
        c_idx = int(t / (dur / len(chords))) % len(chords)
        freqs = chords[c_idx]
        env = 0.8 + 0.2 * math.sin(2.0 * math.pi * 0.8 * t)
        sl = 0.0
        sr_v = 0.0
        for fi, f in enumerate(freqs):
            w = 1.0 / (len(freqs) * 0.8)
            # Slight stereo detune & phase spread for natural wide-stereo (not mono copy, not phase inverted)
            sl += w * (math.sin(2.0 * math.pi * f * t + fi * 0.3) + 0.25 * math.sin(2.0 * math.pi * 2.0 * f * t))
            sr_v += w * (math.sin(2.0 * math.pi * (f * 1.003) * t + fi * 0.7 + 0.45) + 0.25 * math.sin(2.0 * math.pi * 2.0 * f * t + 0.3))
        # Subtle vinyl/tape noise bed
        nl = (rng.random() - 0.5) * 0.03
        nr = (rng.random() - 0.5) * 0.03
        left[i] = amp * env * sl + nl
        right[i] = amp * env * sr_v + nr

    if add_45ms_beep_at is not None:
        s0 = int(round(add_45ms_beep_at * sr))
        s1 = min(n, s0 + int(round(0.045 * sr)))
        for i in range(s0, s1):
            t = (i - s0) / sr
            beep = 0.55 * math.sin(2.0 * math.pi * 2400.0 * t)
            left[i] = max(-0.98, min(0.98, left[i] * 0.15 + beep))
            right[i] = max(-0.98, min(0.98, right[i] * 0.15 + beep))

    _write_wav_16bit(path, [left, right], sr)


def _make_beep_in_silence(path: Path, *, dur: float = 2.0, beep_at: float = 0.8, beep_ms: float = 45.0, freq: float = 2000.0, sr: int = 44100) -> None:
    n = int(round(dur * sr))
    sig = [0.0] * n
    s0 = int(round(beep_at * sr))
    s1 = min(n, s0 + int(round((beep_ms / 1000.0) * sr)))
    for i in range(s0, s1):
        sig[i] = 0.5 * math.sin(2.0 * math.pi * freq * (i - s0) / sr)
    _write_wav_16bit(path, [sig], sr)


def _make_hook_track(path: Path, *, dur: float = 12.0, drop_at: float = 5.0, sr: int = 44100) -> None:
    """Quiet intro transitioning to energetic chordal drop at drop_at."""
    n = int(round(dur * sr))
    rng = random.Random(7)
    left = [0.0] * n
    right = [0.0] * n
    for i in range(n):
        t = i / sr
        amp = 0.04 if t < drop_at else 0.35
        l_s = amp * (0.5 * math.sin(2.0 * math.pi * 220.0 * t) + 0.5 * math.sin(2.0 * math.pi * 330.0 * t))
        r_s = amp * (0.5 * math.sin(2.0 * math.pi * 220.5 * t + 0.4) + 0.5 * math.sin(2.0 * math.pi * 440.0 * t + 0.2))
        left[i] = l_s + (rng.random() - 0.5) * amp * 0.1
        right[i] = r_s + (rng.random() - 0.5) * amp * 0.1
    _write_wav_16bit(path, [left, right], sr)


def _sample_catalog(now_iso: str = "2026-12-22T12:00:00Z") -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "freshness_window_hours": 168,
        "tracks": [
            {
                "track_id": "bgm_demo_trend_01",
                "title": "Demo Trend 01",
                "tier": 1,
                "license_class": "organic_trending",
                "license_name": "Platform-Trending-Organic",
                "collected_at": now_iso,
                "duration_sec": 30.0,
                "sha256": "a" * 64,
                "reuse_family_id": "fam_trend_01",
                "role": "hero_hook",
                "has_vocals": True,
                "is_holiday": False,
                "status": "active",
                "mood_tags": ["upbeat"],
                "mute_risk_level": "medium",
                "spark_ads_eligible": False,
                "standby_commercial_track_id": "bgm_demo_comm_01",
                "qa_metrics": {"analysis_sr": 44100, "lr_correlation": 0.45, "mono_fold_loss_db": 1.4, "pure_tone_ratio": 0.18, "short_beep_detected": False},
            },
            {
                "track_id": "bgm_demo_comm_01",
                "title": "Demo Comm 01",
                "tier": 2,
                "license_class": "commercial_cleared",
                "license_name": "AI-Commercial",
                "collected_at": now_iso,
                "duration_sec": 20.0,
                "sha256": "b" * 64,
                "reuse_family_id": "fam_comm_01",
                "role": "bgm_instrumental",
                "has_vocals": False,
                "is_holiday": False,
                "status": "active",
                "mood_tags": ["calm", "upbeat"],
                "mute_risk_level": "low",
                "spark_ads_eligible": True,
                "standby_commercial_track_id": None,
                "qa_metrics": {"analysis_sr": 44100, "lr_correlation": 0.55, "mono_fold_loss_db": 1.1, "pure_tone_ratio": 0.22, "short_beep_detected": False},
            },
            {
                "track_id": "bgm_demo_comm_02",
                "title": "Demo Comm 02",
                "tier": 3,
                "license_class": "commercial_cleared",
                "license_name": "CC0-1.0",
                "collected_at": now_iso,
                "duration_sec": 25.0,
                "sha256": "c" * 64,
                "reuse_family_id": "fam_comm_02",
                "role": "bgm_instrumental",
                "has_vocals": False,
                "is_holiday": False,
                "status": "active",
                "mood_tags": ["calm"],
                "mute_risk_level": "low",
                "spark_ads_eligible": True,
                "standby_commercial_track_id": None,
                "qa_metrics": {"analysis_sr": 44100, "lr_correlation": 0.62, "mono_fold_loss_db": 0.9, "pure_tone_ratio": 0.19, "short_beep_detected": False},
            },
            {
                "track_id": "bgm_demo_holiday_01",
                "title": "Demo Holiday 01",
                "tier": 3,
                "license_class": "commercial_cleared",
                "license_name": "Mixkit Stock Music Free License",
                "collected_at": now_iso,
                "duration_sec": 30.0,
                "sha256": "d" * 64,
                "reuse_family_id": None,
                "role": "bgm_instrumental",
                "has_vocals": False,
                "is_holiday": True,
                "status": "excluded_holiday",
                "mood_tags": ["holiday"],
                "mute_risk_level": "low",
                "spark_ads_eligible": True,
                "standby_commercial_track_id": None,
                "qa_metrics": {"analysis_sr": 44100, "lr_correlation": 0.50, "mono_fold_loss_db": 1.2, "pure_tone_ratio": 0.21, "short_beep_detected": False},
            },
            {
                "track_id": "bgm_demo_negphase_01",
                "title": "Demo NegPhase 01",
                "tier": 2,
                "license_class": "commercial_cleared",
                "license_name": "AI-Commercial",
                "collected_at": now_iso,
                "duration_sec": 30.0,
                "sha256": "e" * 64,
                "reuse_family_id": None,
                "role": "bgm_instrumental",
                "has_vocals": False,
                "is_holiday": False,
                "status": "quarantined",
                "mood_tags": ["calm"],
                "mute_risk_level": "low",
                "spark_ads_eligible": True,
                "standby_commercial_track_id": None,
                "qa_metrics": {"analysis_sr": 44100, "lr_correlation": -0.65, "mono_fold_loss_db": 4.5, "pure_tone_ratio": 0.20, "short_beep_detected": False},
            },
            {
                "track_id": "bgm_demo_unknown_01",
                "title": "Demo Unknown 01",
                "tier": 3,
                "license_class": "license_unknown",
                "license_name": "Unverified",
                "collected_at": now_iso,
                "duration_sec": 30.0,
                "sha256": "f" * 64,
                "reuse_family_id": None,
                "role": "bgm_instrumental",
                "has_vocals": False,
                "is_holiday": False,
                "status": "active",
                "mood_tags": ["calm"],
                "mute_risk_level": "high",
                "spark_ads_eligible": False,
                "standby_commercial_track_id": None,
                "qa_metrics": {"analysis_sr": 44100, "lr_correlation": 0.40, "mono_fold_loss_db": 1.6, "pure_tone_ratio": 0.15, "short_beep_detected": False},
            },
        ],
    }


# ---------------------------------------------------------------------------
# Unit & Integration Tests
# ---------------------------------------------------------------------------


class TestAudioDSP(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_1khz_pure_sine_flagged_review_required(self) -> None:
        p = self.dir / "sine_1k_mono.wav"
        _make_sine(p, freq=1000.0, dur=2.0, stereo_mode="mono")
        res = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", stage="raw")
        self.assertGreaterEqual(res["pure_tone_ratio"], 0.55)
        self.assertIn("review_required", res["flags"])
        self.assertFalse(res["short_beep_detected"], "Continuous 1kHz sine must not be mislabeled as short beep.")
        self.assertEqual(res["analysis_sr"], 44100)

    def test_45ms_beep_in_silence_and_music_detected(self) -> None:
        p1 = self.dir / "beep_silence.wav"
        _make_beep_in_silence(p1, dur=2.0, beep_at=0.8, beep_ms=45.0, freq=2200.0)
        r1 = bgm_kit.analyze_audio_mix(p1, role="sfx_bed", stage="raw")
        self.assertTrue(r1["short_beep_detected"], f"Expected 45ms beep detection in silence: {r1}")
        self.assertIn("review_required", r1["flags"])
        self.assertTrue(25.0 <= r1["short_beeps"][0]["duration_ms"] <= 250.0)

        p2 = self.dir / "beep_music.wav"
        _make_lofi_chords(p2, dur=3.0, add_45ms_beep_at=1.2)
        r2 = bgm_kit.analyze_audio_mix(p2, role="bgm_instrumental", stage="raw")
        self.assertTrue(r2["short_beep_detected"], f"Expected 45ms beep detection in chords: {r2}")

    def test_neg_phase_lr_cancellation_blocked_with_per_channel_rms(self) -> None:
        p = self.dir / "neg_phase.wav"
        _make_sine(p, freq=440.0, dur=1.5, amp=0.4, stereo_mode="neg_phase")
        res = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", stage="raw")
        self.assertEqual(res["verdict"], "block")
        self.assertFalse(res["ok"])
        self.assertLess(res["lr_correlation"], -0.99)
        self.assertGreater(res["mono_fold_loss_db"], 4.0)
        # Per-channel RMS must reflect real channel energy (~ -11 dBFS), NOT cancelled silence
        self.assertGreater(res["rms_per_channel_db"][0], -15.0)
        self.assertGreater(res["rms_per_channel_db"][1], -15.0)
        self.assertIn("PHASE_INVERTED_SPECTRAL_USES_LOUDER_CHANNEL", res["flags"])
        self.assertGreaterEqual(res["pure_tone_ratio"], 0.55)

    def test_stereo_mono_copy_blocked(self) -> None:
        p = self.dir / "mono_copy.wav"
        _make_sine(p, freq=440.0, dur=1.5, amp=0.35, stereo_mode="copy")
        res = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", stage="raw")
        self.assertTrue(res["stereo_mono_copy"])
        self.assertGreater(res["lr_correlation"], 0.9995)
        self.assertTrue(any("STEREO_MONO_COPY_FAIL" in b for b in res["blockers"]))
        self.assertEqual(res["verdict"], "block")

    def test_lofi_chords_pass_cleanly(self) -> None:
        p = self.dir / "lofi_chords.wav"
        _make_lofi_chords(p, dur=3.0)
        res = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", stage="raw")
        self.assertTrue(res["ok"], f"Expected Lo-Fi chords pass, got blockers={res['blockers']}")
        self.assertLess(res["pure_tone_ratio"], 0.55, f"Unexpected pure tone ratio: {res['pure_tone_ratio']}")
        self.assertFalse(res["short_beep_detected"])
        self.assertFalse(res["stereo_mono_copy"])
        self.assertLess(res["mono_fold_loss_db"], 3.0)

    def test_detect_hook_dynamic_vs_flat(self) -> None:
        p_dyn = self.dir / "hook_dyn.wav"
        _make_hook_track(p_dyn, dur=12.0, drop_at=5.0)
        r_dyn = bgm_kit.detect_hook_candidate(p_dyn, target_duration_sec=3.0, video_timeline_offset_sec=1.5)
        self.assertIn(r_dyn["confidence"], ("high", "medium"))
        self.assertAlmostEqual(r_dyn["hook_start_sec"], 5.0, delta=0.8)
        self.assertEqual(r_dyn["video_timeline_offset_sec"], 1.5)

        p_flat = self.dir / "hook_flat.wav"
        _make_sine(p_flat, freq=300.0, dur=6.0, stereo_mode="mono")
        r_flat = bgm_kit.detect_hook_candidate(p_flat, target_duration_sec=2.0)
        self.assertEqual(r_flat["confidence"], "low")
        self.assertTrue(r_flat["requires_manual_listen"])

    def test_offset_out_of_range_and_equal_length_edge(self) -> None:
        p = self.dir / "two_sec.wav"
        _make_lofi_chords(p, dur=2.0)
        # Equal-length edge: offset=0.0, duration=2.0 -> MUST PASS
        r_eq = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", offset_sec=0.0, target_duration_sec=2.0)
        self.assertTrue(r_eq["ok"])

        # Out-of-range offset -> MUST RAISE OFFSET_OUT_OF_RANGE (no silent 0.0s fallback!)
        with self.assertRaises(bgm_kit.BgmKitError) as ctx:
            bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", offset_sec=1.5, target_duration_sec=1.0)
        self.assertEqual(ctx.exception.code, "OFFSET_OUT_OF_RANGE")

        # Negative offset -> OFFSET_OUT_OF_RANGE
        with self.assertRaises(bgm_kit.BgmKitError) as ctx2:
            bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", offset_sec=-0.1, target_duration_sec=1.0)
        self.assertEqual(ctx2.exception.code, "OFFSET_OUT_OF_RANGE")

        # Explicit allow_loop=True permits overrun
        r_loop = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", offset_sec=1.5, target_duration_sec=1.0, allow_loop=True)
        self.assertTrue(r_loop["ok"])

    def test_vocal_clash_ducking_plan(self) -> None:
        p = self.dir / "vocal_bed.wav"
        _make_lofi_chords(p, dur=2.0)
        r_voc = bgm_kit.analyze_audio_mix(p, role="bgm_with_vocals", has_vocals=True)
        self.assertEqual(r_voc["ducking_plan"]["duck_db_range"], [-10.0, -8.0])
        self.assertEqual(r_voc["ducking_plan"]["vocal_pocket_eq_hz"], [300, 3000])
        r_inst = bgm_kit.analyze_audio_mix(p, role="bgm_instrumental", has_vocals=False)
        self.assertEqual(r_inst["ducking_plan"]["duck_db_range"], [-6.0, -5.5])
        self.assertIsNone(r_inst["ducking_plan"]["vocal_pocket_eq_hz"])


class TestAllocationAndLocking(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now_iso = "2026-12-22T12:00:00Z"
        self.now = bgm_kit.parse_tz_timestamp(self.now_iso)
        self.cat_path = self.dir / "catalog.json"
        self.ledger_path = self.dir / "ledger.json"
        bgm_kit.write_json_atomic(self.cat_path, _sample_catalog(self.now_iso))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_organic_direct_mix_vs_spark_ads_gate(self) -> None:
        # Tier 1 organic_trending allowed under organic_direct_mix with risk metadata
        r_org = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "ACC_A", "usage_context": "organic_direct_mix", "tier": 1, "reserve": True, "clean_mix_path": "clean.wav"},
            now=self.now,
        )
        resv = r_org["reservation"]
        self.assertEqual(resv["license_class"], "organic_trending")
        self.assertFalse(resv["spark_ads_eligible"])
        self.assertEqual(resv["standby_commercial_track_id"], "bgm_demo_comm_01")
        self.assertEqual(resv["mute_risk_level"], "medium")
        self.assertEqual(resv["clean_mix_path"], "clean.wav")
        self.assertIn("conversion_notice", resv)

        # Tier 1 organic_trending HARD-BLOCKED under spark_ads / paid_ads
        for usage in ("spark_ads", "paid_ads"):
            with self.assertRaises(bgm_kit.BgmKitError) as ctx:
                bgm_kit.pick_track(
                    self.cat_path,
                    self.ledger_path,
                    {"account_id": "ACC_B", "usage_context": usage, "tier": 1},
                    now=self.now,
                )
            self.assertEqual(ctx.exception.code, "NO_ELIGIBLE_TRACK")

        # license_unknown blocked under both organic_direct_mix and spark_ads when forced
        unknown_only = {"schema_version": "1.0.0", "freshness_window_hours": 168, "tracks": [_sample_catalog(self.now_iso)["tracks"][5]]}
        u_path = self.dir / "unknown.json"
        bgm_kit.write_json_atomic(u_path, unknown_only)
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(u_path, self.ledger_path, {"account_id": "ACC_C", "usage_context": "organic_direct_mix"}, now=self.now)

    def test_20_request_single_track_race(self) -> None:
        single_cat = {"schema_version": "1.0.0", "freshness_window_hours": 168, "tracks": [_sample_catalog(self.now_iso)["tracks"][1]]}
        sc_path = self.dir / "single.json"
        bgm_kit.write_json_atomic(sc_path, single_cat)

        def _worker(i: int) -> tuple[bool, str]:
            try:
                out = bgm_kit.pick_track(
                    sc_path,
                    self.ledger_path,
                    {"account_id": f"ACC_{i:02d}", "usage_context": "commercial_organic", "reserve": True, "request_id": f"race_{i}"},
                    now=self.now,
                )
                return True, out["reservation"]["track_id"]
            except bgm_kit.BgmKitError as exc:
                return False, exc.code

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(_worker, range(20)))

        wins = [r for r in results if r[0]]
        losses = [r for r in results if not r[0]]
        self.assertEqual(len(wins), 1, f"Expected exactly 1 winner in 20-way race, got {len(wins)}: {results}")
        self.assertEqual(len(losses), 19)
        ledger = bgm_kit.load_json_strict(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["reservations"]), 1)

    def test_idempotent_retry(self) -> None:
        r1 = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "ACC_IDEM", "usage_context": "commercial_organic", "reserve": True, "request_id": "req_abc_1"},
            now=self.now,
        )
        r2 = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "ACC_IDEM", "usage_context": "commercial_organic", "reserve": True, "request_id": "req_abc_1"},
            now=self.now,
        )
        self.assertFalse(r1["idempotent_replay"])
        self.assertTrue(r2["idempotent_replay"])
        self.assertEqual(r1["reservation"]["reservation_id"], r2["reservation"]["reservation_id"])
        ledger = bgm_kit.load_json_strict(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["reservations"]), 1)

    def test_seedable_dispersion_and_reproducibility(self) -> None:
        picks_a = [
            bgm_kit.pick_track(
                self.cat_path,
                self.dir / f"l_a_{i}.json",
                {"account_id": "ACC_S", "usage_context": "organic_direct_mix", "clean_mix_path": "clean.wav", "seed": 12345},
                now=self.now,
            )["reservation"]["track_id"]
            for i in range(5)
        ]
        self.assertEqual(len(set(picks_a)), 1, "Same seed must produce identical selection.")

        seen = {
            bgm_kit.pick_track(
                self.cat_path,
                self.dir / f"l_b_{s}.json",
                {"account_id": "ACC_S", "usage_context": "organic_direct_mix", "clean_mix_path": "clean.wav", "seed": s},
                now=self.now,
            )["reservation"]["track_id"]
            for s in range(40)
        }
        self.assertGreater(len(seen), 1, "Varying seeds must disperse picks across eligible pool.")

    def test_canonical_account_id_and_cooldown_and_168h_freshness(self) -> None:
        # Reserve under #007; retry under 7 and 007 -> must NOT reuse same track
        r1 = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "#007", "usage_context": "commercial_organic", "reserve": True, "commit": True, "cross_account_cooldown_hours": 0, "allow_short_cooldown_for_test": True},
            now=self.now,
        )
        r2 = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "7", "usage_context": "commercial_organic", "reserve": True, "cross_account_cooldown_hours": 0, "allow_short_cooldown_for_test": True},
            now=self.now,
        )
        self.assertNotEqual(r1["reservation"]["track_id"], r2["reservation"]["track_id"])
        with self.assertRaises(bgm_kit.BgmKitError) as ctx:
            bgm_kit.pick_track(
                self.cat_path,
                self.ledger_path,
                {"account_id": "007", "usage_context": "commercial_organic", "cross_account_cooldown_hours": 0, "allow_short_cooldown_for_test": True},
                now=self.now,
            )
        self.assertEqual(ctx.exception.code, "NO_ELIGIBLE_TRACK")

        # Tier 1 freshness > 168h rejected
        stale_now = self.now + dt.timedelta(hours=169)
        aud = bgm_kit.audit_catalog(_sample_catalog(self.now_iso), now=stale_now)
        self.assertTrue(any(f.get("code") == "STALE_TIER1_EXCEEDED_168H" for f in aud["findings"]))
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(self.cat_path, self.dir / "fresh.json", {"account_id": "ACC_F", "tier": 1}, now=stale_now)

    def test_atomic_batch_rollback(self) -> None:
        # Only 3 eligible non-holiday/non-quarantined/non-unknown tracks exist; requesting 4 must roll back all!
        reqs = [{"account_id": f"ACC_BAT_{i}", "usage_context": "organic_direct_mix", "clean_mix_path": "clean.wav"} for i in range(4)]
        with self.assertRaises(bgm_kit.BgmKitError) as ctx:
            bgm_kit.allocate_batch(self.cat_path, self.ledger_path, reqs, now=self.now, seed=99)
        self.assertEqual(ctx.exception.code, "NO_ELIGIBLE_TRACK")
        self.assertFalse(self.ledger_path.exists(), "Failed batch must not write partial ledger.")

    def test_r2_security_licensing_and_lifecycle_regressions(self) -> None:
        # 1. request_id idempotency rejects account/usage mismatch and released status; commit=True transitions reserved->committed
        r1 = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "ACC_M", "usage_context": "organic_direct_mix", "tier": 1, "clean_mix_path": "clean.wav", "reserve": True, "request_id": "rid_1"},
            now=self.now,
        )
        self.assertEqual(r1["reservation"]["status"], "reserved")
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_u:
            bgm_kit.pick_track(self.cat_path, self.ledger_path, {"account_id": "ACC_M", "usage_context": "spark_ads", "request_id": "rid_1"}, now=self.now)
        self.assertEqual(ctx_u.exception.code, "REQUEST_ID_CONFLICT")
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_a:
            bgm_kit.pick_track(self.cat_path, self.ledger_path, {"account_id": "ACC_OTHER", "usage_context": "organic_direct_mix", "request_id": "rid_1"}, now=self.now)
        self.assertEqual(ctx_a.exception.code, "REQUEST_ID_CONFLICT")
        # Invalid jump reserved -> published rejected
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_j:
            bgm_kit.transition_reservation(self.ledger_path, request_id="rid_1", target_status="published", now=self.now)
        self.assertEqual(ctx_j.exception.code, "INVALID_TRANSITION")
        # Idempotent commit upgrades reserved -> committed
        rc = bgm_kit.pick_track(
            self.cat_path,
            self.ledger_path,
            {"account_id": "ACC_M", "usage_context": "organic_direct_mix", "clean_mix_path": "clean.wav", "commit": True, "request_id": "rid_1"},
            now=self.now,
        )
        self.assertEqual(rc["reservation"]["status"], "committed")
        # Valid committed -> released; subsequent replay rejected
        rel = bgm_kit.transition_reservation(self.ledger_path, request_id="rid_1", target_status="released", now=self.now)
        self.assertEqual(rel["reservation"]["status"], "released")
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_rel:
            bgm_kit.pick_track(self.cat_path, self.ledger_path, {"account_id": "ACC_M", "usage_context": "organic_direct_mix", "request_id": "rid_1"}, now=self.now)
        self.assertEqual(ctx_rel.exception.code, "REQUEST_ID_RELEASED")

        # 2. Missing spark_ads_eligible hard-blocked for spark_ads / paid_ads
        cat_missing_elig = _sample_catalog(self.now_iso)
        t_comm = dict(cat_missing_elig["tracks"][1])
        t_comm.pop("spark_ads_eligible", None)
        p_miss = self.dir / "miss_elig.json"
        bgm_kit.write_json_atomic(p_miss, {"schema_version": "1.0.0", "freshness_window_hours": 168, "tracks": [t_comm]})
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(p_miss, self.dir / "l_miss.json", {"account_id": "ACC_X", "usage_context": "spark_ads"}, now=self.now)

        # 3. Missing clean_mix_path blocked for organic_trending under organic_direct_mix
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_cm:
            bgm_kit.pick_track(
                self.cat_path,
                self.dir / "l_cm.json",
                {"account_id": "ACC_CM", "usage_context": "organic_direct_mix", "tier": 1, "reserve": True},
                now=self.now,
            )
        self.assertEqual(ctx_cm.exception.code, "CLEAN_MIX_PATH_REQUIRED")

        # 4. Legacy ledger bgm_id / filename / reserved_at mapping + fail-closed missing timestamp
        leg_ledger = self.dir / "legacy_ledger.json"
        bgm_kit.write_json_atomic(
            leg_ledger,
            {
                "schema_version": "1.0.0",
                "cross_account_cooldown_hours": 336,
                "history_records": [{"account_id": "ACC_LEG", "bgm_id": "bgm_demo_comm_01", "status": "committed"}],
                "reservations": [{"account_id": "ACC_OTHER_LEG", "filename": "bgm_demo_comm_02.mp3", "status": "reserved"}],
            },
        )
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(self.cat_path, leg_ledger, {"account_id": "ACC_LEG", "usage_context": "commercial_organic"}, now=self.now)

        # 5. allocate-batch rejects reserve=false; dry_run writes nothing
        bat_ledger = self.dir / "bat_r2.json"
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_rf:
            bgm_kit.allocate_batch(self.cat_path, bat_ledger, [{"account_id": "ACC_B1", "reserve": False}], now=self.now)
        self.assertEqual(ctx_rf.exception.code, "INVALID_BATCH_ITEM")
        dry = bgm_kit.allocate_batch(
            self.cat_path,
            bat_ledger,
            [{"account_id": "ACC_B1", "usage_context": "commercial_organic"}],
            now=self.now,
            dry_run=True,
        )
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["new_allocations"], [])
        self.assertEqual(dry["reservations"], [])
        self.assertFalse(bat_ledger.exists())

        # 6. Freshness cap: catalog cannot inflate freshness_window_hours > 168h
        inflated = _sample_catalog(self.now_iso)
        inflated["freshness_window_hours"] = 336
        inf_path = self.dir / "inflated.json"
        bgm_kit.write_json_atomic(inf_path, inflated)
        aud_inf = bgm_kit.audit_catalog(inflated, now=self.now)
        self.assertFalse(aud_inf["ok"])
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(inf_path, self.dir / "l_inf.json", {"account_id": "ACC_INF", "tier": 1}, now=self.now + dt.timedelta(hours=200))

        # 7. Mono-copy blocked in audit-catalog and pick
        mc_cat = _sample_catalog(self.now_iso)
        mc_track = dict(mc_cat["tracks"][1])
        mc_track["qa_metrics"] = {**mc_track["qa_metrics"], "lr_correlation": 1.0}
        mc_path = self.dir / "mc.json"
        bgm_kit.write_json_atomic(mc_path, {"schema_version": "1.0.0", "freshness_window_hours": 168, "tracks": [mc_track]})
        self.assertFalse(bgm_kit.audit_catalog(bgm_kit.load_json_strict(mc_path.read_text("utf-8")), now=self.now)["ok"])
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(mc_path, self.dir / "l_mc.json", {"account_id": "ACC_MC", "usage_context": "spark_ads"}, now=self.now)

        # 8. Stale lock recovery TOCTOU: replacement live lock during pid_checker must NEVER be deleted
        target = self.dir / "race_lock.json"
        lock_p = target.with_name(f"{target.name}.lock")
        lock_p.write_text(json.dumps({"token": "old_tok", "pid": 999991, "hostname": socket.gethostname(), "created_at": "2026-12-20T00:00:00Z"}), encoding="utf-8")

        def _mutating_pid_checker(_pid: int) -> bool:
            # Simulate another worker replacing dead lock with a fresh live lock mid-check
            lock_p.unlink()
            lock_p.write_text(json.dumps({"token": "new_live_tok", "pid": os.getpid(), "hostname": socket.gethostname(), "created_at": self.now_iso}), encoding="utf-8")
            return False

        broke = bgm_kit._try_break_dead_lock(lock_p, stale_grace_sec=0.0, pid_checker=_mutating_pid_checker)
        self.assertFalse(broke)
        self.assertTrue(lock_p.exists())
        self.assertEqual(json.loads(lock_p.read_text("utf-8"))["token"], "new_live_tok")

    def test_r2_audio_qa_regressions(self) -> None:
        # 1. offset == duration rejected even when allow_loop=True
        p_short = self.dir / "one_sec.wav"
        _make_lofi_chords(p_short, dur=1.0)
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_eq:
            bgm_kit.validate_offset_and_duration(1.0, 1.0, 0.5, allow_loop=True)
        self.assertEqual(ctx_eq.exception.code, "OFFSET_OUT_OF_RANGE")
        # detect-hook honors offset_sec and rejects target_duration_sec > remaining (no silent shorten)
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_hk:
            bgm_kit.detect_hook_candidate(p_short, offset_sec=0.4, target_duration_sec=2.0)
        self.assertEqual(ctx_hk.exception.code, "OFFSET_OUT_OF_RANGE")

        # 2. 4x oversampled true peak catches inter-sample peak > -2.0 dBTP even when sample peak < -2.0 dBFS
        p_isp = self.dir / "isp.wav"
        sr = 44100
        n = sr // 2
        amp = 0.985  # continuous true peak ~ -0.13 dBTP; Nyquist/4 sample peak = 0.985*sin(pi/4) ~ -3.14 dBFS
        sig = [amp * math.sin(math.pi * 0.5 * i + math.pi * 0.25) for i in range(n)]
        sig_r = [amp * math.sin(math.pi * 0.5 * i + math.pi * 0.25 + 0.15) for i in range(n)]
        _write_wav_16bit(p_isp, [sig, sig_r], sr)
        r_isp = bgm_kit.analyze_audio_mix(p_isp, role="bgm_instrumental", stage="post_aac")
        self.assertLess(r_isp["peak_dbfs"], -2.0)
        self.assertGreater(r_isp["true_peak_dbtp"], -2.0)
        self.assertTrue(any("TRUE_PEAK_EXCEEDS_LIMIT" in b for b in r_isp["blockers"]))

        # 3. Stereo / silence / dead-channel hard gates
        p_sil = self.dir / "silence.wav"
        _write_wav_16bit(p_sil, [[0.0] * 4410, [0.0] * 4410], 44100)
        r_sil = bgm_kit.analyze_audio_mix(p_sil, role="bgm_instrumental")
        self.assertTrue(any("SILENT_AUDIO_BLOCK" in b for b in r_sil["blockers"]))

        p_dead = self.dir / "dead_r.wav"
        s_on = [0.25 * math.sin(2.0 * math.pi * 440.0 * i / 44100) for i in range(4410)]
        _write_wav_16bit(p_dead, [s_on, [0.0] * 4410], 44100)
        r_dead = bgm_kit.analyze_audio_mix(p_dead, role="bgm_instrumental")
        self.assertTrue(any("DEAD_CHANNEL_BLOCK" in b for b in r_dead["blockers"]))

        p_mono_bgm = self.dir / "mono_bgm.wav"
        _write_wav_16bit(p_mono_bgm, [s_on], 44100)
        r_mb = bgm_kit.analyze_audio_mix(p_mono_bgm, role="bgm_instrumental")
        self.assertTrue(any("MONO_CHANNEL_BLOCK" in b for b in r_mb["blockers"]))

        # 4. 16 kHz source WAV with 45ms 1kHz & 2.2kHz beeps resampled to locked 44100 Hz -> both caught; --sr 16000 rejected
        for freq in (1000.0, 2200.0):
            pb = self.dir / f"beep16k_{int(freq)}.wav"
            _make_beep_in_silence(pb, dur=2.0, beep_at=0.8, beep_ms=45.0, freq=freq, sr=16000)
            rb = bgm_kit.analyze_audio_mix(pb, role="sfx_bed")
            self.assertEqual(rb["analysis_sr"], 44100)
            self.assertTrue(rb["short_beep_detected"], f"Missed 45ms {freq}Hz beep from 16kHz source: {rb}")
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_sr:
            bgm_kit.analyze_audio_mix(p_short, role="bgm_instrumental", analysis_sr=16000)
        self.assertEqual(ctx_sr.exception.code, "INVALID_SAMPLE_RATE")

    def test_r3_final_hardening_regressions(self) -> None:
        # 1. request_id retry (incl. commit=True) blocks revoked spark_ads_eligible and missing clean_mix_path
        rev_cat = _sample_catalog(self.now_iso)
        rev_ledger = self.dir / "rev_ledger.json"
        rev_cat_path = self.dir / "rev_cat.json"
        bgm_kit.write_json_atomic(rev_cat_path, rev_cat)
        r_paid = bgm_kit.pick_track(
            rev_cat_path,
            rev_ledger,
            {"account_id": "ACC_REV", "usage_context": "spark_ads", "tier": 2, "reserve": True, "request_id": "rid_rev"},
            now=self.now,
        )
        self.assertEqual(r_paid["reservation"]["status"], "reserved")
        # Now revoke spark_ads_eligible in catalog
        rev_cat["tracks"][1]["spark_ads_eligible"] = False
        bgm_kit.write_json_atomic(rev_cat_path, rev_cat)
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_rv:
            bgm_kit.pick_track(
                rev_cat_path,
                rev_ledger,
                {"account_id": "ACC_REV", "usage_context": "spark_ads", "commit": True, "request_id": "rid_rev"},
                now=self.now,
            )
        self.assertEqual(ctx_rv.exception.code, "RESERVATION_ELIGIBILITY_REVOKED")

        # Old organic_trending reservation with clean_mix_path=None blocked on retry/commit
        old_org_ledger = self.dir / "old_org.json"
        bgm_kit.write_json_atomic(
            old_org_ledger,
            {
                "schema_version": "1.0.0",
                "cross_account_cooldown_hours": 336,
                "history_records": [],
                "reservations": [
                    {
                        "reservation_id": "res_old_org",
                        "request_id": "rid_old_org",
                        "account_id": "ACC_ORG",
                        "track_id": "bgm_demo_trend_01",
                        "status": "reserved",
                        "usage_context": "organic_direct_mix",
                        "clean_mix_path": None,
                        "created_at": self.now_iso,
                        "updated_at": self.now_iso,
                    }
                ],
            },
        )
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_ocm:
            bgm_kit.pick_track(
                self.cat_path,
                old_org_ledger,
                {"account_id": "ACC_ORG", "usage_context": "organic_direct_mix", "commit": True, "request_id": "rid_old_org"},
                now=self.now,
            )
        self.assertEqual(ctx_ocm.exception.code, "CLEAN_MIX_PATH_REQUIRED")

        # 2. Missing or non-standard license_class blocked on organic_direct_mix
        bad_lic_cat = _sample_catalog(self.now_iso)
        t_bl = dict(bad_lic_cat["tracks"][1])
        t_bl["license_class"] = "mystery_license"
        bl_path = self.dir / "bad_lic.json"
        bgm_kit.write_json_atomic(bl_path, {"schema_version": "1.0.0", "freshness_window_hours": 168, "tracks": [t_bl]})
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(bl_path, self.dir / "l_bl.json", {"account_id": "ACC_BL", "usage_context": "organic_direct_mix"}, now=self.now)

        # 3. Hard cooldown floor >= 336h by default (0 and 100 rejected)
        for bad_cd in (0, 100):
            with self.assertRaises(bgm_kit.BgmKitError) as ctx_cd:
                bgm_kit.pick_track(
                    self.cat_path,
                    self.dir / f"l_cd_{bad_cd}.json",
                    {"account_id": "ACC_CD", "usage_context": "commercial_organic", "cross_account_cooldown_hours": bad_cd},
                    now=self.now,
                )
            self.assertEqual(ctx_cd.exception.code, "INVALID_COOLDOWN")

        # 4. pure_tone_ratio >= 0.55 and short_beep_detected=True excluded on pick
        qa_cat = _sample_catalog(self.now_iso)
        t_pt = dict(qa_cat["tracks"][1])
        t_pt["track_id"] = "bgm_pt_bad"
        t_pt["qa_metrics"] = {**t_pt["qa_metrics"], "pure_tone_ratio": 0.62}
        t_bp = dict(qa_cat["tracks"][2])
        t_bp["track_id"] = "bgm_bp_bad"
        t_bp["qa_metrics"] = {**t_bp["qa_metrics"], "short_beep_detected": True}
        qa_path = self.dir / "qa_bad.json"
        bgm_kit.write_json_atomic(qa_path, {"schema_version": "1.0.0", "freshness_window_hours": 168, "tracks": [t_pt, t_bp]})
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(qa_path, self.dir / "l_qa1.json", {"account_id": "ACC_Q1", "usage_context": "spark_ads", "include_review_required": True}, now=self.now)
        with self.assertRaises(bgm_kit.BgmKitError):
            bgm_kit.pick_track(qa_path, self.dir / "l_qa2.json", {"account_id": "ACC_Q2", "usage_context": "organic_direct_mix"}, now=self.now)
        r_opt = bgm_kit.pick_track(qa_path, self.dir / "l_qa3.json", {"account_id": "ACC_Q3", "usage_context": "organic_direct_mix", "include_review_required": True}, now=self.now)
        self.assertIn(r_opt["reservation"]["track_id"], ("bgm_pt_bad", "bgm_bp_bad"))

        # 5. Lifecycle conflict check: mismatched reservation_id / request_id / account_id rejected
        lc_ledger = self.dir / "lc_ledger.json"
        p1 = bgm_kit.pick_track(
            self.cat_path,
            lc_ledger,
            {"account_id": "ACC_L1", "usage_context": "commercial_organic", "tier": 2, "reserve": True, "request_id": "lc_r1"},
            now=self.now,
        )
        p2 = bgm_kit.pick_track(
            self.cat_path,
            lc_ledger,
            {"account_id": "ACC_L2", "usage_context": "commercial_organic", "tier": 3, "reserve": True, "request_id": "lc_r2"},
            now=self.now,
        )
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_lc1:
            bgm_kit.transition_reservation(
                lc_ledger,
                reservation_id=p1["reservation"]["reservation_id"],
                request_id="lc_r2",
                target_status="released",
                now=self.now,
            )
        self.assertEqual(ctx_lc1.exception.code, "RESERVATION_ID_CONFLICT")
        with self.assertRaises(bgm_kit.BgmKitError) as ctx_lc2:
            bgm_kit.transition_reservation(
                lc_ledger,
                reservation_id=p2["reservation"]["reservation_id"],
                account_id="ACC_WRONG",
                target_status="released",
                now=self.now,
            )
        self.assertEqual(ctx_lc2.exception.code, "RESERVATION_ID_CONFLICT")

        # 6. Stale dead-PID .reaper does NOT deadlock stale lock recovery
        target = self.dir / "reaper_test.json"
        lock_p = target.with_name(f"{target.name}.lock")
        reaper_p = target.with_name(f"{target.name}.lock.reaper")
        lock_p.write_text(json.dumps({"token": "dead_main", "pid": 999991, "hostname": socket.gethostname(), "created_at": "2026-12-20T00:00:00Z"}), encoding="utf-8")
        reaper_p.write_text(json.dumps({"token": "dead_reaper", "pid": 999992, "hostname": socket.gethostname(), "created_at": "2026-12-20T00:00:00Z"}), encoding="utf-8")
        with bgm_kit.exclusive_file_lock(target, timeout_sec=1.0, poll_interval_sec=0.02, pid_checker=lambda _pid: False) as held:
            self.assertNotEqual(held["token"], "dead_main")
        self.assertFalse(lock_p.exists())
        self.assertFalse(reaper_p.exists())

        # 7. Native 48kHz true-peak computed BEFORE resampling to 44100 Hz
        p_48k = self.dir / "isp_48k.wav"
        sr48 = 48000
        n48 = sr48 // 2
        amp = 0.985
        sig_l = [amp * math.sin(math.pi * 0.5 * i + math.pi * 0.25) for i in range(n48)]
        sig_r = [amp * math.sin(math.pi * 0.5 * i + math.pi * 0.25 + 0.15) for i in range(n48)]
        _write_wav_16bit(p_48k, [sig_l, sig_r], sr48)
        r48 = bgm_kit.analyze_audio_mix(p_48k, role="bgm_instrumental", stage="post_aac")
        self.assertEqual(r48["native_sr"], 48000)
        self.assertEqual(r48["analysis_sr"], 44100)
        self.assertLess(r48["peak_dbfs"], -2.0)
        self.assertGreater(r48["true_peak_dbtp"], -2.0)
        self.assertTrue(any("TRUE_PEAK_EXCEEDS_LIMIT" in b for b in r48["blockers"]))

    def test_stale_lock_safety_and_fail_closed_permission_error(self) -> None:
        target = self.dir / "lock_target.json"
        lock_path = target.with_name(f"{target.name}.lock")
        stale_meta = {
            "token": "tok_other",
            "pid": 999999,
            "hostname": socket.gethostname(),
            "created_at": "2026-12-20T00:00:00Z",
        }
        lock_path.write_text(json.dumps(stale_meta), encoding="utf-8")

        # Mismatched token release MUST NOT delete lock
        self.assertFalse(bgm_kit.release_lock_if_token_matches(lock_path, "wrong_tok"))
        self.assertTrue(lock_path.exists())

        # Fail-closed: if pid_checker returns True (e.g. Windows ERROR_ACCESS_DENIED), lock MUST NOT be broken!
        with self.assertRaises(bgm_kit.BgmKitError) as ctx:
            with bgm_kit.exclusive_file_lock(target, timeout_sec=0.15, poll_interval_sec=0.02, pid_checker=lambda _pid: True):
                pass
        self.assertEqual(ctx.exception.code, "LOCK_TIMEOUT")
        self.assertTrue(lock_path.exists())

        # Provably dead PID on same host -> recovered cleanly and released on exit
        with bgm_kit.exclusive_file_lock(target, timeout_sec=1.0, poll_interval_sec=0.02, pid_checker=lambda _pid: False) as held:
            self.assertNotEqual(held["token"], "tok_other")
        self.assertFalse(lock_path.exists())

    def test_equal_length_pick_and_offset_out_of_range(self) -> None:
        # comm_01 duration=20.0 -> offset=0.0, target=20.0 passes
        r_ok = bgm_kit.pick_track(
            self.cat_path,
            self.dir / "eq_l.json",
            {"account_id": "ACC_EQ", "usage_context": "commercial_organic", "tier": 2, "offset_sec": 0.0, "target_duration_sec": 20.0},
            now=self.now,
        )
        self.assertEqual(r_ok["reservation"]["track_id"], "bgm_demo_comm_01")
        # offset=5.0, target=20.0 exceeds 20.0 -> OFFSET_OUT_OF_RANGE
        with self.assertRaises(bgm_kit.BgmKitError) as ctx:
            bgm_kit.pick_track(
                self.cat_path,
                self.dir / "oor_l.json",
                {"account_id": "ACC_OOR", "usage_context": "commercial_organic", "tier": 2, "offset_sec": 5.0, "target_duration_sec": 20.0},
                now=self.now,
            )
        self.assertEqual(ctx.exception.code, "OFFSET_OUT_OF_RANGE")


class TestRepoToolingAndDeterminism(unittest.TestCase):
    def test_zero_binaries_in_repo_code_dirs(self) -> None:
        forbidden_ext = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".mp4", ".mov", ".png", ".jpg", ".jpeg", ".webp"}
        for sub in (SKILL_DIR, REPO_ROOT / "evals", REPO_ROOT / "tools"):
            if not sub.exists():
                continue
            for p in sub.rglob("*"):
                if p.is_file():
                    self.assertNotIn(p.suffix.lower(), forbidden_ext, f"Binary asset forbidden: {p}")

    def test_cli_env_and_scaffold(self) -> None:
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(KIT_PATH), "env"], capture_output=True, text=True, check=True)
        info = json.loads(proc.stdout)
        self.assertTrue(info["ok"])
        self.assertEqual(info["defaults"]["analysis_sample_rate"], 44100)
        self.assertEqual(info["defaults"]["freshness_window_hours"], 168.0)

        with tempfile.TemporaryDirectory() as td:
            sc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(KIT_PATH), "scaffold", "--out-dir", td], capture_output=True, text=True, check=True)
            out = json.loads(sc.stdout)
            self.assertTrue(out["ok"])
            self.assertTrue((Path(td) / "bgm_catalog.json").exists())
            self.assertTrue((Path(td) / "bgm_ledger.json").exists())

    def test_validator_catches_process_leak_and_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_root = Path(td)
            sd = fake_root / "skill" / "ai-bgm-production"
            (sd / "assets" / "templates").mkdir(parents=True)
            (fake_root / "evals").mkdir(parents=True)
            tok = "Ne" + "on"
            (sd / "SKILL.md").write_text(
                f"---\nname: ai-bgm-production\ndescription: Demo BGM tool. Do NOT use for images.\nmetadata:\n  version: 0.1.0-beta\n---\nReview note mentioning {tok}.\n",
                encoding="utf-8",
            )
            bgm_kit.write_json_atomic(sd / "assets" / "templates" / "bgm_catalog.template.json", _sample_catalog())
            bgm_kit.write_json_atomic(
                sd / "assets" / "templates" / "bgm_allocation.template.json",
                {"schema_version": "1.0.0", "cross_account_cooldown_hours": 336, "history_records": [], "reservations": []},
            )
            bgm_kit.write_json_atomic(fake_root / "evals" / "evals.json", {"evals": []})
            bgm_kit.write_json_atomic(fake_root / "evals" / "trigger_suite.json", [])
            errs, _ = validate_skill.validate_repo(fake_root)
            self.assertTrue(any(tok in e for e in errs))
            self.assertTrue(any("evals.json" in e for e in errs))
            self.assertTrue(any("trigger_suite.json" in e for e in errs))

            # Overlap check (both mid-sentence sliding window and root README.md)
            sib = fake_root / "sib"
            sib.mkdir()
            shared = "This is a deliberately repeated long sentence exceeding eighty normalized characters for overlap verification"
            (sib / "ref.md").write_text("Intro text. " + shared + " trailing text.", encoding="utf-8")
            (fake_root / "README.md").write_text("Prefix. " + shared + " suffix.", encoding="utf-8")
            hits = validate_skill.check_text_overlap(sd, [sib], min_chars=80)
            self.assertTrue(any("README.md" in h for h in hits), f"Expected sliding overlap hit in README.md, got {hits}")

    def test_strict_repo_validation_and_double_build_determinism(self) -> None:
        if not STRICT_MODE:
            self.skipTest("Run with --strict to validate full repo + double-build determinism.")
        errors, warnings = validate_skill.validate_repo(REPO_ROOT)
        self.assertEqual(errors, [], f"validate_skill failed: {errors}")

        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            for td in (td1, td2):
                dst = Path(td)
                shutil.copytree(REPO_ROOT / "skill", dst / "skill")
                shutil.copytree(REPO_ROOT / "evals", dst / "evals")
                bl = REPO_ROOT / ".local-blocklist.txt"
                if bl.exists():
                    shutil.copy2(bl, dst / ".local-blocklist.txt")
                rc = build_release.build_release(dst, "0.1.0-beta")
                self.assertEqual(rc, 0, "build_release failed")

            z1 = Path(td1) / "dist" / "ai-bgm-production-v0.1.0-beta.zip"
            z2 = Path(td2) / "dist" / "ai-bgm-production-v0.1.0-beta.zip"
            s1 = Path(td1) / "dist" / "ai-bgm-production-v0.1.0-beta.skill"
            h_z1 = hashlib.sha256(z1.read_bytes()).hexdigest()
            h_z2 = hashlib.sha256(z2.read_bytes()).hexdigest()
            h_s1 = hashlib.sha256(s1.read_bytes()).hexdigest()
            self.assertEqual(h_z1, h_z2, "Double-build ZIP must be byte-identical!")
            self.assertEqual(h_z1, h_s1, ".skill must be byte-identical to .zip!")


STRICT_MODE = False


def main() -> int:
    global STRICT_MODE
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true", help="Run full repo validation and double-build determinism tests.")
    args, remaining = parser.parse_known_args()
    STRICT_MODE = args.strict
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
