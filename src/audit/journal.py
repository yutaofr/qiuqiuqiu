"""Append-only audit journal writer.

Each audit run appends exactly one JSON line to the journal file.
Existing lines are never modified (open mode 'a').

Journal entry format:
{
  "ts_utc":             "2026-05-15T20:30:00Z",
  "week_end":           "2026-05-15",
  "outcome":            "accepted" | "rejected",
  "failed_rules":       ["rule_name", ...],
  "audit_check_results": {
    "schema_validity": {"ok": true, "code": "", "detail": ""},
    "pit_compliance":  {"ok": true, "code": "", "detail": ""},
    ...
  }
}
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.audit.orchestrator import AuditResult


def make_journal_entry(
    *,
    week_end: str,
    audit_result: AuditResult,
    ts_utc: str | None = None,
) -> dict:
    """Build a journal entry dict from an AuditResult.

    Args:
        week_end:      ISO date string (e.g. "2026-05-15").
        audit_result:  Result from run_audit().
        ts_utc:        Optional ISO timestamp override (for deterministic tests).
                       Defaults to UTC now if not supplied.

    Returns:
        A plain dict ready for JSON serialisation.
    """
    if ts_utc is None:
        ts_utc = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    audit_check_results = {
        r.rule: {"ok": r.ok, "code": r.code, "detail": r.detail}
        for r in audit_result.all_results
    }

    return {
        "ts_utc": ts_utc,
        "week_end": week_end,
        "outcome": "accepted" if audit_result.ok else "rejected",
        "failed_rules": list(audit_result.failed_rules),
        "audit_check_results": audit_check_results,
    }


def write_journal_entry(path: Path | str, entry: dict) -> None:
    """Append *entry* as a single JSON line to *path*.

    - Creates the parent directory tree if absent.
    - Opens in append mode — never truncates or modifies existing lines.

    Args:
        path:   Destination file (string or Path).
        entry:  Dict produced by make_journal_entry().
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line)
