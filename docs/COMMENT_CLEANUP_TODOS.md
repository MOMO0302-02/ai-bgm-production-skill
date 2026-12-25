# Comment Cleanup TODOs

Workarounds, legacy compatibility shims, and approximation notes extracted from inline comments in `skill/ai-bgm-production/scripts/bgm_kit.py` during comment pruning.

## `bgm_kit.py`

- **TODO-B01 (legacy ledger ID shim)**: In `_build_exclusion_sets`, legacy ledger rows are matched across four fields (`track_id`, `bgm_id`, `filename`, and filename stem). Migrate historical ledgers to canonical `track_id` + `sha256` and remove multi-field fallback mapping once legacy schemas are retired.
- **TODO-B02 (WAV header fallback)**: In `_read_wav_stdlib`, files missing valid `fmt ` / `data` chunk fields fall back to stdlib `wave.open`. Audit whether malformed/edge-case headers should emit an explicit warning or fail closed with `UNSUPPORTED_AUDIO` instead of silently falling back.
- **TODO-B03 (non-48 kHz K-weighting approximation)**: In `_estimate_lufs_and_peak`, K-weighting biquad coefficients are exact at `48000` Hz and use a bilinear-adapted approximation at other sample rates (including the locked `44100` Hz analysis rate). Benchmark deviation against ITU-R BS.1770 reference signals / FFmpeg `ebur128` and document or tighten tolerance bounds.
