# Quarantined Phase 14 history snapshots

Moved out of `history/` on 2026-11-28 (not deleted; history stays immutable).

- `cycle_snapshot_2026-05-01__run_2026-05-02T22-27-42Z.json`: malformed publication
  (missing `published_at`, `source_hash`, `drift_flag`; `k_hat_t`/`s_t` null). Its presence
  made `load_snapshot_history` fail closed, so `run_phase14_ops.py` errored on every run
  after 2026-05-02 and `ops_status_summary` stayed frozen at week_end 2026-04-24 / BLOCK.
  The same week has valid later snapshots in `history/`.
- `cycle_snapshot_2026-05-01__run_2026-05-02T22-41-23Z.json`: same defect (missing `published_at`,
  `source_hash`, `drift_flag`). This was the target of the old `cycle_snapshot_latest.json` symlink
  that the 2026-11-06..11-27 digests silently reused.
