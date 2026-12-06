from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qqq_cycle.backtest.real_replay import RealReplayConfig, run_real_replay


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Refresh macro staging and real state replay.")
    parser.add_argument(
        "--require-complete",
        action="store_true",
        help="Exit non-zero if any required macro source fails or staging is degraded.",
    )
    args = parser.parse_args(argv)

    # Use today's date as the default end to capture latest FRED/GPR data.
    today = datetime.now().strftime("%Y-%m-%d")

    # QQQ macro price source is required for full state calculations.
    # Note: run_real_replay will use this to populate the QQQ column in staging.
    # If the file doesn't exist yet, it will be missing in the first run.
    qqq_macro_path = ROOT / "cache" / "real_replay" / "raw" / "qqq_macro_captured.csv"

    result = run_real_replay(
        RealReplayConfig(
            cache_root=ROOT / "cache" / "real_replay",
            output_dir=ROOT / "outputs" / "replay" / "real",
            end=today,
            qqq_price_csv=qqq_macro_path if qqq_macro_path.exists() else None,
        )
    )
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    missing_sources = list(manifest.get("missing_sources") or [])
    source_errors = dict(manifest.get("source_errors") or {})
    print(f"mode={result.mode}")
    print(f"manifest={result.manifest_path}")
    print(f"weekly_replay={result.weekly_replay_path}")
    if missing_sources:
        print(f"missing_sources={','.join(missing_sources)}")
    if source_errors:
        print(f"source_errors={json.dumps(source_errors, sort_keys=True)}")

    if args.require_complete and (result.mode != "state_stress_only" or missing_sources):
        print(
            f"ERROR: macro staging incomplete (mode={result.mode}, "
            f"missing_sources={missing_sources}, source_errors={source_errors})",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
