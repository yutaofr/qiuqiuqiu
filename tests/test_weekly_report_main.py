from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _write_phase14_snapshot(base: Path, week_end: str = "2026-04-24") -> Path:
    path = base / "outputs" / "phase14" / "cycle_snapshot_latest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "week_end": week_end,
                "mode": "degraded",
                "backfill_mode": None,
                "strict_gate_passed": False,
                "micro_state_frozen": True,
                "h_t": None,
                "rho_t": None,
                "k_hat_t": None,
                "s_t": None,
                "source_hash": "phase14hash",
            }
        ),
        encoding="utf-8",
    )
    return path


def _write_phase15_summary(base: Path, week_end: str = "2026-04-24") -> Path:
    path = base / "outputs" / "phase15" / "execution_sandbox_summary_latest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "week_end": week_end,
                "paper_only": True,
                "broker_submission_allowed": False,
                "signal_eligible": False,
                "execution_allowed": False,
                "orders_count": 0,
                "reason": "degraded_backfill_signal",
            }
        ),
        encoding="utf-8",
    )
    return path


def test_main_writes_valid_json_and_keeps_stdout_clean(tmp_path: Path) -> None:
    _write_phase14_snapshot(tmp_path)
    _write_phase15_summary(tmp_path)
    output_path = tmp_path / "weekly_report.json"

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "src" / "main.py"),
            "--week-end",
            "2026-04-24",
            "--output",
            str(output_path),
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["week_end"] == "2026-04-24"
    assert payload["phase15"]["paper_only"] is True
    assert payload["phase15"]["broker_submission_allowed"] is False
    assert payload["phase14"]["snapshot_path"].endswith("outputs/phase14/cycle_snapshot_latest.json")
    assert "{" not in result.stdout
    assert "phase15" not in result.stdout


def test_main_missing_phase15_summary_fails_cleanly(tmp_path: Path) -> None:
    _write_phase14_snapshot(tmp_path)
    output_path = tmp_path / "weekly_report.json"

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "src" / "main.py"),
            "--week-end",
            "2026-04-24",
            "--output",
            str(output_path),
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert not output_path.exists()
    assert "scripts/run_phase15_sandbox.py" in result.stderr


def _run_main(tmp_path: Path, week_end: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    import os

    env = {k: v for k, v in os.environ.items() if k != "WEEKLY_ALLOW_STALE_UPSTREAM"}
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(ROOT / "src" / "main.py"), "--week-end", week_end,
         "--output", str(tmp_path / "weekly_report.json")],
        cwd=tmp_path, check=False, capture_output=True, text=True, env=env,
    )


def test_main_refuses_stale_phase14_snapshot(tmp_path: Path) -> None:
    # Regression: 2026-11-27 digest silently reused the 2026-05-01 snapshot.
    _write_phase14_snapshot(tmp_path, week_end="2026-05-01")
    _write_phase15_summary(tmp_path, week_end="2026-11-27")

    result = _run_main(tmp_path, "2026-11-27")

    assert result.returncode == 3, result.stderr
    assert not (tmp_path / "weekly_report.json").exists()
    assert "stale upstream: phase14" in result.stderr
    assert "2026-05-01" in result.stderr


def test_main_refuses_future_phase14_snapshot(tmp_path: Path) -> None:
    # Using a newer snapshot for an older week would be look-ahead.
    _write_phase14_snapshot(tmp_path, week_end="2026-11-27")
    _write_phase15_summary(tmp_path, week_end="2026-05-01")

    result = _run_main(tmp_path, "2026-05-01")

    assert result.returncode == 3, result.stderr
    assert "stale upstream: phase14" in result.stderr


def test_main_refuses_stale_phase15_summary(tmp_path: Path) -> None:
    _write_phase14_snapshot(tmp_path, week_end="2026-11-27")
    _write_phase15_summary(tmp_path, week_end="2026-05-01")

    result = _run_main(tmp_path, "2026-11-27")

    assert result.returncode == 3, result.stderr
    assert "stale upstream: phase15" in result.stderr


def test_main_uses_history_snapshot_for_requested_week(tmp_path: Path) -> None:
    _write_phase14_snapshot(tmp_path, week_end="2026-11-27")
    _write_phase15_summary(tmp_path, week_end="2026-11-20")
    hist = tmp_path / "outputs" / "phase14" / "history"
    hist.mkdir(parents=True)
    (hist / "cycle_snapshot_2026-11-20__run_2026-11-21T00-00-00Z.json").write_text(
        json.dumps({"week_end": "2026-11-20", "mode": "strict"}), encoding="utf-8")

    result = _run_main(tmp_path, "2026-11-20")

    assert result.returncode == 0, result.stderr
    payload = json.loads((tmp_path / "weekly_report.json").read_text(encoding="utf-8"))
    assert "cycle_snapshot_2026-11-20__run_" in payload["phase14"]["snapshot_path"]


def test_main_allow_stale_env_restores_legacy_fallback(tmp_path: Path) -> None:
    _write_phase14_snapshot(tmp_path, week_end="2026-05-01")
    _write_phase15_summary(tmp_path, week_end="2026-05-01")

    result = _run_main(tmp_path, "2026-11-27", {"WEEKLY_ALLOW_STALE_UPSTREAM": "1"})

    assert result.returncode == 0, result.stderr
