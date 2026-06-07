#!/usr/bin/env python3
"""Side-by-side v1/v2 prompt comparison harness.

DEVELOPER AID — never sends to Discord, never modifies engine artifacts.
Requires `agy` (Claude CLI) to be available on PATH or via AGY_CMD env var.

NOTE: this harness compares the Claude v1 vs v2 *prompts*. To compare the
production AI *engines* (codex_orchestrated vs claude), run
run_weekly_orchestration.sh with WEEKLY_AI_ENGINE set and --output-dir to an
isolated dir (see docs/weekly_digest_operator_manual.md, "AI Engine Selection").

What it does
------------
For each historical week_end date:
  1. Reads the sanitized weekly report from outputs/weekly/<week>/run_status.json.
  2. (Optionally) rebuilds the briefing pack for that week using the current adapters.
  3. Runs `agy` against conductor/weekly_deduction.md (v1 prompt).
  4. Runs `agy` against conductor/weekly_deduction_v2.md (v2 prompt, requires briefing).
  5. Writes a side-by-side diff to scratch/prompt_comparison_<timestamp>.md.

Selecting fixture weeks (Phase G)
----------------------------------
The three historical weeks in outputs/weekly/ are:

  2026-04-24  — earliest available week
  2026-05-01  — mid-sample week
  2026-05-15  — most recent (agy output available)

Before running Phase G golden tests, pick one week per regime:
  - Overheating    (high s_t, low h_t, engine aggressive long)
  - Correction     (low s_t, high h_t OR rho_t, engine reducing exposure)
  - Fragile-trending (moderate s_t, elevated h_t, regime 3-4 boundary)

Examine each run_status.json and the v1 agy outputs before committing to these
three as Phase G fixtures.  The domain expert should sign off on the regime labels
before the fixture weeks are locked (per design §2 — "Three fixture weeks").

Usage
-----
  # Auto-discover all weeks in outputs/weekly/:
  python scripts/compare_prompts_offline.py

  # Specific weeks only:
  python scripts/compare_prompts_offline.py --weeks 2026-04-24 2026-05-15

  # Rebuild briefings from current adapters (network required):
  python scripts/compare_prompts_offline.py --rebuild-briefing

  # Dry-run: show what would be compared without calling agy:
  python scripts/compare_prompts_offline.py --dry-run

  # Custom output location:
  python scripts/compare_prompts_offline.py --output-dir /tmp/cmp

Environment
-----------
  AGY_CMD          Path/invocation for the agy CLI  (default: "agy")
  AGY_TIMEOUT      Seconds per agy call             (default: 180)
  FRED_API_KEY     Required if --rebuild-briefing is used
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

# ── Project root ──────────────────────────────────────────────────────────────
_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT))


# ── Constants ─────────────────────────────────────────────────────────────────

_WEEKLY_DIR = _ROOT / "outputs" / "weekly"
_SCRATCH_DIR = _ROOT / "scratch"
_V1_PROMPT = _ROOT / "conductor" / "weekly_deduction.md"
_V2_PROMPT = _ROOT / "conductor" / "weekly_deduction_v2.md"
_FETCH_BRIEFING_SCRIPT = _ROOT / "scripts" / "fetch_weekly_briefing.py"
_SECTION_SEP = "\n\n---\n\n"


# ── Result containers ─────────────────────────────────────────────────────────

class WeekComparison(NamedTuple):
    week_end: str
    sanitized_path: str
    briefing_path: str | None       # None if unavailable
    v1_output: str                  # markdown or error message
    v2_output: str                  # markdown or error message
    v1_ok: bool
    v2_ok: bool


# ── Briefing helper ───────────────────────────────────────────────────────────

def _find_or_build_briefing(
    week_end: str,
    week_dir: Path,
    *,
    rebuild: bool,
    dry_run: bool,
) -> Path | None:
    """Return path to briefing.json for this week, building it if needed.

    Looks first in outputs/weekly/<week>/briefing.json.  If not found and
    --rebuild-briefing is set, calls fetch_weekly_briefing.py.
    """
    cached = week_dir / "briefing.json"
    if cached.exists() and not rebuild:
        return cached

    if dry_run:
        print(f"  [dry-run] would build briefing for {week_end}")
        return None

    if not _FETCH_BRIEFING_SCRIPT.exists():
        print(f"  [warn] {_FETCH_BRIEFING_SCRIPT} not found; skipping briefing build")
        return None

    print(f"  [briefing] building for {week_end} …", flush=True)
    result = subprocess.run(
        [sys.executable, str(_FETCH_BRIEFING_SCRIPT),
         "--week-end", week_end, "--output", str(cached)],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        print(f"  [warn] briefing build failed:\n{result.stderr[:400]}")
        return None
    return cached


# ── agy invocation ─────────────────────────────────────────────────────────────

def _build_v1_trigger(sanitized_path: str, week_end: str) -> str:
    return "\n".join([
        f"Perform the weekly QQQ cycle-state deduction for week-end {week_end}.",
        "",
        "Read your full instructions from conductor/weekly_deduction.md.",
        "",
        f"The sanitized weekly report is at {sanitized_path} (absolute path).",
        "",
        "Output your analysis as markdown directly to stdout.",
    ])


def _build_v2_trigger(
    sanitized_path: str,
    briefing_path: str,
    week_end: str,
    override_out: str,
) -> str:
    return "\n".join([
        f"Perform the weekly QQQ cycle-state deduction for week-end {week_end}.",
        "",
        "Read your full instructions from conductor/weekly_deduction_v2.md.",
        "",
        f"Inputs:",
        f"  - Sanitized weekly report:  {sanitized_path}",
        f"  - Research briefing pack:   {briefing_path}",
        "",
        f"Write your markdown analysis to stdout.",
        f"Write the structured consultant_override.json sidecar to: {override_out}",
    ])


def _run_agy(
    trigger_text: str,
    *,
    agy_cmd: str,
    timeout: int,
    dry_run: bool,
    label: str,
) -> tuple[str, bool]:
    """Run agy with *trigger_text* and return (output, ok).

    In dry-run mode, returns a placeholder without calling agy.
    """
    if dry_run:
        return f"[dry-run: {label} output placeholder]", True

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".md", delete=False, encoding="utf-8"
    ) as fh:
        fh.write(trigger_text)
        trigger_path = fh.name

    try:
        result = subprocess.run(
            [agy_cmd, trigger_path],
            capture_output=True, text=True, timeout=timeout,
        )
        ok = result.returncode == 0 and bool(result.stdout.strip())
        output = result.stdout.strip() if ok else (
            f"[{label} FAILED — exit {result.returncode}]\n"
            f"{result.stderr[:600]}"
        )
        return output, ok
    except subprocess.TimeoutExpired:
        return f"[{label} TIMED OUT after {timeout}s]", False
    except FileNotFoundError:
        return f"[{label} ERROR: agy command {agy_cmd!r} not found on PATH]", False
    finally:
        Path(trigger_path).unlink(missing_ok=True)


# ── Per-week comparison ────────────────────────────────────────────────────────

def _compare_week(
    week_end: str,
    *,
    agy_cmd: str,
    timeout: int,
    rebuild_briefing: bool,
    dry_run: bool,
    tmp_dir: Path,
) -> WeekComparison:
    week_dir = _WEEKLY_DIR / week_end
    status_file = week_dir / "run_status.json"

    if not status_file.exists():
        return WeekComparison(
            week_end=week_end,
            sanitized_path="",
            briefing_path=None,
            v1_output=f"[skip: no run_status.json in {week_dir}]",
            v2_output=f"[skip: no run_status.json in {week_dir}]",
            v1_ok=False, v2_ok=False,
        )

    status = json.loads(status_file.read_text(encoding="utf-8"))
    sanitized_path = status.get("sanitized_json", "")

    if not sanitized_path or not Path(sanitized_path).exists():
        return WeekComparison(
            week_end=week_end,
            sanitized_path=sanitized_path,
            briefing_path=None,
            v1_output=f"[skip: sanitized_json not found at {sanitized_path!r}]",
            v2_output=f"[skip: sanitized_json not found at {sanitized_path!r}]",
            v1_ok=False, v2_ok=False,
        )

    # ── v1 ─────────────────────────────────────────────────────────────────────
    print(f"  [v1] running agy …", flush=True)
    v1_trigger = _build_v1_trigger(sanitized_path, week_end)
    v1_output, v1_ok = _run_agy(
        v1_trigger, agy_cmd=agy_cmd, timeout=timeout,
        dry_run=dry_run, label="v1",
    )

    # ── briefing (v2 prerequisite) ─────────────────────────────────────────────
    briefing_path = _find_or_build_briefing(
        week_end, week_dir, rebuild=rebuild_briefing, dry_run=dry_run,
    )

    # ── v2 ─────────────────────────────────────────────────────────────────────
    if briefing_path is None and not dry_run:
        v2_output = "[skip: no briefing.json available; run with --rebuild-briefing]"
        v2_ok = False
    else:
        override_out = str(tmp_dir / f"override_{week_end}.json")
        briefing_str = str(briefing_path) if briefing_path else "/dev/null"
        print(f"  [v2] running agy …", flush=True)
        v2_trigger = _build_v2_trigger(
            sanitized_path, briefing_str, week_end, override_out,
        )
        v2_output, v2_ok = _run_agy(
            v2_trigger, agy_cmd=agy_cmd, timeout=timeout,
            dry_run=dry_run, label="v2",
        )

    return WeekComparison(
        week_end=week_end,
        sanitized_path=sanitized_path,
        briefing_path=str(briefing_path) if briefing_path else None,
        v1_output=v1_output,
        v2_output=v2_output,
        v1_ok=v1_ok,
        v2_ok=v2_ok,
    )


# ── Markdown report ────────────────────────────────────────────────────────────

def _render_report(comparisons: list[WeekComparison], *, agy_cmd: str) -> str:
    ts = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "# Prompt v1 vs v2 — Side-by-Side Comparison",
        "",
        f"**Generated:** {ts}",
        f"**agy cmd:** `{agy_cmd}`",
        f"**Weeks compared:** {len(comparisons)}",
        "",
        "---",
        "",
    ]

    for cmp in comparisons:
        v1_status = "✅" if cmp.v1_ok else "❌"
        v2_status = "✅" if cmp.v2_ok else "❌"
        briefing_note = (
            f"`{cmp.briefing_path}`" if cmp.briefing_path else "_not available_"
        )

        lines += [
            f"## Week: {cmp.week_end}",
            "",
            f"- **Sanitized report:** `{cmp.sanitized_path}`",
            f"- **Briefing pack:** {briefing_note}",
            "",
            f"### v1 Output {v1_status}",
            "",
            "```markdown",
            cmp.v1_output,
            "```",
            "",
            f"### v2 Output {v2_status}",
            "",
            "```markdown",
            cmp.v2_output,
            "```",
            "",
            "---",
            "",
        ]

    return "\n".join(lines)


# ── CLI ────────────────────────────────────────────────────────────────────────

def _discover_weeks() -> list[str]:
    if not _WEEKLY_DIR.exists():
        return []
    return sorted(
        d.name for d in _WEEKLY_DIR.iterdir()
        if d.is_dir() and (d / "run_status.json").exists()
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare v1 and v2 prompt outputs side-by-side (developer tool).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--weeks", nargs="*", metavar="YYYY-MM-DD",
        help="Week-end dates to compare. Defaults to all dates in outputs/weekly/.",
    )
    parser.add_argument(
        "--rebuild-briefing", action="store_true",
        help="Rebuild briefing.json from current adapters (requires network + FRED_API_KEY).",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would happen without calling agy.",
    )
    parser.add_argument(
        "--output-dir", default=str(_SCRATCH_DIR), metavar="DIR",
        help=f"Where to write the comparison markdown (default: {_SCRATCH_DIR}).",
    )
    parser.add_argument(
        "--timeout", type=int,
        default=int(os.environ.get("AGY_TIMEOUT", 180)),
        help="Seconds to wait for each agy call (default: 180).",
    )
    args = parser.parse_args(argv)

    agy_cmd = os.environ.get("AGY_CMD", "agy")
    weeks = args.weeks or _discover_weeks()

    if not weeks:
        print("ERROR: no weeks found in outputs/weekly/ and none specified via --weeks",
              file=sys.stderr)
        return 1

    print(f"Comparing {len(weeks)} week(s) using agy={agy_cmd!r}")
    print(f"  Weeks: {weeks}")

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    comparisons: list[WeekComparison] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for week_end in weeks:
            print(f"\n[{week_end}]")
            cmp = _compare_week(
                week_end,
                agy_cmd=agy_cmd,
                timeout=args.timeout,
                rebuild_briefing=args.rebuild_briefing,
                dry_run=args.dry_run,
                tmp_dir=tmp_dir,
            )
            comparisons.append(cmp)
            v1_tag = "ok" if cmp.v1_ok else "FAIL"
            v2_tag = "ok" if cmp.v2_ok else "FAIL"
            print(f"  v1={v1_tag}  v2={v2_tag}")

    ts_slug = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = output_dir / f"prompt_comparison_{ts_slug}.md"
    report = _render_report(comparisons, agy_cmd=agy_cmd)
    out_path.write_text(report, encoding="utf-8")

    print(f"\nComparison written to: {out_path}")
    n_ok = sum(1 for c in comparisons if c.v1_ok and c.v2_ok)
    print(f"Summary: {n_ok}/{len(comparisons)} weeks fully successful")
    return 0


if __name__ == "__main__":
    sys.exit(main())
