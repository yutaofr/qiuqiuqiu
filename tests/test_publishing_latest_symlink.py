from __future__ import annotations

from pathlib import Path

from qqq_cycle.ops.publishing import _write_latest


def test_write_latest_never_writes_through_symlink_into_history(tmp_path: Path) -> None:
    # Regression: cycle_snapshot_latest.json was a symlink into history/, so
    # publishing 2026-11-27 overwrote the immutable 2026-05-01 history file.
    history = tmp_path / "history"
    history.mkdir()
    immutable = history / "cycle_snapshot_2026-05-01__run_x.json"
    immutable.write_text('{"week_end": "2026-05-01"}', encoding="utf-8")
    latest = tmp_path / "cycle_snapshot_latest.json"
    latest.symlink_to(Path("history") / immutable.name)

    _write_latest(latest, '{"week_end": "2026-11-27"}')

    assert immutable.read_text(encoding="utf-8") == '{"week_end": "2026-05-01"}'
    assert not latest.is_symlink()
    assert latest.read_text(encoding="utf-8") == '{"week_end": "2026-11-27"}'
