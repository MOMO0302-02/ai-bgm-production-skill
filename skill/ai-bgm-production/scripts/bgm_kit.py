#!/usr/bin/env python3
"""Provider-agnostic BGM sourcing, anti-repeat ledger, hook finder, and audio QA CLI.

Zero mandatory third-party dependencies (Python 3.10+ stdlib).
Optional lazy accelerators: PyAV (`av`) + NumPy (`numpy`), with FFmpeg/FFprobe CLI fallback.
Built-in stdlib WAV reader supports 8/16/24/32-bit PCM and 32-bit IEEE float WAV files.
"""

from __future__ import annotations

import argparse
import cmath
import contextlib
import ctypes
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Iterator

# Locked analysis & policy constants
ANALYSIS_SAMPLE_RATE = 44100
FRESHNESS_WINDOW_HOURS = 168.0
DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS = 336.0
MONO_FOLD_WARN_DB = 3.0
MONO_FOLD_BLOCK_DB = 4.0
STEREO_MONO_COPY_WARN = 0.985
STEREO_MONO_COPY_FAIL = 0.9995
PURE_TONE_REVIEW_THRESHOLD = 0.55
SHORT_BEEP_MIN_MS = 25.0
SHORT_BEEP_MAX_MS = 250.0
LUFS_TARGET_MIN = -16.0
LUFS_TARGET_MAX = -14.0
TRUE_PEAK_MAX_DBTP = -2.0
DUCKING_INSTRUMENTAL_DB = [-6.0, -5.5]
DUCKING_VOCAL_CLASH_DB = [-10.0, -8.0]
DUCKING_WINDOW_MS = 20
DUCKING_ATTACK = 0.65
DUCKING_RELEASE = 0.14
VOCAL_POCKET_EQ_HZ = [300, 3000]

SCHEMA_VERSION = "1.0.0"

LICENSE_CLASSES = ("commercial_cleared", "organic_trending", "license_unknown")
USAGE_CONTEXTS = ("organic_direct_mix", "commercial_organic", "spark_ads", "paid_ads")
TRACK_ROLES = ("bgm_instrumental", "bgm_with_vocals", "ambient_bed", "sfx_bed", "hero_hook")
TRACK_STATUSES = ("active", "quarantined", "review_required", "excluded_holiday", "expired")
RESERVATION_STATUSES = ("reserved", "committed", "published", "released")

# Windows kernel32 constants for fail-closed PID liveness checks
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_PARAMETER = 87


class BgmKitError(RuntimeError):
    """Structured error carrying a machine-readable code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "error_code": self.code, "message": self.message}
        if self.details:
            out["details"] = self.details
        return out


# ---------------------------------------------------------------------------
# Strict JSON & Time Helpers
# ---------------------------------------------------------------------------


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant not allowed: {token!r}")


def _check_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        obj[key] = val
    return obj


def load_json_strict(text: str) -> Any:
    return json.loads(
        text,
        parse_constant=_reject_json_constant,
        object_pairs_hook=_check_duplicate_keys,
    )


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def parse_tz_timestamp(raw: str | None, *, field_name: str = "timestamp") -> dt.datetime:
    if not raw or not isinstance(raw, str):
        raise BgmKitError("INVALID_TIMESTAMP", f"Missing or invalid {field_name}: {raw!r}")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise BgmKitError("INVALID_TIMESTAMP", f"Cannot parse ISO-8601 {field_name}: {raw!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BgmKitError(
            "NAIVE_TIMESTAMP",
            f"{field_name} must be timezone-aware ISO-8601 (got {raw!r}).",
        )
    return parsed.astimezone(dt.timezone.utc)


def utc_now(now_override: str | None = None) -> dt.datetime:
    if now_override:
        return parse_tz_timestamp(now_override, field_name="now")
    return dt.datetime.now(dt.timezone.utc)


def format_utc(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonicalize_account_id(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise BgmKitError("INVALID_ACCOUNT_ID", f"Account ID must be non-empty string, got {raw!r}")
    cleaned = raw.strip()
    if cleaned.startswith("#"):
        cleaned = cleaned[1:].strip()
    if cleaned.isdigit():
        return f"{int(cleaned):03d}"
    return re.sub(r"\s+", "_", cleaned).upper()


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Fail-Closed Atomic Exclusive Lock (temp + fsync + os.link)
# ---------------------------------------------------------------------------


def check_pid_alive(pid: int) -> bool:
    """Return True if process is alive OR liveness cannot be proven (fail-closed)."""
    if not isinstance(pid, int) or pid <= 0:
        return True  # Invalid PID -> fail-closed
    if os.name == "nt":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                err = ctypes.get_last_error()
                if err == _ERROR_INVALID_PARAMETER:
                    return False  # Provably no such PID
                if err == _ERROR_ACCESS_DENIED:
                    return True  # Permission error -> FAIL-CLOSED (alive)
                return True  # Unknown error -> FAIL-CLOSED
            try:
                exit_code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return True  # Cannot read exit code -> fail-closed
                return int(exit_code.value) == _STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True  # Fail-closed on unexpected error
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # Fail-closed on permission error
        except OSError:
            return True


def _read_lock_metadata(lock_path: Path) -> dict[str, Any] | None:
    try:
        data = load_json_strict(lock_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _try_reclaim_stale_reaper(reaper_path: Path, *, pid_checker: Any, reaper_stale_sec: float = 30.0) -> bool:
    """Reclaim a dead-PID or expired .reaper lock safely without touching a live reaper."""
    meta = _read_lock_metadata(reaper_path)
    if not meta:
        try:
            age = time.time() - reaper_path.stat().st_mtime
        except OSError:
            return False
        if age < reaper_stale_sec:
            return False
        tb = reaper_path.with_name(f"{reaper_path.name}.stale.{uuid.uuid4().hex}")
        try:
            os.rename(reaper_path, tb)
            tb.unlink()
            return True
        except OSError:
            return False
    r_host = str(meta.get("hostname", ""))
    r_pid = meta.get("pid")
    r_tok = str(meta.get("token", ""))
    if r_host != socket.gethostname() or not isinstance(r_pid, int) or isinstance(r_pid, bool) or not r_tok:
        return False
    if pid_checker(r_pid):
        return False  # Reaper PID is alive or permission-denied (fail-closed)
    try:
        st_before = reaper_path.stat()
    except OSError:
        return False
    meta_check = _read_lock_metadata(reaper_path)
    if not meta_check or meta_check.get("token") != r_tok or meta_check.get("pid") != r_pid:
        return False
    tb = reaper_path.with_name(f"{reaper_path.name}.stale.{uuid.uuid4().hex}")
    try:
        os.rename(reaper_path, tb)
    except OSError:
        return False
    try:
        tb_st = tb.stat()
        tb_meta = _read_lock_metadata(tb)
    except OSError:
        return False
    if tb_st.st_ino != st_before.st_ino or not tb_meta or tb_meta.get("token") != r_tok:
        with contextlib.suppress(FileExistsError, OSError):
            os.link(tb, reaper_path)
            tb.unlink()
        return False
    with contextlib.suppress(OSError):
        tb.unlink()
    return True


def _try_break_dead_lock(
    lock_path: Path,
    *,
    stale_grace_sec: float,
    pid_checker: Any,
    reaper_stale_sec: float = 30.0,
) -> bool:
    """Safely remove a lock ONLY when same host AND PID is provably dead AND identity unchanged.

    Uses a short-lived serialized reaper lock (with stale-reaper recovery) + post-PID-check
    inode/token verification + atomic tombstone rename with no-overwrite os.link restore on
    mismatch (never deletes a newly replaced live lock!).
    """
    try:
        st_before = lock_path.stat()
    except OSError:
        return False
    meta = _read_lock_metadata(lock_path)
    if not meta:
        return False
    lock_host = str(meta.get("hostname", ""))
    lock_token = str(meta.get("token", ""))
    lock_pid = meta.get("pid")
    if not lock_token or lock_host != socket.gethostname():
        return False
    if not isinstance(lock_pid, int) or isinstance(lock_pid, bool):
        return False
    # Check PID liveness FIRST so a slow or mocked PID check cannot race right before removal.
    if pid_checker(lock_pid):
        return False  # Alive or permission-denied (fail-closed)
    created_raw = meta.get("created_at")
    if stale_grace_sec > 0 and isinstance(created_raw, str):
        try:
            age = (dt.datetime.now(dt.timezone.utc) - parse_tz_timestamp(created_raw)).total_seconds()
            if age < stale_grace_sec:
                return False
        except BgmKitError:
            return False

    # Serialize stale-lock recovery with a short-lived reaper lock (reclaiming dead reapers).
    reaper_path = lock_path.with_name(f"{lock_path.name}.reaper")
    reaper_token = uuid.uuid4().hex
    reaper_payload = json.dumps(
        {
            "token": reaper_token,
            "pid": os.getpid(),
            "hostname": socket.gethostname(),
            "created_at": format_utc(dt.datetime.now(dt.timezone.utc)),
        }
    ).encode("utf-8")
    reaper_acquired = False
    reaper_ino: int | None = None
    for _attempt in range(2):
        fd, tmp_name = tempfile.mkstemp(prefix=f".{reaper_path.name}.", suffix=".tmp", dir=str(lock_path.parent))
        reaper_tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(reaper_payload)
                f.flush()
                os.fsync(f.fileno())
            reaper_ino = reaper_tmp.stat().st_ino
            try:
                os.link(reaper_tmp, reaper_path)
                reaper_acquired = True
                break
            except FileExistsError:
                pass
        except OSError:
            return False
        finally:
            with contextlib.suppress(OSError):
                reaper_tmp.unlink()
        if not _try_reclaim_stale_reaper(reaper_path, pid_checker=pid_checker, reaper_stale_sec=reaper_stale_sec):
            return False

    if not reaper_acquired:
        return False

    try:
        try:
            st_check = lock_path.stat()
        except OSError:
            return False
        meta_check = _read_lock_metadata(lock_path)
        if (
            st_check.st_ino != st_before.st_ino
            or not meta_check
            or meta_check.get("token") != lock_token
            or meta_check.get("pid") != lock_pid
            or meta_check.get("hostname") != lock_host
        ):
            return False

        # Move aside to unique tombstone and verify identity again before deleting.
        tombstone = lock_path.with_name(f"{lock_path.name}.stale.{uuid.uuid4().hex}")
        try:
            os.rename(lock_path, tombstone)
        except OSError:
            return False
        try:
            tb_st = tombstone.stat()
            tb_meta = _read_lock_metadata(tombstone)
        except OSError:
            return False
        if tb_st.st_ino != st_before.st_ino or not tb_meta or tb_meta.get("token") != lock_token:
            # Identity changed concurrently: restore atomically WITHOUT overwriting any newer lock.
            with contextlib.suppress(FileExistsError, OSError):
                os.link(tombstone, lock_path)
                tombstone.unlink()
            return False
        with contextlib.suppress(OSError):
            tombstone.unlink()
        return True
    finally:
        if reaper_acquired:
            release_lock_if_token_matches(reaper_path, reaper_token, expected_ino=reaper_ino)


@contextlib.contextmanager
def exclusive_file_lock(
    target_path: Path,
    *,
    timeout_sec: float = 10.0,
    poll_interval_sec: float = 0.03,
    stale_grace_sec: float = 0.0,
    pid_checker: Any = check_pid_alive,
) -> Iterator[dict[str, Any]]:
    """Acquire an atomic exclusive lock using temp + fsync + os.link with token-checked release."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target_path.with_name(f"{target_path.name}.lock")
    token = uuid.uuid4().hex
    payload = {
        "token": token,
        "pid": os.getpid(),
        "hostname": socket.gethostname(),
        "created_at": format_utc(dt.datetime.now(dt.timezone.utc)),
    }
    encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    deadline = time.monotonic() + timeout_sec
    acquired = False
    owned_ino: int | None = None

    try:
        while not acquired:
            fd, tmp_name = tempfile.mkstemp(prefix=f".{lock_path.name}.", suffix=".tmp", dir=str(lock_path.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(encoded)
                    f.flush()
                    os.fsync(f.fileno())
                candidate_ino = tmp_path.stat().st_ino
                try:
                    os.link(tmp_path, lock_path)
                    acquired = True
                    owned_ino = candidate_ino
                except FileExistsError:
                    pass
            finally:
                with contextlib.suppress(OSError):
                    tmp_path.unlink()

            if acquired:
                break

            if _try_break_dead_lock(lock_path, stale_grace_sec=stale_grace_sec, pid_checker=pid_checker):
                continue

            if time.monotonic() >= deadline:
                raise BgmKitError(
                    "LOCK_TIMEOUT",
                    f"Timed out acquiring lock {lock_path.name} after {timeout_sec:.2f}s.",
                    {"lock_path": str(lock_path)},
                )
            time.sleep(poll_interval_sec)

        yield payload
    finally:
        if acquired:
            release_lock_if_token_matches(lock_path, token, expected_ino=owned_ino)


def release_lock_if_token_matches(
    lock_path: Path,
    expected_token: str,
    *,
    expected_ino: int | None = None,
) -> bool:
    """Release lock ONLY if its stored token (and optional inode) matches expected values."""
    try:
        if expected_ino is not None and lock_path.stat().st_ino != expected_ino:
            return False
    except OSError:
        return False
    meta = _read_lock_metadata(lock_path)
    if not meta or meta.get("token") != expected_token:
        return False
    try:
        if expected_ino is not None and lock_path.stat().st_ino != expected_ino:
            return False
        lock_path.unlink()
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Environment Probe
# ---------------------------------------------------------------------------


def probe_env() -> dict[str, Any]:
    return {
        "ok": True,
        "python_version": sys.version.split()[0],
        "platform": sys.platform,
        "optional_deps": {
            "av": importlib.util.find_spec("av") is not None,
            "numpy": importlib.util.find_spec("numpy") is not None,
            "ffmpeg": shutil.which("ffmpeg") is not None,
            "ffprobe": shutil.which("ffprobe") is not None,
        },
        "defaults": {
            "analysis_sample_rate": ANALYSIS_SAMPLE_RATE,
            "freshness_window_hours": FRESHNESS_WINDOW_HOURS,
            "cross_account_cooldown_hours": DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS,
            "mono_fold_warn_db": MONO_FOLD_WARN_DB,
            "mono_fold_block_db": MONO_FOLD_BLOCK_DB,
            "stereo_mono_copy_warn": STEREO_MONO_COPY_WARN,
            "stereo_mono_copy_fail": STEREO_MONO_COPY_FAIL,
            "pure_tone_review_threshold": PURE_TONE_REVIEW_THRESHOLD,
            "short_beep_window_ms": [SHORT_BEEP_MIN_MS, SHORT_BEEP_MAX_MS],
            "lufs_target": [LUFS_TARGET_MIN, LUFS_TARGET_MAX],
            "true_peak_max_dbtp": TRUE_PEAK_MAX_DBTP,
            "ducking_instrumental_db": DUCKING_INSTRUMENTAL_DB,
            "ducking_vocal_clash_db": DUCKING_VOCAL_CLASH_DB,
            "vocal_pocket_eq_hz": VOCAL_POCKET_EQ_HZ,
        },
        "supported_decoders": ["wav_stdlib", "pyav_optional", "ffmpeg_pipe_optional"],
    }


# ---------------------------------------------------------------------------
# Catalog Auditing & Validation
# ---------------------------------------------------------------------------


def validate_offset_and_duration(
    track_duration_sec: float | None,
    offset_sec: float,
    target_duration_sec: float | None,
    *,
    allow_loop: bool = False,
) -> None:
    if offset_sec < 0:
        raise BgmKitError(
            "OFFSET_OUT_OF_RANGE",
            f"offset_sec must be >= 0 (got {offset_sec}).",
            {"offset_sec": offset_sec, "track_duration_sec": track_duration_sec},
        )
    if target_duration_sec is not None and target_duration_sec <= 0:
        raise BgmKitError(
            "OFFSET_OUT_OF_RANGE",
            f"target_duration_sec must be > 0 (got {target_duration_sec}).",
            {"target_duration_sec": target_duration_sec},
        )
    if track_duration_sec is None or track_duration_sec <= 0:
        return
    if offset_sec >= track_duration_sec - 1e-9:
        raise BgmKitError(
            "OFFSET_OUT_OF_RANGE",
            f"offset_sec ({offset_sec:.3f}s) must be strictly less than track duration ({track_duration_sec:.3f}s).",
            {"offset_sec": offset_sec, "track_duration_sec": track_duration_sec},
        )
    if target_duration_sec is not None and not allow_loop:
        if offset_sec + target_duration_sec > track_duration_sec + 1e-6:
            raise BgmKitError(
                "OFFSET_OUT_OF_RANGE",
                (
                    f"Requested segment [{offset_sec:.3f}s, {offset_sec + target_duration_sec:.3f}s] "
                    f"exceeds track duration ({track_duration_sec:.3f}s); pass allow_loop=True to loop explicitly."
                ),
                {
                    "offset_sec": offset_sec,
                    "target_duration_sec": target_duration_sec,
                    "track_duration_sec": track_duration_sec,
                },
            )


def _is_track_fresh(track: dict[str, Any], now: dt.datetime, freshness_hours: float) -> tuple[bool, float | None, str | None]:
    collected_raw = track.get("collected_at")
    if not collected_raw:
        return False, None, "MISSING_COLLECTED_AT"
    try:
        collected_dt = parse_tz_timestamp(str(collected_raw), field_name="collected_at")
    except BgmKitError as exc:
        return False, None, exc.code
    age_hours = (now - collected_dt).total_seconds() / 3600.0
    if age_hours < -0.5:
        return False, round(age_hours, 2), "FUTURE_TIMESTAMP"
    if track.get("tier") == 1 and age_hours > freshness_hours:
        return False, round(age_hours, 2), "STALE_TIER1_EXCEEDED_168H"
    return True, round(age_hours, 2), None


def audit_catalog(
    catalog: dict[str, Any],
    *,
    now: dt.datetime | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    ref_now = now or utc_now()
    errors: list[str] = []
    warnings: list[str] = []
    findings: list[dict[str, Any]] = []

    if not isinstance(catalog, dict):
        return {"ok": False, "errors": ["Catalog root must be a JSON object."], "warnings": [], "summary": {}}

    freshness_hours = catalog.get("freshness_window_hours", FRESHNESS_WINDOW_HOURS)
    if not isinstance(freshness_hours, (int, float)) or isinstance(freshness_hours, bool) or freshness_hours <= 0:
        errors.append(f"Invalid freshness_window_hours: {freshness_hours!r}")
        freshness_hours = FRESHNESS_WINDOW_HOURS
    elif float(freshness_hours) > FRESHNESS_WINDOW_HOURS + 1e-6:
        errors.append(
            f"freshness_window_hours={freshness_hours}h exceeds hard cap {FRESHNESS_WINDOW_HOURS}h (7d)."
        )
        freshness_hours = FRESHNESS_WINDOW_HOURS
    elif float(freshness_hours) < FRESHNESS_WINDOW_HOURS - 1e-6:
        warnings.append(
            f"freshness_window_hours is {freshness_hours}h (stricter than standard {FRESHNESS_WINDOW_HOURS}h / 7d)."
        )

    tracks = catalog.get("tracks")
    if not isinstance(tracks, list):
        errors.append("Catalog 'tracks' must be a list.")
        return {"ok": False, "errors": errors, "warnings": warnings, "summary": {}}

    seen_ids: set[str] = set()
    sha_map: dict[str, list[str]] = {}
    family_map: dict[str, list[str]] = {}
    counts = {
        "total": len(tracks),
        "eligible_active": 0,
        "quarantined": 0,
        "review_required": 0,
        "excluded_holiday": 0,
        "expired": 0,
        "by_tier": {},
        "by_license_class": {},
    }

    for idx, tr in enumerate(tracks):
        if not isinstance(tr, dict):
            errors.append(f"tracks[{idx}] must be an object.")
            continue
        tid = str(tr.get("track_id", "")).strip()
        if not tid:
            errors.append(f"tracks[{idx}] missing track_id.")
            continue
        if tid in seen_ids:
            errors.append(f"Duplicate track_id: {tid!r}")
        seen_ids.add(tid)

        tier = tr.get("tier")
        if tier not in (1, 2, 3):
            errors.append(f"{tid}: invalid tier {tier!r} (expected 1, 2, or 3).")
        else:
            counts["by_tier"][str(tier)] = counts["by_tier"].get(str(tier), 0) + 1

        lic = tr.get("license_class")
        if lic not in LICENSE_CLASSES:
            errors.append(f"{tid}: invalid license_class {lic!r}.")
        else:
            counts["by_license_class"][lic] = counts["by_license_class"].get(lic, 0) + 1

        if lic == "license_unknown":
            warnings.append(f"{tid}: license_unknown — blocked from commercial_cleared/paid_ads.")
            if tr.get("spark_ads_eligible") is True:
                errors.append(f"{tid}: license_unknown cannot have spark_ads_eligible=true.")

        if lic == "organic_trending" and tr.get("spark_ads_eligible") is True:
            errors.append(f"{tid}: organic_trending cannot have spark_ads_eligible=true.")

        role = tr.get("role")
        if role not in TRACK_ROLES:
            errors.append(f"{tid}: invalid role {role!r} (must be explicit, never inferred from filename digits).")

        status = tr.get("status", "active")
        if status not in TRACK_STATUSES:
            errors.append(f"{tid}: invalid status {status!r}.")

        dur = tr.get("duration_sec")
        if not isinstance(dur, (int, float)) or isinstance(dur, bool) or dur <= 0:
            errors.append(f"{tid}: invalid duration_sec {dur!r}.")

        sha = str(tr.get("sha256", "")).strip().lower()
        if sha:
            sha_map.setdefault(sha, []).append(tid)
        fam = str(tr.get("reuse_family_id") or "").strip()
        if fam:
            family_map.setdefault(fam, []).append(tid)

        fresh, age_h, fresh_err = _is_track_fresh(tr, ref_now, float(freshness_hours))
        if not fresh:
            if fresh_err == "STALE_TIER1_EXCEEDED_168H":
                warnings.append(f"{tid}: Tier 1 track is stale ({age_h}h > {freshness_hours}h).")
                findings.append({"track_id": tid, "code": fresh_err, "age_hours": age_h})
            elif fresh_err in ("MISSING_COLLECTED_AT", "NAIVE_TIMESTAMP", "INVALID_TIMESTAMP", "FUTURE_TIMESTAMP"):
                errors.append(f"{tid}: timestamp issue ({fresh_err}).")

        qa = tr.get("qa_metrics") if isinstance(tr.get("qa_metrics"), dict) else {}
        lr_corr_val = qa.get("lr_correlation")
        if isinstance(lr_corr_val, (int, float)) and not isinstance(lr_corr_val, bool):
            if lr_corr_val > STEREO_MONO_COPY_FAIL and status == "active":
                errors.append(
                    f"{tid}: lr_correlation={lr_corr_val:.4f} > {STEREO_MONO_COPY_FAIL} (mono copy) must be quarantined."
                )
            elif lr_corr_val > STEREO_MONO_COPY_WARN:
                warnings.append(f"{tid}: lr_correlation={lr_corr_val:.4f} > {STEREO_MONO_COPY_WARN} (near mono copy).")
        fold_loss = qa.get("mono_fold_loss_db")
        if isinstance(fold_loss, (int, float)) and not isinstance(fold_loss, bool):
            if fold_loss > MONO_FOLD_BLOCK_DB and status == "active":
                errors.append(f"{tid}: mono_fold_loss_db={fold_loss:.2f} > {MONO_FOLD_BLOCK_DB} dB must be quarantined.")
            elif fold_loss > MONO_FOLD_WARN_DB:
                warnings.append(f"{tid}: mono_fold_loss_db={fold_loss:.2f} > {MONO_FOLD_WARN_DB} dB (review).")
        pt_ratio = qa.get("pure_tone_ratio")
        if isinstance(pt_ratio, (int, float)) and not isinstance(pt_ratio, bool) and pt_ratio >= PURE_TONE_REVIEW_THRESHOLD:
            if status == "active":
                warnings.append(f"{tid}: pure_tone_ratio={pt_ratio:.3f} >= {PURE_TONE_REVIEW_THRESHOLD} — flag review_required.")
                findings.append({"track_id": tid, "code": "PURE_TONE_REVIEW_REQUIRED", "pure_tone_ratio": pt_ratio})
        if qa.get("short_beep_detected") is True and status == "active":
            warnings.append(f"{tid}: short_beep_detected=true — flag review_required.")

        if tr.get("is_holiday") is True or status == "excluded_holiday":
            counts["excluded_holiday"] += 1
        elif status == "quarantined":
            counts["quarantined"] += 1
        elif status == "review_required":
            counts["review_required"] += 1
        elif status == "expired" or (tier == 1 and not fresh):
            counts["expired"] += 1
        else:
            counts["eligible_active"] += 1

    dupe_shas = {k: v for k, v in sha_map.items() if len(v) > 1}
    if dupe_shas:
        for sha, tids in sorted(dupe_shas.items()):
            warnings.append(f"Duplicate audio sha256 {sha[:12]}... shared by {tids}")
            findings.append({"code": "DUPLICATE_SHA256", "sha256": sha, "track_ids": tids})

    shared_families = {k: v for k, v in family_map.items() if len(v) > 1}
    if shared_families:
        findings.append({"code": "ADVISORY_REUSE_FAMILIES", "families": shared_families})

    ok = len(errors) == 0 and (not strict or len(warnings) == 0)
    return {
        "ok": ok,
        "errors": errors,
        "warnings": warnings,
        "summary": counts,
        "duplicate_sha256_groups": dupe_shas,
        "advisory_reuse_families": shared_families,
        "findings": findings,
        "freshness_window_hours": freshness_hours,
        "checked_at": format_utc(ref_now),
    }


# ---------------------------------------------------------------------------
# Ledger Schema, Anti-Repeat Filtering & Seedable Allocation
# ---------------------------------------------------------------------------


def _ensure_ledger_shape(ledger: dict[str, Any] | None) -> dict[str, Any]:
    if ledger is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "cross_account_cooldown_hours": DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS,
            "history_records": [],
            "reservations": [],
        }
    if not isinstance(ledger, dict):
        raise BgmKitError("INVALID_LEDGER", "Ledger root must be a JSON object.")
    ledger.setdefault("schema_version", SCHEMA_VERSION)
    ledger.setdefault("cross_account_cooldown_hours", DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS)
    if not isinstance(ledger.get("history_records"), list):
        ledger["history_records"] = []
    if not isinstance(ledger.get("reservations"), list):
        ledger["reservations"] = []
    return ledger


def _find_existing_reservation(ledger: dict[str, Any], request_id: str | None) -> dict[str, Any] | None:
    if not request_id:
        return None
    for row in ledger.get("reservations", []):
        if isinstance(row, dict) and row.get("request_id") == request_id:
            return row
    return None


def _usage_allows_track(usage_context: str, track: dict[str, Any]) -> tuple[bool, str | None]:
    if usage_context not in USAGE_CONTEXTS:
        raise BgmKitError("INVALID_USAGE_CONTEXT", f"Unknown usage_context: {usage_context!r}")
    lic = track.get("license_class")
    if lic not in ("commercial_cleared", "organic_trending"):
        return False, f"BLOCKED_BY_LICENSE:{lic!r}_NOT_ALLOWED"
    if usage_context in ("spark_ads", "paid_ads"):
        if lic != "commercial_cleared":
            return False, f"BLOCKED_BY_LICENSE:{lic}_NOT_ALLOWED_FOR_{usage_context.upper()}"
        if track.get("spark_ads_eligible") is not True:
            return False, "BLOCKED_NOT_SPARK_ADS_ELIGIBLE"
        return True, None
    if usage_context == "commercial_organic":
        if lic != "commercial_cleared":
            return False, f"BLOCKED_BY_LICENSE:{lic}_NOT_ALLOWED_FOR_COMMERCIAL_ORGANIC"
        return True, None
    # organic_direct_mix: permits explicit commercial_cleared AND organic_trending (with risk metadata)
    return True, None


def _build_exclusion_sets(
    ledger: dict[str, Any],
    account_id: str,
    now: dt.datetime,
    cooldown_hours: float,
    pending_records: list[dict[str, Any]] | None = None,
) -> tuple[set[str], set[str], set[str], set[str], set[str], set[str]]:
    """Return (acct_ids, acct_shas, acct_fams, cool_ids, cool_shas, cool_fams)."""
    canon_acct = canonicalize_account_id(account_id)
    acct_ids: set[str] = set()
    acct_shas: set[str] = set()
    acct_fams: set[str] = set()
    cool_ids: set[str] = set()
    cool_shas: set[str] = set()
    cool_fams: set[str] = set()

    combined: list[dict[str, Any]] = []
    for src in (ledger.get("history_records", []), ledger.get("reservations", []), pending_records or []):
        for row in src:
            if isinstance(row, dict):
                combined.append(row)

    for row in combined:
        status = str(row.get("status", "committed")).lower()
        if status == "released":
            continue
        raw_acct = row.get("account_id")
        row_acct = canonicalize_account_id(str(raw_acct)) if raw_acct else ""
        # Legacy compatibility: map track_id, bgm_id, filename, and filename stem.
        id_tokens: list[str] = []
        for field in ("track_id", "bgm_id", "filename"):
            val = str(row.get(field) or "").strip()
            if val:
                id_tokens.append(val)
                stem = Path(val).stem
                if stem and stem != val:
                    id_tokens.append(stem)
        sha = str(row.get("sha256", "")).strip().lower()
        fam = str(row.get("reuse_family_id") or "").strip()

        # Same account: permanent no-repeat (no blind 72h expiry of committed/published/reserved)
        if row_acct == canon_acct:
            acct_ids.update(id_tokens)
            if sha:
                acct_shas.add(sha)
            if fam:
                acct_fams.add(fam)
            continue

        # Cross-account cooldown (fail-closed on missing/invalid timestamps for active rows)
        ts_raw = row.get("updated_at") or row.get("created_at") or row.get("used_at") or row.get("reserved_at")
        if not ts_raw:
            in_cooldown = True
        else:
            try:
                ts = parse_tz_timestamp(str(ts_raw), field_name="ledger_timestamp")
                age_hours = (now - ts).total_seconds() / 3600.0
                in_cooldown = age_hours < cooldown_hours
            except BgmKitError:
                in_cooldown = True

        if in_cooldown:
            cool_ids.update(id_tokens)
            if sha:
                cool_shas.add(sha)
            if fam:
                cool_fams.add(fam)

    return acct_ids, acct_shas, acct_fams, cool_ids, cool_shas, cool_fams


_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "reserved": {"committed", "released"},
    "committed": {"published", "released"},
    "published": set(),
    "released": set(),
}


def _apply_transition_locked(
    ledger: dict[str, Any],
    *,
    reservation_id: str | None = None,
    request_id: str | None = None,
    account_id: str | None = None,
    target_status: str,
    now: dt.datetime,
) -> dict[str, Any]:
    if target_status not in ("committed", "published", "released"):
        raise BgmKitError("INVALID_STATUS", f"Invalid target_status: {target_status!r}")
    if not reservation_id and not request_id:
        raise BgmKitError("INVALID_REQUEST", "Provide reservation_id or request_id for transition.")
    by_res: dict[str, Any] | None = None
    by_req: dict[str, Any] | None = None
    for row in ledger.get("reservations", []):
        if not isinstance(row, dict):
            continue
        if reservation_id and row.get("reservation_id") == reservation_id:
            by_res = row
        if request_id and row.get("request_id") == request_id:
            by_req = row
    if reservation_id and request_id:
        if by_res is None or by_req is None or by_res is not by_req:
            raise BgmKitError(
                "RESERVATION_ID_CONFLICT",
                f"reservation_id={reservation_id!r} and request_id={request_id!r} do not match the same record.",
            )
        target_row = by_res
    else:
        target_row = by_res if reservation_id else by_req
    if target_row is None:
        raise BgmKitError(
            "RESERVATION_NOT_FOUND",
            f"Reservation not found (reservation_id={reservation_id!r}, request_id={request_id!r}).",
        )
    if account_id is not None:
        want_acct = canonicalize_account_id(account_id)
        have_acct = canonicalize_account_id(str(target_row.get("account_id", "")))
        if want_acct != have_acct:
            raise BgmKitError(
                "RESERVATION_ID_CONFLICT",
                f"account_id={want_acct!r} does not match reservation account {have_acct!r}.",
            )
    cur_status = str(target_row.get("status", "reserved")).lower()
    if cur_status == target_status:
        return dict(target_row)
    allowed = _ALLOWED_TRANSITIONS.get(cur_status, set())
    if target_status not in allowed:
        raise BgmKitError(
            "INVALID_TRANSITION",
            f"Cannot transition reservation {target_row.get('reservation_id')} from {cur_status!r} to {target_status!r}.",
        )
    now_str = format_utc(now)
    target_row["status"] = target_status
    target_row["updated_at"] = now_str
    res_id = target_row.get("reservation_id")
    hist_match = next(
        (h for h in ledger["history_records"] if isinstance(h, dict) and h.get("reservation_id") == res_id),
        None,
    )
    if hist_match is not None:
        hist_match["status"] = target_status
        hist_match["updated_at"] = now_str
    elif target_status in ("committed", "published"):
        ledger["history_records"].append(dict(target_row))
    return dict(target_row)


def _select_candidate_locked(
    catalog: dict[str, Any],
    ledger: dict[str, Any],
    req: dict[str, Any],
    *,
    now: dt.datetime,
    pending_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_account = req.get("account_id")
    if not raw_account:
        raise BgmKitError("INVALID_REQUEST", "Missing required field: account_id")
    account_id = canonicalize_account_id(str(raw_account))
    usage_context = str(req.get("usage_context") or "organic_direct_mix").strip()
    if usage_context not in USAGE_CONTEXTS:
        raise BgmKitError("INVALID_USAGE_CONTEXT", f"Unknown usage_context: {usage_context!r}")

    request_id = str(req.get("request_id") or "").strip() or None
    include_review_required = bool(req.get("include_review_required", False))
    if request_id:
        existing = _find_existing_reservation(ledger, request_id)
        if existing is not None:
            ex_status = str(existing.get("status", "reserved")).lower()
            if ex_status == "released":
                raise BgmKitError(
                    "REQUEST_ID_RELEASED",
                    f"request_id {request_id!r} was already released and cannot be replayed.",
                )
            ex_acct = canonicalize_account_id(str(existing.get("account_id", "")))
            ex_usage = str(existing.get("usage_context", ""))
            if ex_acct != account_id or ex_usage != usage_context:
                raise BgmKitError(
                    "REQUEST_ID_CONFLICT",
                    f"request_id {request_id!r} conflicts with existing ({ex_acct}, {ex_usage}) vs ({account_id}, {usage_context}).",
                )
            # Re-verify current catalog eligibility & clean_mix_path before replaying or committing.
            ex_tid = str(existing.get("track_id") or "").strip()
            ex_sha = str(existing.get("sha256") or "").strip().lower()
            matched_tr = next(
                (
                    t
                    for t in (catalog.get("tracks") or [])
                    if isinstance(t, dict)
                    and ((ex_tid and str(t.get("track_id", "")).strip() == ex_tid) or (ex_sha and str(t.get("sha256", "")).strip().lower() == ex_sha))
                ),
                None,
            )
            if matched_tr is None:
                raise BgmKitError("RESERVATION_TRACK_NOT_FOUND", f"Track {ex_tid!r} for request_id {request_id!r} is missing from catalog.")
            allowed, lic_reason = _usage_allows_track(usage_context, matched_tr)
            if not allowed:
                raise BgmKitError(
                    "RESERVATION_ELIGIBILITY_REVOKED",
                    f"Reservation {request_id!r} failed current license eligibility: {lic_reason}",
                )
            if matched_tr.get("license_class") == "organic_trending" and usage_context == "organic_direct_mix":
                ex_clean = existing.get("clean_mix_path")
                if not isinstance(ex_clean, str) or not ex_clean.strip():
                    raise BgmKitError(
                        "CLEAN_MIX_PATH_REQUIRED",
                        f"Existing organic_trending reservation {request_id!r} is missing required clean_mix_path.",
                    )
            ex_qa = matched_tr.get("qa_metrics") if isinstance(matched_tr.get("qa_metrics"), dict) else {}
            ex_pt = ex_qa.get("pure_tone_ratio")
            ex_needs_rev = (
                (isinstance(ex_pt, (int, float)) and not isinstance(ex_pt, bool) and ex_pt >= PURE_TONE_REVIEW_THRESHOLD)
                or (ex_qa.get("short_beep_detected") is True)
            )
            if ex_needs_rev and (usage_context in ("spark_ads", "paid_ads") or not include_review_required):
                raise BgmKitError(
                    "RESERVATION_ELIGIBILITY_REVOKED",
                    f"Reservation {request_id!r} track {ex_tid!r} requires audio QA review.",
                )
            if bool(req.get("commit", False)) and ex_status == "reserved":
                updated = _apply_transition_locked(
                    ledger,
                    reservation_id=existing.get("reservation_id"),
                    target_status="committed",
                    now=now,
                )
                return {"idempotent_replay": True, "transitioned_to": "committed", "reservation": updated}
            return {"idempotent_replay": True, "reservation": existing}

    raw_cooldown = req.get("cross_account_cooldown_hours")
    if raw_cooldown is None:
        raw_cooldown = ledger.get("cross_account_cooldown_hours")
    if raw_cooldown is None:
        raw_cooldown = DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS
    cooldown_hours = float(raw_cooldown)
    allow_short_cooldown = req.get("allow_short_cooldown_for_test") is True
    if cooldown_hours < 0 or (cooldown_hours < DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS and not allow_short_cooldown):
        raise BgmKitError(
            "INVALID_COOLDOWN",
            f"cross_account_cooldown_hours must be >= {DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS}h (got {cooldown_hours}h).",
        )

    # Hard-cap Tier 1 freshness window at <= 168h (catalog cannot inflate it).
    raw_freshness = float(catalog.get("freshness_window_hours") or FRESHNESS_WINDOW_HOURS)
    freshness_hours = min(raw_freshness, FRESHNESS_WINDOW_HOURS)
    include_holiday = bool(req.get("include_holiday", False))
    tier_filter = req.get("tier")
    role_filter = req.get("role")
    mood_filter = str(req.get("mood") or "").strip().lower() or None
    offset_sec = float(req.get("offset_sec", 0.0) or 0.0)
    target_dur = req.get("target_duration_sec")
    target_duration_sec = float(target_dur) if target_dur is not None else None
    allow_loop = bool(req.get("allow_loop", False))
    has_vocals_filter = req.get("has_vocals")
    seed = req.get("seed")
    reserve = bool(req.get("reserve", False))
    commit = bool(req.get("commit", False))
    clean_mix_path = req.get("clean_mix_path")

    if offset_sec < 0 or (target_duration_sec is not None and target_duration_sec <= 0):
        validate_offset_and_duration(None, offset_sec, target_duration_sec, allow_loop=allow_loop)

    acct_ids, acct_shas, acct_fams, cool_ids, cool_shas, cool_fams = _build_exclusion_sets(
        ledger, account_id, now, cooldown_hours, pending_records=pending_records
    )

    tracks = catalog.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        raise BgmKitError("EMPTY_CATALOG", "Catalog contains no tracks (hardcoded defaults are forbidden).")

    candidates: list[tuple[dict[str, Any], float]] = []
    rejection_reasons: dict[str, int] = {}

    def _reject(reason: str) -> None:
        rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1

    for tr in tracks:
        if not isinstance(tr, dict):
            continue
        tid = str(tr.get("track_id", "")).strip()
        if not tid:
            _reject("MISSING_TRACK_ID")
            continue
        status = str(tr.get("status", "active"))
        if status in ("quarantined", "review_required", "expired"):
            _reject(f"STATUS_{status.upper()}")
            continue
        if (tr.get("is_holiday") is True or status == "excluded_holiday") and not include_holiday:
            _reject("EXCLUDED_HOLIDAY")
            continue
        if tier_filter is not None and tr.get("tier") != tier_filter:
            _reject("TIER_MISMATCH")
            continue
        if role_filter is not None and tr.get("role") != role_filter:
            _reject("ROLE_MISMATCH")
            continue
        if has_vocals_filter is not None and bool(tr.get("has_vocals", False)) != bool(has_vocals_filter):
            _reject("VOCAL_FILTER_MISMATCH")
            continue
        if mood_filter:
            tags = [str(t).strip().lower() for t in (tr.get("mood_tags") or [])]
            if mood_filter not in tags:
                _reject("MOOD_MISMATCH")
                continue

        fresh, _, fresh_err = _is_track_fresh(tr, now, freshness_hours)
        if not fresh and tr.get("tier") == 1:
            _reject(fresh_err or "STALE_TIER1")
            continue

        qa = tr.get("qa_metrics") if isinstance(tr.get("qa_metrics"), dict) else {}
        fold_loss = qa.get("mono_fold_loss_db")
        if isinstance(fold_loss, (int, float)) and not isinstance(fold_loss, bool) and fold_loss > MONO_FOLD_BLOCK_DB:
            _reject("QUARANTINED_MONO_FOLD_LOSS")
            continue
        lr_corr_val = qa.get("lr_correlation")
        if isinstance(lr_corr_val, (int, float)) and not isinstance(lr_corr_val, bool) and lr_corr_val > STEREO_MONO_COPY_FAIL:
            _reject("QUARANTINED_MONO_COPY")
            continue
        pt_ratio_val = qa.get("pure_tone_ratio")
        needs_qa_review = (
            (isinstance(pt_ratio_val, (int, float)) and not isinstance(pt_ratio_val, bool) and pt_ratio_val >= PURE_TONE_REVIEW_THRESHOLD)
            or (qa.get("short_beep_detected") is True)
        )
        if needs_qa_review:
            if usage_context in ("spark_ads", "paid_ads") or not include_review_required:
                _reject("QUARANTINED_AUDIO_QA_REVIEW_REQUIRED")
                continue

        allowed, lic_reason = _usage_allows_track(usage_context, tr)
        if not allowed:
            _reject(lic_reason or "LICENSE_BLOCKED")
            continue

        sha = str(tr.get("sha256", "")).strip().lower()
        fam = str(tr.get("reuse_family_id") or "").strip()
        fname = str(tr.get("filename") or "").strip()
        fstem = Path(fname).stem if fname else ""

        same_hit = tid in acct_ids or (fname and fname in acct_ids) or (fstem and fstem in acct_ids)
        cool_hit = tid in cool_ids or (fname and fname in cool_ids) or (fstem and fstem in cool_ids)
        if same_hit or (sha and sha in acct_shas) or (fam and fam in acct_fams):
            _reject("SAME_ACCOUNT_USED")
            continue
        if cool_hit or (sha and sha in cool_shas) or (fam and fam in cool_fams):
            _reject("CROSS_ACCOUNT_COOLDOWN")
            continue

        dur = tr.get("duration_sec")
        if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur > 0:
            try:
                validate_offset_and_duration(float(dur), offset_sec, target_duration_sec, allow_loop=allow_loop)
            except BgmKitError:
                _reject("OFFSET_OUT_OF_RANGE")
                continue

        tier_val = int(tr.get("tier", 3))
        weight = {1: 1.5, 2: 1.2, 3: 1.0}.get(tier_val, 1.0)
        candidates.append((tr, weight))

    if not candidates:
        pool_filter_reasons = {
            "TIER_MISMATCH",
            "ROLE_MISMATCH",
            "MOOD_MISMATCH",
            "VOCAL_FILTER_MISMATCH",
            "EXCLUDED_HOLIDAY",
            "STATUS_QUARANTINED",
            "STATUS_REVIEW_REQUIRED",
            "STATUS_EXPIRED",
            "QUARANTINED_MONO_FOLD_LOSS",
            "QUARANTINED_MONO_COPY",
            "QUARANTINED_AUDIO_QA_REVIEW_REQUIRED",
        }
        non_filter_reasons = set(rejection_reasons.keys()) - pool_filter_reasons
        if non_filter_reasons == {"OFFSET_OUT_OF_RANGE"}:
            raise BgmKitError(
                "OFFSET_OUT_OF_RANGE",
                "All otherwise eligible tracks failed offset/duration bounds check.",
                {"account_id": account_id, "offset_sec": offset_sec, "target_duration_sec": target_duration_sec},
            )
        raise BgmKitError(
            "NO_ELIGIBLE_TRACK",
            f"No eligible track found for account {account_id} under usage={usage_context}.",
            {"account_id": account_id, "usage_context": usage_context, "rejections": rejection_reasons},
        )

    candidates.sort(key=lambda pair: str(pair[0].get("track_id", "")))
    rng = random.Random(seed)
    total_w = sum(w for _, w in candidates)
    draw = rng.random() * total_w
    chosen = candidates[-1][0]
    acc = 0.0
    for tr, w in candidates:
        acc += w
        if draw <= acc:
            chosen = tr
            break

    lic = str(chosen.get("license_class"))
    is_organic_trending = lic == "organic_trending"
    if is_organic_trending and usage_context == "organic_direct_mix":
        if not isinstance(clean_mix_path, str) or not clean_mix_path.strip():
            raise BgmKitError(
                "CLEAN_MIX_PATH_REQUIRED",
                "Picking an organic_trending track for organic_direct_mix requires a non-empty clean_mix_path.",
                {"track_id": str(chosen["track_id"])},
            )
    mute_risk = str(chosen.get("mute_risk_level") or ("medium" if is_organic_trending else "low"))
    spark_ok = bool(lic == "commercial_cleared" and chosen.get("spark_ads_eligible") is True)
    standby_id = chosen.get("standby_commercial_track_id") if is_organic_trending else None

    now_str = format_utc(now)
    res_status = "committed" if commit else "reserved"
    reservation = {
        "reservation_id": f"res_{uuid.uuid4().hex[:12]}",
        "request_id": request_id,
        "account_id": account_id,
        "track_id": str(chosen["track_id"]),
        "sha256": str(chosen.get("sha256", "")).lower(),
        "reuse_family_id": chosen.get("reuse_family_id"),
        "status": res_status,
        "usage_context": usage_context,
        "license_class": lic,
        "license_name": chosen.get("license_name"),
        "mute_risk_level": mute_risk,
        "spark_ads_eligible": spark_ok,
        "clean_mix_path": clean_mix_path,
        "standby_commercial_track_id": standby_id,
        "offset_sec": offset_sec,
        "target_duration_sec": target_duration_sec,
        "has_vocals": bool(chosen.get("has_vocals", False)),
        "ducking_recommendation_db": DUCKING_VOCAL_CLASH_DB if chosen.get("has_vocals") else DUCKING_INSTRUMENTAL_DB,
        "created_at": now_str,
        "updated_at": now_str,
        "seed": seed,
    }
    if is_organic_trending and usage_context == "organic_direct_mix":
        reservation["conversion_notice"] = (
            "Organic direct-mix only; before Spark Ads / paid ads, reserve a commercial_cleared track, "
            "re-mix from clean_mix_path, re-run QA, and verify authorization."
        )

    if reserve or commit:
        ledger["reservations"].append(reservation)
        if commit:
            ledger["history_records"].append(dict(reservation))

    return {
        "idempotent_replay": False,
        "track": chosen,
        "reservation": reservation,
        "candidate_pool_size": len(candidates),
    }


def transition_reservation(
    ledger_path: Path,
    *,
    reservation_id: str | None = None,
    request_id: str | None = None,
    account_id: str | None = None,
    target_status: str,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    ref_now = now or utc_now()
    with exclusive_file_lock(ledger_path):
        if not ledger_path.exists():
            raise BgmKitError("RESERVATION_NOT_FOUND", f"Ledger file does not exist: {ledger_path}")
        ledger = _ensure_ledger_shape(load_json_strict(ledger_path.read_text(encoding="utf-8")))
        updated = _apply_transition_locked(
            ledger,
            reservation_id=reservation_id,
            request_id=request_id,
            account_id=account_id,
            target_status=target_status,
            now=ref_now,
        )
        write_json_atomic(ledger_path, ledger)
    return {"ok": True, "reservation": updated}


def pick_track(
    catalog_path: Path,
    ledger_path: Path,
    req: dict[str, Any],
    *,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    ref_now = now or utc_now()
    catalog = load_json_strict(catalog_path.read_text(encoding="utf-8"))
    write_needed = bool(req.get("reserve") or req.get("commit"))

    with exclusive_file_lock(ledger_path):
        raw_ledger = load_json_strict(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else None
        ledger = _ensure_ledger_shape(raw_ledger)
        res = _select_candidate_locked(catalog, ledger, req, now=ref_now)
        if (write_needed and not res["idempotent_replay"]) or res.get("transitioned_to"):
            write_json_atomic(ledger_path, ledger)
    return {"ok": True, **res}


def allocate_batch(
    catalog_path: Path,
    ledger_path: Path,
    requests: list[dict[str, Any]],
    *,
    now: dt.datetime | None = None,
    seed: int | str | None = None,
    commit: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    if not isinstance(requests, list) or not requests:
        raise BgmKitError("INVALID_BATCH", "Batch requests must be a non-empty JSON list.")
    ref_now = now or utc_now()
    catalog = load_json_strict(catalog_path.read_text(encoding="utf-8"))

    with exclusive_file_lock(ledger_path):
        raw_ledger = load_json_strict(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else None
        ledger = _ensure_ledger_shape(raw_ledger)
        working = json.loads(json.dumps(ledger))
        results: list[dict[str, Any]] = []
        pending_records: list[dict[str, Any]] = []
        base_rng = random.Random(seed)

        for idx, item in enumerate(requests):
            if not isinstance(item, dict):
                raise BgmKitError("INVALID_BATCH_ITEM", f"requests[{idx}] must be an object.")
            if not dry_run and item.get("reserve") is False:
                raise BgmKitError(
                    "INVALID_BATCH_ITEM",
                    f"requests[{idx}] cannot set reserve=false during real batch allocation; use dry_run=True instead.",
                )
            req = dict(item)
            req["reserve"] = not dry_run
            if commit and not dry_run:
                req["commit"] = True
            elif dry_run:
                req["commit"] = False
            if req.get("seed") is None and seed is not None:
                req["seed"] = base_rng.randint(0, 2**31 - 1)
            out = _select_candidate_locked(catalog, working, req, now=ref_now, pending_records=pending_records)
            if not out["idempotent_replay"]:
                pending_records.append(out["reservation"])
            results.append(out["reservation"])

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "allocated_count": 0,
                "new_allocations": [],
                "planned_count": len(results),
                "planned_reservations": results,
                "reservations": [],
            }

        write_json_atomic(ledger_path, working)

    return {
        "ok": True,
        "dry_run": False,
        "allocated_count": len(results),
        "new_allocations": len(pending_records),
        "replayed_count": len(results) - len(pending_records),
        "reservations": results,
    }


# ---------------------------------------------------------------------------
# Audio Decoding (Stdlib WAV -> optional PyAV -> optional FFmpeg pipe)
# ---------------------------------------------------------------------------


def _resample_channel(samples: list[float], src_sr: int, dst_sr: int) -> list[float]:
    if src_sr == dst_sr or not samples:
        return samples
    ratio = src_sr / dst_sr
    out_len = max(1, int(round(len(samples) / ratio)))
    last = len(samples) - 1
    out: list[float] = []
    for i in range(out_len):
        pos = i * ratio
        idx = int(pos)
        if idx >= last:
            out.append(samples[last])
        else:
            frac = pos - idx
            out.append(samples[idx] * (1.0 - frac) + samples[idx + 1] * frac)
    return out


def _read_wav_stdlib(path: Path) -> tuple[list[list[float]], int, str]:
    """Read PCM (8/16/24/32-bit) or IEEE float (32-bit) WAV into per-channel float lists [-1, 1]."""
    raw_bytes = path.read_bytes()
    if len(raw_bytes) < 12 or raw_bytes[:4] != b"RIFF" or raw_bytes[8:12] != b"WAVE":
        raise BgmKitError("UNSUPPORTED_AUDIO", f"Not a valid RIFF/WAVE file: {path.name}")

    # Parse RIFF chunks to support IEEE float (audio_format == 3) as well as PCM (1)
    pos = 12
    audio_format = None
    channels = 0
    sample_rate = 0
    bits_per_sample = 0
    data_bytes = b""
    while pos + 8 <= len(raw_bytes):
        chunk_id = raw_bytes[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", raw_bytes, pos + 4)[0]
        chunk_start = pos + 8
        chunk_end = chunk_start + chunk_size
        if chunk_id == b"fmt " and chunk_size >= 16:
            audio_format, channels, sample_rate, _, _, bits_per_sample = struct.unpack_from(
                "<HHIIHH", raw_bytes, chunk_start
            )
        elif chunk_id == b"data":
            data_bytes = raw_bytes[chunk_start:min(chunk_end, len(raw_bytes))]
        pos = chunk_end + (chunk_size & 1)

    if audio_format is None or channels <= 0 or sample_rate <= 0:
        # Fallback to wave module for edge-case headers
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            sample_rate = wf.getframerate()
            bits_per_sample = wf.getsampwidth() * 8
            data_bytes = wf.readframes(wf.getnframes())
            audio_format = 1

    if audio_format == 1:
        if bits_per_sample == 8:
            interleaved = [(b - 128) / 128.0 for b in data_bytes]
        elif bits_per_sample == 16:
            count = len(data_bytes) // 2
            vals = struct.unpack_from(f"<{count}h", data_bytes, 0)
            interleaved = [v / 32768.0 for v in vals]
        elif bits_per_sample == 24:
            interleaved = []
            for i in range(0, len(data_bytes) - 2, 3):
                val = data_bytes[i] | (data_bytes[i + 1] << 8) | (data_bytes[i + 2] << 16)
                if val & 0x800000:
                    val -= 0x1000000
                interleaved.append(val / 8388608.0)
        elif bits_per_sample == 32:
            count = len(data_bytes) // 4
            vals = struct.unpack_from(f"<{count}i", data_bytes, 0)
            interleaved = [v / 2147483648.0 for v in vals]
        else:
            raise BgmKitError("UNSUPPORTED_AUDIO", f"Unsupported PCM bit depth: {bits_per_sample}")
    elif audio_format == 3 and bits_per_sample == 32:
        count = len(data_bytes) // 4
        interleaved = list(struct.unpack_from(f"<{count}f", data_bytes, 0))
    else:
        raise BgmKitError(
            "UNSUPPORTED_AUDIO",
            f"Unsupported WAV format={audio_format}, bits={bits_per_sample}",
        )

    n_frames = len(interleaved) // channels
    usable = interleaved[: n_frames * channels]
    ch_data = [usable[ch::channels] for ch in range(channels)]
    return ch_data, int(sample_rate), "wav_stdlib"


def _read_audio_pyav(path: Path) -> tuple[list[list[float]], int, str]:
    import av  # type: ignore
    import numpy as np  # type: ignore

    container = av.open(str(path))
    try:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise BgmKitError("NO_AUDIO_STREAM", f"No audio stream found in {path.name}")
        sr = int(stream.rate or ANALYSIS_SAMPLE_RATE)
        chunks = []
        for frame in container.decode(audio=0):
            arr = frame.to_ndarray()
            if arr.ndim == 1:
                arr = arr[np.newaxis, :]
            if frame.format.is_packed and arr.shape[0] == 1 and frame.layout.nb_channels > 1:
                nch = frame.layout.nb_channels
                arr = arr.reshape(-1, nch).T
            if np.issubdtype(arr.dtype, np.integer):
                info = np.iinfo(arr.dtype)
                arr = arr.astype(np.float64) / max(abs(info.min), info.max)
            else:
                arr = arr.astype(np.float64)
            chunks.append(arr)
        if not chunks:
            raise BgmKitError("EMPTY_AUDIO", f"Decoded 0 samples from {path.name}")
        full = np.concatenate(chunks, axis=1)
        return [full[ch].tolist() for ch in range(full.shape[0])], sr, "pyav"
    finally:
        container.close()


def _read_audio_ffmpeg(path: Path, target_sr: int) -> tuple[list[list[float]], int, str]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise BgmKitError("DECODER_UNAVAILABLE", "Neither PyAV nor ffmpeg is available to decode non-WAV audio.")
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(path),
        "-ar",
        str(target_sr),
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        raise BgmKitError("DECODE_FAILED", f"ffmpeg failed on {path.name}: {proc.stderr.decode('utf-8', 'ignore')[:200]}")
    # Probe channel count
    ch = 2
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        pr = subprocess.run(
            [ffprobe_bin, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if pr.returncode == 0 and pr.stdout.strip().isdigit():
            ch = max(1, int(pr.stdout.strip()))
    count = len(proc.stdout) // 4
    vals = struct.unpack_from(f"<{count}f", proc.stdout, 0)
    n_frames = len(vals) // ch
    usable = vals[: n_frames * ch]
    return [list(usable[c::ch]) for c in range(ch)], target_sr, "ffmpeg_pipe"


def _decode_audio_raw(path: Path, *, fallback_sr: int = ANALYSIS_SAMPLE_RATE) -> tuple[list[list[float]], int, str]:
    """Decode audio at its native sample rate (ffmpeg pipe falls back to fallback_sr)."""
    if not path.exists():
        raise BgmKitError("FILE_NOT_FOUND", f"Audio file not found: {path}")
    if path.suffix.lower() == ".wav":
        return _read_wav_stdlib(path)
    if importlib.util.find_spec("av") is not None and importlib.util.find_spec("numpy") is not None:
        return _read_audio_pyav(path)
    return _read_audio_ffmpeg(path, fallback_sr)


def decode_audio(path: Path, *, analysis_sr: int = ANALYSIS_SAMPLE_RATE) -> tuple[list[list[float]], int, str]:
    channels, src_sr, decoder = _decode_audio_raw(path, fallback_sr=analysis_sr)
    if src_sr != analysis_sr:
        channels = [_resample_channel(ch, src_sr, analysis_sr) for ch in channels]
    return channels, analysis_sr, decoder


# ---------------------------------------------------------------------------
# DSP Metrics (Pure-Python FFT with optional NumPy acceleration)
# ---------------------------------------------------------------------------


def _db(val: float, floor: float = 1e-12) -> float:
    return 20.0 * math.log10(max(val, floor))


def _rms(samples: list[float]) -> float:
    if not samples:
        return 0.0
    return math.sqrt(sum(x * x for x in samples) / len(samples))


def _fft_radix2(buf: list[complex]) -> list[complex]:
    n = len(buf)
    if n <= 1:
        return buf
    # Iterative Cooley-Tukey for speed & zero recursion limit issues
    a = list(buf)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    length = 2
    while length <= n:
        half = length >> 1
        ang = -2.0 * math.pi / length
        wlen = cmath.rect(1.0, ang)
        for i in range(0, n, length):
            w = 1.0 + 0.0j
            for k in range(half):
                u = a[i + k]
                v = a[i + k + half] * w
                a[i + k] = u + v
                a[i + k + half] = u - v
                w *= wlen
        length <<= 1
    return a


def _power_spectrum(frame: list[float], n_fft: int) -> list[float]:
    n = len(frame)
    if importlib.util.find_spec("numpy") is not None:
        import numpy as np  # type: ignore

        arr = np.asarray(frame, dtype=np.float64)
        win = np.hanning(n) if n > 1 else np.ones(n)
        spec = np.fft.rfft(arr * win, n=n_fft)
        return (spec.real ** 2 + spec.imag ** 2).tolist()

    win = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / (n - 1)) for i in range(n)] if n > 1 else [1.0] * n
    buf = [complex(frame[i] * win[i], 0.0) for i in range(n)] + [0.0j] * (n_fft - n)
    spec = _fft_radix2(buf)
    half = n_fft // 2 + 1
    return [spec[k].real ** 2 + spec[k].imag ** 2 for k in range(half)]


def _next_pow2(n: int) -> int:
    p = 1
    while p < n:
        p <<= 1
    return p


def _band_concentration(power: list[float], sr: int, n_fft: int, *, f_min: float = 40.0, f_max: float = 16000.0, half_bw_bins: int = 2) -> tuple[float, float]:
    """Return (top_band_energy_ratio, peak_freq_hz) within audible band."""
    bin_hz = sr / n_fft
    lo = max(1, int(math.floor(f_min / bin_hz)))
    hi = min(len(power) - 1, int(math.ceil(f_max / bin_hz)))
    if hi <= lo:
        return 0.0, 0.0
    total = sum(power[lo : hi + 1])
    if total <= 1e-18:
        return 0.0, 0.0
    peak_k = lo
    peak_v = power[lo]
    for k in range(lo + 1, hi + 1):
        if power[k] > peak_v:
            peak_v = power[k]
            peak_k = k
    b_lo = max(lo, peak_k - half_bw_bins)
    b_hi = min(hi, peak_k + half_bw_bins)
    band = sum(power[b_lo : b_hi + 1])
    return min(1.0, band / total), peak_k * bin_hz


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = (len(s) - 1) * (pct / 100.0)
    lo = int(math.floor(idx))
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def _compute_true_peak_4x(channels: list[list[float]]) -> float:
    """Compute 4x oversampled true peak (linear amplitude) using NumPy FFT or stdlib windowed-sinc FIR."""
    if not channels or not channels[0]:
        return 0.0
    if importlib.util.find_spec("numpy") is not None:
        import numpy as np  # type: ignore

        max_tp = 0.0
        for ch in channels:
            if not ch:
                continue
            arr = np.asarray(ch, dtype=np.float64)
            sample_max = float(np.max(np.abs(arr)))
            if sample_max > max_tp:
                max_tp = sample_max
            # Process in overlapping chunks so large files stay memory-bounded
            chunk_len = 8192
            pad = 64
            n = len(arr)
            for start in range(0, n, chunk_len):
                lo = max(0, start - pad)
                hi = min(n, start + chunk_len + pad)
                seg = arr[lo:hi]
                if seg.size < 2:
                    continue
                if float(np.max(np.abs(seg))) < max_tp * 0.45:
                    continue
                spec = np.fft.rfft(seg)
                m = seg.size
                up_n = m * 4
                up_spec = np.zeros(up_n // 2 + 1, dtype=np.complex128)
                up_spec[: spec.size] = spec
                up = np.fft.irfft(up_spec, n=up_n) * 4.0
                # Ignore outer pad edges
                keep_lo = (start - lo) * 4
                keep_hi = keep_lo + min(chunk_len, n - start) * 4
                local_tp = float(np.max(np.abs(up[keep_lo:keep_hi])))
                if local_tp > max_tp:
                    max_tp = local_tp
        return max_tp

    # Pure-Python 12-tap Hann-windowed sinc 4x interpolator at phases 0.25, 0.50, 0.75
    half_taps = 6
    kernels: list[list[float]] = []
    for phase in (0.25, 0.50, 0.75):
        coeffs: list[float] = []
        for k in range(-half_taps + 1, half_taps + 1):
            x = k - phase
            sinc = 1.0 if abs(x) < 1e-12 else math.sin(math.pi * x) / (math.pi * x)
            win = 0.5 * (1.0 + math.cos(math.pi * x / half_taps)) if abs(x) < half_taps else 0.0
            coeffs.append(sinc * win)
        s = sum(coeffs)
        kernels.append([c / s for c in coeffs] if s else coeffs)

    max_tp = 0.0
    for ch in channels:
        n = len(ch)
        if n == 0:
            continue
        sample_max = max(abs(v) for v in ch)
        if sample_max > max_tp:
            max_tp = sample_max
        thresh = sample_max * 0.35
        for i in range(n):
            if abs(ch[i]) < thresh:
                continue
            for ker in kernels:
                acc = 0.0
                for j, c in enumerate(ker):
                    idx = i + j - (half_taps - 1)
                    if 0 <= idx < n:
                        acc += ch[idx] * c
                a = abs(acc)
                if a > max_tp:
                    max_tp = a
    return max_tp


def _estimate_lufs_and_peak(channels: list[list[float]], sr: int) -> tuple[float, float, float]:
    """Compute ITU-R BS.1770 K-weighted integrated loudness estimate, sample peak dBFS, and 4x true peak dBTP."""
    peak = 0.0
    for ch in channels:
        for s in ch:
            a = abs(s)
            if a > peak:
                peak = a
    peak_dbfs = _db(peak)
    true_peak_dbtp = _db(_compute_true_peak_4x(channels))

    # K-weighting biquad coefficients derived for target SR (exact at 48k, bilinear-adapted approximation)
    if sr == 48000:
        b1 = (1.53512485958697, -2.69169618940638, 1.19839281085285)
        a1 = (1.0, -1.69065929318241, 0.73248077421585)
        b2 = (1.0, -2.0, 1.0)
        a2 = (1.0, -1.99004745483398, 0.99007225036621)
    else:
        fc_s, g_db, q_s = 1681.97445, 3.99984385, 0.7071752369554196
        k = math.tan(math.pi * fc_s / sr)
        vh = 10.0 ** (g_db / 20.0)
        vb = vh ** 0.4996667741545416
        a0 = 1.0 + k / q_s + k * k
        b1 = ((vh + vb * k / q_s + k * k) / a0, 2.0 * (k * k - vh) / a0, (vh - vb * k / q_s + k * k) / a0)
        a1 = (1.0, 2.0 * (k * k - 1.0) / a0, (1.0 - k / q_s + k * k) / a0)
        fc_h, q_h = 38.13547087602444, 0.5003270373238773
        kh = math.tan(math.pi * fc_h / sr)
        ah0 = 1.0 + kh / q_h + kh * kh
        b2 = (1.0 / ah0, -2.0 / ah0, 1.0 / ah0)
        a2 = (1.0, 2.0 * (kh * kh - 1.0) / ah0, (1.0 - kh / q_h + kh * kh) / ah0)

    def _biquad(xs: list[float], b: tuple[float, float, float], a: tuple[float, float, float]) -> list[float]:
        b0, b1_, b2_ = b
        _, a1_, a2_ = a
        x1 = x2 = y1 = y2 = 0.0
        out = [0.0] * len(xs)
        for i, x0 in enumerate(xs):
            y0 = b0 * x0 + b1_ * x1 + b2_ * x2 - a1_ * y1 - a2_ * y2
            out[i] = y0
            x2, x1 = x1, x0
            y2, y1 = y1, y0
        return out

    weighted = [_biquad(_biquad(ch, b1, a1), b2, a2) for ch in channels]
    n_samples = len(weighted[0])
    block_len = max(1, int(round(0.4 * sr)))
    hop = max(1, int(round(0.1 * sr)))
    energies: list[float] = []
    if n_samples < block_len:
        mean_sq = sum(sum(x * x for x in ch) / max(1, len(ch)) for ch in weighted)
        energies.append(mean_sq)
    else:
        for start in range(0, n_samples - block_len + 1, hop):
            ms = 0.0
            for ch in weighted:
                seg = ch[start : start + block_len]
                ms += sum(x * x for x in seg) / block_len
            energies.append(ms)

    abs_gate_e = 10.0 ** ((-70.0 + 0.691) / 10.0)
    gated1 = [e for e in energies if e > abs_gate_e]
    if not gated1:
        return -70.0, round(peak_dbfs, 2), round(true_peak_dbtp, 2)
    rel_thresh_db = -0.691 + 10.0 * math.log10(sum(gated1) / len(gated1)) - 10.0
    rel_gate_e = 10.0 ** ((rel_thresh_db + 0.691) / 10.0)
    gated2 = [e for e in gated1 if e > rel_gate_e]
    final_e = sum(gated2) / len(gated2) if gated2 else sum(gated1) / len(gated1)
    lufs = -0.691 + 10.0 * math.log10(max(final_e, 1e-12))
    return round(lufs, 2), round(peak_dbfs, 2), round(true_peak_dbtp, 2)


def detect_short_beeps(mono: list[float], sr: int) -> list[dict[str, Any]]:
    """Detect short-duration narrow-band synthetic beep events (25ms - 250ms)."""
    frame_len = max(256, int(round(0.020 * sr)))
    hop = max(128, int(round(0.010 * sr)))
    n_fft = _next_pow2(frame_len) * 2
    if len(mono) < frame_len:
        return []

    frame_stats: list[tuple[float, float, float, float]] = []  # (t_sec, rms_db, conc, peak_hz)
    for start in range(0, len(mono) - frame_len + 1, hop):
        seg = mono[start : start + frame_len]
        r_db = _db(_rms(seg))
        if r_db < -45.0:
            frame_stats.append((start / sr, r_db, 0.0, 0.0))
            continue
        pwr = _power_spectrum(seg, n_fft)
        conc, peak_hz = _band_concentration(pwr, sr, n_fft, f_min=200.0, f_max=min(12000.0, sr / 2.0), half_bw_bins=2)
        frame_stats.append((start / sr, r_db, conc, peak_hz))

    hop_ms = (hop / sr) * 1000.0
    is_spike = [r_db >= -42.0 and conc >= 0.88 and peak_hz >= 250.0 for _, r_db, conc, peak_hz in frame_stats]

    events: list[dict[str, Any]] = []
    i = 0
    n = len(is_spike)
    ctx_frames = max(10, int(round(200.0 / hop_ms)))
    while i < n:
        if not is_spike[i]:
            i += 1
            continue
        j = i
        while j < n and is_spike[j]:
            j += 1
        # Check duration of contiguous tonal burst (including trailing window overlap)
        dur_ms = (j - i) * hop_ms + (frame_len / sr) * 1000.0 * 0.5
        if SHORT_BEEP_MIN_MS <= dur_ms <= SHORT_BEEP_MAX_MS and (j - i) < n * 0.5:
            seg_stats = frame_stats[i:j]
            avg_hz = sum(s[3] for s in seg_stats) / len(seg_stats)
            max_conc = max(s[2] for s in seg_stats)
            max_db = max(s[1] for s in seg_stats)
            # Gather surrounding context excluding the burst itself
            left_ctx = frame_stats[max(0, i - ctx_frames) : i]
            right_ctx = frame_stats[j : min(n, j + ctx_frames)]
            ctx = left_ctx + right_ctx
            if not ctx:
                is_event = True
            else:
                ctx_active = [s for s in ctx if s[1] >= -45.0]
                if not ctx_active:
                    is_event = True  # Isolated beep in silence
                else:
                    bg_db = _percentile([s[1] for s in ctx_active], 50.0)
                    bg_conc = _percentile([s[2] for s in ctx_active], 50.0)
                    is_event = (max_db - bg_db >= 6.0) or (max_conc - bg_conc >= 0.30)
            if is_event:
                events.append(
                    {
                        "start_sec": round(seg_stats[0][0], 3),
                        "duration_ms": round(dur_ms, 1),
                        "peak_freq_hz": round(avg_hz, 1),
                        "max_concentration": round(max_conc, 3),
                        "peak_rms_db": round(max_db, 2),
                    }
                )
        i = j
    return events


def analyze_audio_mix(
    path: Path,
    *,
    role: str,
    stage: str = "raw",
    analysis_sr: int = ANALYSIS_SAMPLE_RATE,
    has_vocals: bool | None = None,
    offset_sec: float = 0.0,
    target_duration_sec: float | None = None,
    allow_loop: bool = False,
) -> dict[str, Any]:
    if role not in TRACK_ROLES:
        raise BgmKitError("INVALID_ROLE", f"Explicit valid --role required ({', '.join(TRACK_ROLES)}), got {role!r}.")
    if stage not in ("raw", "final_mix", "post_aac"):
        raise BgmKitError("INVALID_STAGE", f"Invalid stage {stage!r} (expected raw|final_mix|post_aac).")
    if analysis_sr != ANALYSIS_SAMPLE_RATE:
        raise BgmKitError(
            "INVALID_SAMPLE_RATE",
            f"analysis_sr is locked to {ANALYSIS_SAMPLE_RATE} Hz (got {analysis_sr} Hz) to preserve spectral calibration.",
        )

    orig_channels, orig_sr, decoder = _decode_audio_raw(path, fallback_sr=ANALYSIS_SAMPLE_RATE)
    # Compute sample peak and 4x oversampled true peak at ORIGINAL sample rate BEFORE resampling!
    orig_peak = 0.0
    for ch in orig_channels:
        for s in ch:
            a = abs(s)
            if a > orig_peak:
                orig_peak = a
    peak_dbfs_native = round(_db(orig_peak), 2)
    true_peak_dbtp_native = round(_db(_compute_true_peak_4x(orig_channels)), 2)

    if orig_sr != ANALYSIS_SAMPLE_RATE:
        channels = [_resample_channel(ch, orig_sr, ANALYSIS_SAMPLE_RATE) for ch in orig_channels]
    else:
        channels = orig_channels
    sr = ANALYSIS_SAMPLE_RATE
    n_channels = len(channels)
    n_samples = len(channels[0]) if channels else 0
    duration_sec = n_samples / sr if sr > 0 else 0.0

    if offset_sec != 0.0 or target_duration_sec is not None:
        validate_offset_and_duration(duration_sec, offset_sec, target_duration_sec, allow_loop=allow_loop)

    rms_per_ch = [_rms(ch) for ch in channels]
    rms_per_ch_db = [round(_db(r), 2) for r in rms_per_ch]
    warnings: list[str] = []
    blockers: list[str] = []
    flags: list[str] = []

    if n_samples == 0 or (rms_per_ch_db and max(rms_per_ch_db) < -70.0):
        blockers.append("SILENT_AUDIO_BLOCK: signal RMS < -70 dBFS across all channels.")
    if role != "sfx_bed" and n_channels < 2:
        blockers.append(f"MONO_CHANNEL_BLOCK: expected stereo for role={role}, got {n_channels} channel(s).")
    if n_channels >= 2 and min(rms_per_ch_db[:2]) < -70.0 and max(rms_per_ch_db[:2]) >= -50.0:
        blockers.append(f"DEAD_CHANNEL_BLOCK: single-side silence detected (rms_per_channel_db={rms_per_ch_db[:2]}).")

    lr_corr: float | None = None
    mono_fold_loss_db = 0.0
    stereo_mono_copy = False
    mono_for_tone: list[float]

    if n_channels >= 2:
        left, right = channels[0], channels[1]
        mean_l = sum(left) / max(1, n_samples)
        mean_r = sum(right) / max(1, n_samples)
        num = 0.0
        den_l = 0.0
        den_r = 0.0
        sum_mono_sq = 0.0
        for l_s, r_s in zip(left, right):
            dl = l_s - mean_l
            dr = r_s - mean_r
            num += dl * dr
            den_l += dl * dl
            den_r += dr * dr
            m = 0.5 * (l_s + r_s)
            sum_mono_sq += m * m
        denom = math.sqrt(den_l * den_r)
        lr_corr = round(max(-1.0, min(1.0, num / denom)), 4) if denom > 1e-18 else 0.0

        rms_stereo_energy = math.sqrt(0.5 * (rms_per_ch[0] ** 2 + rms_per_ch[1] ** 2))
        rms_mono = math.sqrt(sum_mono_sq / max(1, n_samples))
        if rms_stereo_energy > 1e-12:
            raw_loss = _db(rms_stereo_energy) - _db(rms_mono)
            mono_fold_loss_db = round(max(0.0, min(120.0, raw_loss)), 2)

        if mono_fold_loss_db > MONO_FOLD_BLOCK_DB:
            blockers.append(f"MONO_FOLD_LOSS_BLOCK: {mono_fold_loss_db:.2f} dB > {MONO_FOLD_BLOCK_DB:.1f} dB")
        elif mono_fold_loss_db > MONO_FOLD_WARN_DB:
            warnings.append(f"MONO_FOLD_LOSS_WARN: {mono_fold_loss_db:.2f} dB > {MONO_FOLD_WARN_DB:.1f} dB")

        if lr_corr > STEREO_MONO_COPY_FAIL:
            stereo_mono_copy = True
            blockers.append(f"STEREO_MONO_COPY_FAIL: lr_correlation={lr_corr:.4f} > {STEREO_MONO_COPY_FAIL}")
        elif lr_corr > STEREO_MONO_COPY_WARN:
            stereo_mono_copy = True
            warnings.append(f"STEREO_MONO_COPY_WARN: lr_correlation={lr_corr:.4f} > {STEREO_MONO_COPY_WARN}")

        # Never use (L+R)/2 on phase-inverted tracks for spectral analysis!
        if lr_corr < -0.2:
            mono_for_tone = left if rms_per_ch[0] >= rms_per_ch[1] else right
            flags.append("PHASE_INVERTED_SPECTRAL_USES_LOUDER_CHANNEL")
        else:
            mono_for_tone = [0.5 * (l_s + r_s) for l_s, r_s in zip(left, right)]
    else:
        mono_for_tone = channels[0]

    # Pure-tone ratio on 500ms frames at locked analysis_sr
    pt_frame_len = max(512, int(round(0.500 * sr)))
    pt_hop = max(256, int(round(0.250 * sr)))
    pt_n_fft = _next_pow2(pt_frame_len)
    pt_ratios: list[float] = []
    if len(mono_for_tone) >= pt_frame_len:
        for start in range(0, len(mono_for_tone) - pt_frame_len + 1, pt_hop):
            seg = mono_for_tone[start : start + pt_frame_len]
            if _db(_rms(seg)) < -50.0:
                continue
            pwr = _power_spectrum(seg, pt_n_fft)
            conc, _ = _band_concentration(pwr, sr, pt_n_fft, f_min=40.0, f_max=min(16000.0, sr / 2.0), half_bw_bins=3)
            pt_ratios.append(conc)
    elif mono_for_tone and _db(_rms(mono_for_tone)) >= -50.0:
        pwr = _power_spectrum(mono_for_tone, _next_pow2(len(mono_for_tone)))
        conc, _ = _band_concentration(pwr, sr, _next_pow2(len(mono_for_tone)), f_min=40.0, f_max=min(16000.0, sr / 2.0), half_bw_bins=3)
        pt_ratios.append(conc)

    pure_tone_ratio = round(_percentile(pt_ratios, 90.0), 4) if pt_ratios else 0.0
    if pure_tone_ratio >= PURE_TONE_REVIEW_THRESHOLD:
        flags.append("review_required")
        warnings.append(f"PURE_TONE_REVIEW_REQUIRED: p90={pure_tone_ratio:.3f} >= {PURE_TONE_REVIEW_THRESHOLD}")

    # Short-event beep detector (catches 45ms synthetic beeps)
    short_beeps = detect_short_beeps(mono_for_tone, sr)
    if short_beeps:
        flags.append("review_required")
        warnings.append(f"SHORT_BEEP_DETECTED: {len(short_beeps)} event(s) (e.g. {short_beeps[0]['duration_ms']}ms @ {short_beeps[0]['peak_freq_hz']}Hz)")

    lufs_est, _resampled_peak_dbfs, _resampled_tp_dbtp = _estimate_lufs_and_peak(channels, sr)
    peak_dbfs = peak_dbfs_native
    true_peak_dbtp = true_peak_dbtp_native
    if stage in ("final_mix", "post_aac"):
        if not (LUFS_TARGET_MIN <= lufs_est <= LUFS_TARGET_MAX):
            warnings.append(f"LUFS_OUT_OF_TARGET: {lufs_est:.2f} LUFS (target [{LUFS_TARGET_MIN}, {LUFS_TARGET_MAX}])")
        if true_peak_dbtp > TRUE_PEAK_MAX_DBTP:
            blockers.append(
                f"TRUE_PEAK_EXCEEDS_LIMIT: {true_peak_dbtp:.2f} dBTP > {TRUE_PEAK_MAX_DBTP:.1f} dBTP "
                f"(sample_peak={peak_dbfs:.2f} dBFS, native_sr={orig_sr}Hz)"
            )

    vocal_flag = bool(has_vocals) if has_vocals is not None else (role == "bgm_with_vocals")
    ducking_plan = {
        "has_vocals": vocal_flag,
        "duck_db_range": DUCKING_VOCAL_CLASH_DB if vocal_flag else DUCKING_INSTRUMENTAL_DB,
        "rms_window_ms": DUCKING_WINDOW_MS,
        "attack": DUCKING_ATTACK,
        "release": DUCKING_RELEASE,
        "vocal_pocket_eq_hz": VOCAL_POCKET_EQ_HZ if vocal_flag else None,
    }

    if blockers:
        verdict = "block"
    elif "review_required" in flags or warnings:
        verdict = "review_required" if "review_required" in flags else "warn"
    else:
        verdict = "pass"

    return {
        "ok": len(blockers) == 0,
        "verdict": verdict,
        "file": path.name,
        "role": role,
        "stage": stage,
        "decoder": decoder,
        "native_sr": orig_sr,
        "analysis_sr": sr,
        "channels": n_channels,
        "duration_sec": round(duration_sec, 3),
        "rms_per_channel_db": rms_per_ch_db,
        "lr_correlation": lr_corr,
        "mono_fold_loss_db": mono_fold_loss_db,
        "stereo_mono_copy": stereo_mono_copy,
        "pure_tone_ratio": pure_tone_ratio,
        "short_beep_detected": len(short_beeps) > 0,
        "short_beeps": short_beeps,
        "lufs_estimate": lufs_est,
        "peak_dbfs": peak_dbfs,
        "true_peak_dbtp": true_peak_dbtp,
        "ducking_plan": ducking_plan,
        "flags": flags,
        "warnings": warnings,
        "blockers": blockers,
    }


def detect_hook_candidate(
    path: Path,
    *,
    analysis_sr: int = ANALYSIS_SAMPLE_RATE,
    target_duration_sec: float | None = 8.0,
    video_timeline_offset_sec: float = 0.0,
    licensed_start_sec: float | None = None,
    licensed_end_sec: float | None = None,
    offset_sec: float | None = None,
) -> dict[str, Any]:
    if analysis_sr != ANALYSIS_SAMPLE_RATE:
        raise BgmKitError(
            "INVALID_SAMPLE_RATE",
            f"analysis_sr is locked to {ANALYSIS_SAMPLE_RATE} Hz (got {analysis_sr} Hz).",
        )
    channels, sr, decoder = decode_audio(path, analysis_sr=ANALYSIS_SAMPLE_RATE)
    n_samples = len(channels[0]) if channels else 0
    duration_sec = n_samples / sr if sr > 0 else 0.0

    # Use louder channel if phase-inverted so RMS curve doesn't cancel
    if len(channels) >= 2:
        r0 = _rms(channels[0])
        r1 = _rms(channels[1])
        mono_naive = [0.5 * (a + b) for a, b in zip(channels[0], channels[1])]
        if _rms(mono_naive) < 0.5 * max(r0, r1) and max(r0, r1) > 1e-6:
            mono = channels[0] if r0 >= r1 else channels[1]
        else:
            mono = mono_naive
    else:
        mono = channels[0]

    req_offset = float(offset_sec) if offset_sec is not None else 0.0
    if offset_sec is not None:
        validate_offset_and_duration(duration_sec, req_offset, target_duration_sec)

    search_start = max(req_offset, float(licensed_start_sec or 0.0))
    search_end = min(duration_sec, float(licensed_end_sec)) if licensed_end_sec is not None else duration_sec
    if search_start >= search_end - 1e-6:
        raise BgmKitError(
            "OFFSET_OUT_OF_RANGE",
            f"Search bounds [{search_start:.3f}s, {search_end:.3f}s] invalid for duration {duration_sec:.3f}s.",
        )
    remaining = search_end - search_start
    if target_duration_sec is not None:
        if target_duration_sec <= 0 or target_duration_sec > remaining + 1e-6:
            raise BgmKitError(
                "OFFSET_OUT_OF_RANGE",
                f"target_duration_sec ({target_duration_sec:.3f}s) exceeds remaining bounds ({remaining:.3f}s).",
                {"search_start_sec": search_start, "search_end_sec": search_end, "target_duration_sec": target_duration_sec},
            )
        eff_target = float(target_duration_sec)
    else:
        eff_target = min(8.0, remaining)

    win_len = max(1, int(round(0.200 * sr)))
    hop = max(1, int(round(0.100 * sr)))
    start_idx = int(round(search_start * sr))
    end_idx = int(round(search_end * sr))
    times: list[float] = []
    rms_db_curve: list[float] = []
    for pos in range(start_idx, max(start_idx + 1, end_idx - win_len + 1), hop):
        seg = mono[pos : min(end_idx, pos + win_len)]
        times.append(pos / sr)
        rms_db_curve.append(_db(_rms(seg)))

    if not rms_db_curve:
        return {
            "ok": True,
            "hook_start_sec": round(search_start, 3),
            "hook_end_sec": round(search_end, 3),
            "confidence": "low",
            "requires_manual_listen": True,
            "decoder": decoder,
            "analysis_sr": sr,
            "source_timeline": {"duration_sec": round(duration_sec, 3), "start_sec": round(search_start, 3), "end_sec": round(search_end, 3)},
            "video_timeline_offset_sec": round(video_timeline_offset_sec, 3),
            "licensed_bounds": {"start_sec": round(search_start, 3), "end_sec": round(search_end, 3)},
        }

    e_min = min(rms_db_curve)
    e_max = max(rms_db_curve)
    dyn_range = e_max - e_min
    norm_e = [(v - e_min) / max(dyn_range, 1e-6) for v in rms_db_curve]
    onsets = [0.0] + [max(0.0, rms_db_curve[i] - rms_db_curve[i - 1]) / max(dyn_range, 1e-6) for i in range(1, len(rms_db_curve))]

    span_frames = max(1, int(round(eff_target / 0.100)))
    scores: list[float] = []
    for i in range(max(1, len(norm_e) - span_frames + 1)):
        seg_e = sum(norm_e[i : i + span_frames]) / span_frames
        onset_bonus = max(onsets[i : min(len(onsets), i + 3)])
        scores.append(0.70 * seg_e + 0.30 * onset_bonus)

    best_i = max(range(len(scores)), key=lambda idx: scores[idx])
    best_score = scores[best_i]
    med_score = _percentile(scores, 50.0)
    contrast = best_score - med_score
    hook_start = times[best_i]
    hook_end = min(search_end, hook_start + eff_target)

    if dyn_range >= 8.0 and contrast >= 0.25:
        confidence = "high"
    elif dyn_range >= 4.0 and contrast >= 0.12:
        confidence = "medium"
    else:
        confidence = "low"

    return {
        "ok": True,
        "hook_start_sec": round(hook_start, 3),
        "hook_end_sec": round(hook_end, 3),
        "confidence": confidence,
        "requires_manual_listen": confidence == "low",
        "energy_dynamic_range_db": round(dyn_range, 2),
        "contrast_score": round(contrast, 3),
        "decoder": decoder,
        "analysis_sr": sr,
        "source_timeline": {
            "duration_sec": round(duration_sec, 3),
            "start_sec": round(hook_start, 3),
            "end_sec": round(hook_end, 3),
        },
        "video_timeline_offset_sec": round(video_timeline_offset_sec, 3),
        "licensed_bounds": {
            "start_sec": round(search_start, 3),
            "end_sec": round(search_end, 3),
        },
    }


def scaffold_files(out_dir: Path, kind: str = "all") -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    if kind in ("all", "catalog"):
        p = out_dir / "bgm_catalog.json"
        if not p.exists():
            write_json_atomic(
                p,
                {
                    "schema_version": SCHEMA_VERSION,
                    "freshness_window_hours": FRESHNESS_WINDOW_HOURS,
                    "tracks": [],
                },
            )
            written.append(str(p))
    if kind in ("all", "allocation", "ledger"):
        p = out_dir / "bgm_ledger.json"
        if not p.exists():
            write_json_atomic(
                p,
                {
                    "schema_version": SCHEMA_VERSION,
                    "cross_account_cooldown_hours": DEFAULT_CROSS_ACCOUNT_COOLDOWN_HOURS,
                    "history_records": [],
                    "reservations": [],
                },
            )
            written.append(str(p))
    return {"ok": True, "written": written, "out_dir": str(out_dir)}


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def _emit(data: dict[str, Any], exit_code: int = 0) -> int:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Provider-agnostic BGM sourcing, anti-repeat, hook & QA CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("env", help="Report runtime environment, optional deps, and locked defaults.")

    p_aud = sub.add_parser("audit-catalog", help="Validate catalog JSON schema, freshness (168h), licenses, and QA flags.")
    p_aud.add_argument("--catalog", required=True, type=Path)
    p_aud.add_argument("--now", default=None, help="Optional ISO-8601 tz-aware timestamp override.")
    p_aud.add_argument("--strict", action="store_true")

    p_pick = sub.add_parser("pick", help="Select (and optionally reserve/commit) one eligible track with anti-repeat.")
    p_pick.add_argument("--catalog", required=True, type=Path)
    p_pick.add_argument("--ledger", required=True, type=Path)
    p_pick.add_argument("--account", required=True)
    p_pick.add_argument("--usage", default="organic_direct_mix", choices=USAGE_CONTEXTS)
    p_pick.add_argument("--tier", type=int, choices=(1, 2, 3), default=None)
    p_pick.add_argument("--role", choices=TRACK_ROLES, default=None)
    p_pick.add_argument("--mood", default=None)
    p_pick.add_argument("--has-vocals", default=None, choices=("true", "false"))
    p_pick.add_argument("--offset-sec", type=float, default=0.0)
    p_pick.add_argument("--duration-sec", type=float, default=None)
    p_pick.add_argument("--allow-loop", action="store_true")
    p_pick.add_argument("--include-holiday", action="store_true")
    p_pick.add_argument("--request-id", default=None)
    p_pick.add_argument("--clean-mix-path", default=None)
    p_pick.add_argument("--seed", default=None)
    p_pick.add_argument("--cooldown-hours", type=float, default=None)
    p_pick.add_argument("--reserve", action="store_true")
    p_pick.add_argument("--commit", action="store_true")
    p_pick.add_argument("--now", default=None)

    p_bat = sub.add_parser("allocate-batch", help="Atomically allocate a batch under a single exclusive lock.")
    p_bat.add_argument("--catalog", required=True, type=Path)
    p_bat.add_argument("--ledger", required=True, type=Path)
    p_bat.add_argument("--requests", required=True, type=Path, help="JSON file containing a list of request objects.")
    p_bat.add_argument("--seed", default=None)
    p_bat.add_argument("--commit", action="store_true")
    p_bat.add_argument("--dry-run", action="store_true")
    p_bat.add_argument("--now", default=None)

    p_tr = sub.add_parser("transition", help="Advance reservation lifecycle (reserved -> committed -> published | released).")
    p_tr.add_argument("--ledger", required=True, type=Path)
    p_tr.add_argument("--reservation-id", default=None)
    p_tr.add_argument("--request-id", default=None)
    p_tr.add_argument("--account", default=None)
    p_tr.add_argument("--to", required=True, choices=("committed", "published", "released"))
    p_tr.add_argument("--now", default=None)

    p_hk = sub.add_parser("detect-hook", help="Find candidate hook start using RMS envelope + onset contrast.")
    p_hk.add_argument("--audio", required=True, type=Path)
    p_hk.add_argument("--sr", type=int, default=ANALYSIS_SAMPLE_RATE)
    p_hk.add_argument("--target-duration-sec", type=float, default=8.0)
    p_hk.add_argument("--video-offset-sec", type=float, default=0.0)
    p_hk.add_argument("--licensed-start", type=float, default=None)
    p_hk.add_argument("--licensed-end", type=float, default=None)
    p_hk.add_argument("--offset-sec", type=float, default=None)

    p_mix = sub.add_parser("mix-check", help="Run calibrated audio QA (mono fold loss, mono copy, pure tone, 45ms beep).")
    p_mix.add_argument("--audio", required=True, type=Path)
    p_mix.add_argument("--role", required=True, choices=TRACK_ROLES)
    p_mix.add_argument("--stage", default="raw", choices=("raw", "final_mix", "post_aac"))
    p_mix.add_argument("--sr", type=int, default=ANALYSIS_SAMPLE_RATE)
    p_mix.add_argument("--has-vocals", default=None, choices=("true", "false"))
    p_mix.add_argument("--offset-sec", type=float, default=0.0)
    p_mix.add_argument("--duration-sec", type=float, default=None)
    p_mix.add_argument("--allow-loop", action="store_true")

    p_sc = sub.add_parser("scaffold", help="Create empty starter catalog and ledger JSON files.")
    p_sc.add_argument("--out-dir", required=True, type=Path)
    p_sc.add_argument("--kind", default="all", choices=("all", "catalog", "allocation", "ledger"))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "env":
            return _emit(probe_env(), 0)
        if args.command == "audit-catalog":
            cat = load_json_strict(args.catalog.read_text(encoding="utf-8"))
            res = audit_catalog(cat, now=utc_now(args.now), strict=args.strict)
            return _emit(res, 0 if res["ok"] else 1)
        if args.command == "pick":
            req: dict[str, Any] = {
                "account_id": args.account,
                "usage_context": args.usage,
                "tier": args.tier,
                "role": args.role,
                "mood": args.mood,
                "offset_sec": args.offset_sec,
                "target_duration_sec": args.duration_sec,
                "allow_loop": args.allow_loop,
                "include_holiday": args.include_holiday,
                "request_id": args.request_id,
                "clean_mix_path": args.clean_mix_path,
                "seed": args.seed,
                "reserve": args.reserve,
                "commit": args.commit,
            }
            if args.has_vocals is not None:
                req["has_vocals"] = args.has_vocals == "true"
            if args.cooldown_hours is not None:
                req["cross_account_cooldown_hours"] = args.cooldown_hours
            res = pick_track(args.catalog, args.ledger, req, now=utc_now(args.now))
            return _emit(res, 0)
        if args.command == "allocate-batch":
            reqs = load_json_strict(args.requests.read_text(encoding="utf-8"))
            res = allocate_batch(
                args.catalog,
                args.ledger,
                reqs,
                now=utc_now(args.now),
                seed=args.seed,
                commit=args.commit,
                dry_run=args.dry_run,
            )
            return _emit(res, 0)
        if args.command == "transition":
            res = transition_reservation(
                args.ledger,
                reservation_id=args.reservation_id,
                request_id=args.request_id,
                account_id=args.account,
                target_status=args.to,
                now=utc_now(args.now),
            )
            return _emit(res, 0)
        if args.command == "detect-hook":
            res = detect_hook_candidate(
                args.audio,
                analysis_sr=args.sr,
                target_duration_sec=args.target_duration_sec,
                video_timeline_offset_sec=args.video_offset_sec,
                licensed_start_sec=args.licensed_start,
                licensed_end_sec=args.licensed_end,
                offset_sec=args.offset_sec,
            )
            return _emit(res, 0)
        if args.command == "mix-check":
            hv = None if args.has_vocals is None else (args.has_vocals == "true")
            res = analyze_audio_mix(
                args.audio,
                role=args.role,
                stage=args.stage,
                analysis_sr=args.sr,
                has_vocals=hv,
                offset_sec=args.offset_sec,
                target_duration_sec=args.duration_sec,
                allow_loop=args.allow_loop,
            )
            return _emit(res, 0 if res["ok"] else 1)
        if args.command == "scaffold":
            return _emit(scaffold_files(args.out_dir, kind=args.kind), 0)
    except BgmKitError as exc:
        return _emit(exc.to_dict(), 2)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        return _emit({"ok": False, "error_code": "IO_OR_PARSE_ERROR", "message": str(exc)}, 2)
    return 1


if __name__ == "__main__":
    sys.exit(main())
