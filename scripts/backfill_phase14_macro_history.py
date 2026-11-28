#!/usr/bin/env python3
"""Backfill missing macro-only Phase 14 history snapshots without look-ahead.

Usage:
    python scripts/backfill_phase14_macro_history.py \\
        --seed-state-dir state/live_state_20260501 \\
        --start-after 2026-05-01 \\
        --end-week 2026-11-20

Behaviour:
    - Copies --seed-state-dir into an isolated temporary state directory so
      live state archives (state/live_state_*) and outputs/live/* are never
      mutated or duplicated.
    - Steps chronologically through weekly_inputs.csv in (start_after, end_week]
      with contracts=None (macro-only degraded mode, h_t=null, rho_t=null).
    - Publishes an immutable Phase 14 history snapshot for each week that does
      not already exist in outputs/phase14/history/, using real UTC publish
      timestamps (never fabricated historical timestamps).
    - Restores cycle_snapshot_latest.json and weekly_cycle_report_latest.md to
      the highest week_end present in outputs/phase14/history/.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sys
import tempfile

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qqq_cycle.config import load_config
from qqq_cycle.live.runtime import LiveRuntime
from qqq_cycle.ops.alerts import format_operational_sla_cutoff
from qqq_cycle.ops.publishing import (
    CycleSnapshot,
    _canonical_json,
    _write_latest,
    publish_from_live_summary_path,
    render_weekly_cycle_report,
)
from qqq_cycle.ops.regime_monitor import load_latest_snapshot_per_week


def _restore_latest_pointers(phase14_dir: Path) -> str:
    """Ensure *_latest artifacts match the highest week_end in history/."""

    history_dir = phase14_dir / "history"
    latest_view = load_latest_snapshot_per_week(history_dir)
    if latest_view.empty:
        raise RuntimeError(f"no snapshots found in {history_dir}")
    newest = latest_view.sort_values("week_end_ts", kind="mergesort").iloc[-1]
    payload = dict(newest["payload"])
    snapshot_json = _canonical_json(payload) + "\n"
    _write_latest(phase14_dir / "cycle_snapshot_latest.json", snapshot_json)

    snapshot_obj = CycleSnapshot(**payload)
    report_md = render_weekly_cycle_report(snapshot_obj)
    _write_latest(phase14_dir / "weekly_cycle_report_latest.md", report_md)
    return str(payload["week_end"])


def backfill_phase14_macro_history(
    *,
    seed_state_dir: Path,
    staging_csv: Path,
    phase14_dir: Path,
    start_after: str,
    end_week: str,
) -> list[str]:
    """Backfill missing macro-only Phase 14 history snapshots in chronological order."""

    if not seed_state_dir.exists():
        raise FileNotFoundError(f"seed state directory not found: {seed_state_dir}")
    manifest_path = seed_state_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"seed state manifest not found: {manifest_path}")
    seed_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    seed_week = str(seed_manifest.get("week_end") or "")
    if seed_week != start_after:
        raise ValueError(
            f"seed state manifest week_end ({seed_week!r}) does not match --start-after ({start_after!r})"
        )
    if not staging_csv.exists():
        raise FileNotFoundError(f"macro staging CSV not found: {staging_csv}")

    df = pd.read_csv(staging_csv, index_col=0, parse_dates=True).sort_index()
    weeks = [
        ts.strftime("%Y-%m-%d")
        for ts in df.index
        if start_after < ts.strftime("%Y-%m-%d") <= end_week
    ]
    if not weeks:
        return []

    history_dir = phase14_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    sla_cutoff = format_operational_sla_cutoff(load_config().ops)

    published: list[str] = []
    base_now = datetime.now(timezone.utc).replace(microsecond=0)

    with tempfile.TemporaryDirectory(prefix="phase14_macro_backfill_") as tmp:
        tmp_root = Path(tmp)
        tmp_state_dir = tmp_root / "state"
        tmp_live_out = tmp_root / "live"
        shutil.copytree(seed_state_dir, tmp_state_dir / "live_state_latest")

        runtime = LiveRuntime()
        for idx, week_end in enumerate(weeks):
            macro_row = df.loc[pd.Timestamp(week_end)]
            runtime.run_week(
                week_end=week_end,
                macro_row=macro_row,
                contracts=None,
                state_dir=tmp_state_dir,
                output_dir=tmp_live_out,
                backfill_mode=None,
                contract_source="none",
                strict_gate_passed=False,
            )
            existing = list(history_dir.glob(f"cycle_snapshot_{week_end}__run_*.json"))
            if existing:
                continue
            pub_ts = (base_now + timedelta(seconds=idx)).isoformat().replace("+00:00", "Z")
            publish_from_live_summary_path(
                summary_path=tmp_live_out / "live_run_summary.json",
                output_dir=phase14_dir,
                published_at=pub_ts,
                operational_sla_cutoff=sla_cutoff,
            )
            published.append(week_end)

    latest_week = _restore_latest_pointers(phase14_dir)
    print(f"published={len(published)} latest_pointer_week_end={latest_week}")
    return published


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed-state-dir", type=Path, required=True)
    parser.add_argument("--staging-csv", type=Path, default=Path("cache/real_replay/staging/weekly_inputs.csv"))
    parser.add_argument("--phase14-dir", type=Path, default=Path("outputs/phase14"))
    parser.add_argument("--start-after", required=True, help="Exclusive ISO week_end (e.g. 2026-05-01)")
    parser.add_argument("--end-week", required=True, help="Inclusive ISO week_end (e.g. 2026-11-20)")
    args = parser.parse_args(argv)

    weeks = backfill_phase14_macro_history(
        seed_state_dir=args.seed_state_dir,
        staging_csv=args.staging_csv,
        phase14_dir=args.phase14_dir,
        start_after=args.start_after,
        end_week=args.end_week,
    )
    print(json.dumps({"backfilled_weeks": weeks, "count": len(weeks)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
