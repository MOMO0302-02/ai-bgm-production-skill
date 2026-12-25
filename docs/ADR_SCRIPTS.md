# Script Architecture Decision Records (ADRs)

Extracted from inline comments in `skill/ai-bgm-production/scripts/bgm_kit.py` to keep production code concise while preserving non-obvious concurrency, policy, and DSP invariants.

## `bgm_kit.py`

### ADR-B01: Check PID liveness before acquiring reaper lock during stale-lock recovery
- **Location**: `_try_break_dead_lock`
- **Decision**: Call `pid_checker(lock_pid)` before creating/acquiring the short-lived `.reaper` lock and before the final inode/token verification and tombstone rename.
- **Rationale**: Prevents a slow or mocked PID check from racing right before lock removal.

### ADR-B02: No-overwrite atomic restore on concurrent lock replacement
- **Location**: `_try_break_dead_lock` (tombstone mismatch branch)
- **Decision**: When the renamed tombstone's inode or token does not match the expected dead lock, restore via `os.link(tombstone, lock_path)` (ignoring `FileExistsError`) instead of `os.rename`.
- **Rationale**: Ensures a newer live lock created concurrently at `lock_path` is never overwritten.

### ADR-B03: `organic_direct_mix` license gate
- **Location**: `_usage_allows_track`
- **Decision**: `organic_direct_mix` is the only usage context that allows both `commercial_cleared` and `organic_trending` tracks (the latter carrying risk metadata and requiring `clean_mix_path` tracking). Paid/Spark contexts require `commercial_cleared` and `spark_ads_eligible is True`.
- **Rationale**: Keeps organic remix flexibility strictly isolated from paid/commercial compliance gates.

### ADR-B04: Permanent same-account no-repeat
- **Location**: `_build_exclusion_sets`
- **Decision**: Rows belonging to the same canonicalized account (`committed`, `published`, or `reserved`) never expire by age (no 72h TTL).
- **Rationale**: Guarantees strict per-account no-repeat across the ledger lifetime.

### ADR-B05: Fail-closed cross-account cooldown on missing/invalid timestamps
- **Location**: `_build_exclusion_sets`
- **Decision**: Any active cross-account row with a missing or unparseable timestamp is treated as still inside the cooldown window (`in_cooldown = True`).
- **Rationale**: Prevents accidental track collisions caused by malformed ledger timestamps.

### ADR-B06: Re-verify live catalog eligibility and `clean_mix_path` on idempotent replay/commit
- **Location**: allocation/reservation replay handler
- **Decision**: Before replaying or committing an existing `request_id`, re-check that the track still exists in the catalog, passes `_usage_allows_track`, carries a non-empty `clean_mix_path` (for `organic_trending` in `organic_direct_mix`), and passes current QA review gates.
- **Rationale**: Prevents stale reservations from bypassing newly revoked licenses or QA downgrades.

### ADR-B07: Hard-cap Tier 1 freshness window at 168 hours
- **Location**: catalog allocation freshness calculation
- **Decision**: Clamp `catalog.get("freshness_window_hours")` with `min(raw_freshness, FRESHNESS_WINDOW_HOURS)` (`168.0`).
- **Rationale**: Untrusted catalog metadata must not inflate the Tier 1 trending freshness ceiling.

### ADR-B08: Manual RIFF chunk parsing for IEEE float WAV support
- **Location**: `_read_wav_stdlib`
- **Decision**: Parse RIFF chunks directly instead of relying solely on stdlib `wave`.
- **Rationale**: Python's stdlib `wave` module only reads PCM (`audio_format == 1`), whereas manual RIFF parsing also supports IEEE 32-bit float (`audio_format == 3`).

### ADR-B09: Iterative Cooley-Tukey radix-2 FFT
- **Location**: `_fft_radix2`
- **Decision**: Implement FFT iteratively with bit-reversal rather than recursively.
- **Rationale**: Faster in pure Python and avoids recursion-depth errors on large buffers.

### ADR-B10: Chunked overlap-pad FFT oversampling for memory-bounded true peak
- **Location**: `_compute_true_peak_4x` (NumPy path)
- **Decision**: Process channels in overlapping `8192`-sample chunks with `64`-sample pads on each side, keeping only the inner upsampled region.
- **Rationale**: Keeps peak memory bounded on long audio files while eliminating chunk-boundary ringing artifacts.

### ADR-B11: Pure-Python 12-tap Hann-windowed sinc 4x interpolator
- **Location**: `_compute_true_peak_4x` (stdlib fallback path)
- **Decision**: Evaluate inter-sample peaks at phases `0.25`, `0.50`, and `0.75` using a normalized 12-tap Hann-windowed sinc kernel whenever NumPy is unavailable.
- **Rationale**: Preserves zero-required-dependency true-peak estimation without external DSP libraries.

### ADR-B12: Include trailing window overlap in short-beep burst duration
- **Location**: `detect_short_beeps`
- **Decision**: Compute `dur_ms = (j - i) * hop_ms + (frame_len / sr) * 1000.0 * 0.5`.
- **Rationale**: Accounts for the overlapping trailing analysis window so short tonal bursts are not systematically under-measured.

### ADR-B13: Measure native-rate sample peak and 4x true peak before resampling
- **Location**: `analyze_audio_mix`
- **Decision**: Compute `peak_dbfs_native` and `true_peak_dbtp_native` on `orig_channels` at `orig_sr` before resampling to `ANALYSIS_SAMPLE_RATE` (`44100` Hz).
- **Rationale**: Resampling alters inter-sample peaks and can either clip or attenuate the original master's true peak.

### ADR-B14: Avoid `(L+R)/2` fold-down on phase-inverted audio
- **Location**: `analyze_audio_mix` (`lr_corr < -0.2`) and `detect_hook_candidate`
- **Decision**: When stereo channels exhibit anti-phase correlation/cancellation, analyze the louder individual channel instead of averaging `(L+R)/2`.
- **Rationale**: Averaging anti-phase channels cancels signal energy, hiding pure-tone/beep defects during spectral QA and collapsing the RMS hook-detection curve.
