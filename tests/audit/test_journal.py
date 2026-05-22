"""Tests for the audit journal writer.

Journal invariants:
- Append-only: existing lines are NEVER modified.
- Each line is valid JSON with expected keys.
- Parent directory is created if absent.
- Two sequential appends produce exactly 2 lines.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.audit.journal import make_journal_entry, write_journal_entry
from src.audit.orchestrator import AuditResult


# ── Helpers ────────────────────────────────────────────────────────────────────

def _passing_result() -> AuditResult:
    from src.audit.rules import AuditCheckResult
    return AuditResult(
        ok=True,
        failed_rules=[],
        details={},
        all_results=tuple(
            AuditCheckResult(ok=True, rule=r)
            for r in [
                "schema_validity", "pit_compliance", "citation_completeness",
                "soft_cap", "sign_flip", "stance_coverage",
                "phantom_citation", "news_date_parse", "stance_action_consistency",
            ]
        ),
    )


def _failing_result() -> AuditResult:
    from src.audit.rules import AuditCheckResult
    all_results = []
    for r in [
        "schema_validity", "pit_compliance", "citation_completeness",
        "soft_cap", "sign_flip", "stance_coverage",
        "phantom_citation", "news_date_parse", "stance_action_consistency",
    ]:
        ok = r != "citation_completeness"
        all_results.append(AuditCheckResult(
            ok=ok, rule=r,
            code="" if ok else "rejected_uncited_claim",
            detail="" if ok else "Finding for signal 's_t' has no evidence_refs",
        ))
    return AuditResult(
        ok=False,
        failed_rules=["citation_completeness"],
        details={"citation_completeness": "Finding for signal 's_t' has no evidence_refs"},
        all_results=tuple(all_results),
    )


# ── make_journal_entry ─────────────────────────────────────────────────────────

def test_make_journal_entry_accepted_keys():
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    assert entry["outcome"] == "accepted"
    assert entry["week_end"] == "2026-05-15"
    assert "ts_utc" in entry
    assert "audit_check_results" in entry
    assert entry["failed_rules"] == []


def test_make_journal_entry_rejected_keys():
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_failing_result())
    assert entry["outcome"] == "rejected"
    assert "citation_completeness" in entry["failed_rules"]
    assert "audit_check_results" in entry


def test_make_journal_entry_audit_check_results_has_nine():
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    assert len(entry["audit_check_results"]) == 9


def test_make_journal_entry_is_json_serialisable():
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    # Must not raise
    json.dumps(entry)


# ── write_journal_entry ────────────────────────────────────────────────────────

def test_write_creates_file(tmp_path):
    path = tmp_path / "journal.jsonl"
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    write_journal_entry(path, entry)
    assert path.exists()


def test_write_single_entry_one_line(tmp_path):
    path = tmp_path / "journal.jsonl"
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    write_journal_entry(path, entry)
    lines = path.read_text().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["outcome"] == "accepted"


def test_write_two_entries_two_lines(tmp_path):
    path = tmp_path / "journal.jsonl"
    e1 = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    e2 = make_journal_entry(week_end="2026-05-22", audit_result=_failing_result())
    write_journal_entry(path, e1)
    write_journal_entry(path, e2)
    lines = path.read_text().splitlines()
    assert len(lines) == 2


def test_second_append_does_not_modify_first_line(tmp_path):
    """Core append-only invariant: first entry is byte-identical after second write."""
    path = tmp_path / "journal.jsonl"
    e1 = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    write_journal_entry(path, e1)

    first_line_before = path.read_text().splitlines()[0]

    e2 = make_journal_entry(week_end="2026-05-22", audit_result=_failing_result())
    write_journal_entry(path, e2)

    first_line_after = path.read_text().splitlines()[0]
    assert first_line_before == first_line_after


def test_write_creates_parent_directories(tmp_path):
    """Journal path may not exist yet; parent dirs must be created automatically."""
    path = tmp_path / "outputs" / "weekly" / "2026-05-15" / "override_journal.jsonl"
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    write_journal_entry(path, entry)
    assert path.exists()
    lines = path.read_text().splitlines()
    assert len(lines) == 1


def test_write_accepts_str_path(tmp_path):
    path = str(tmp_path / "journal.jsonl")
    entry = make_journal_entry(week_end="2026-05-15", audit_result=_passing_result())
    write_journal_entry(path, entry)
    assert Path(path).exists()
