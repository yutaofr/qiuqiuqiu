"""Golden integration tests for the audit + renderer pipeline (G3).

Parametrised over the 9 (week, scenario) fixture pairs representing three
regime archetypes crossed with three AI response scenarios.  Four additional
rejection-path tests each target one specific audit rule failure.

Test matrix
-----------
Week         Regime             Scenario              Expected audit  Override block
-----------  -----------------  --------------------  --------------  -------------
2026-05-15   Overheating        agrees                ok=True         absent
2026-05-15   Overheating        small_override        ok=True         present
2026-05-15   Overheating        large_contradiction   ok=False        absent
2026-04-18   Correction         agrees                ok=True         absent
2026-04-18   Correction         small_override        ok=True         present
2026-04-18   Correction         large_contradiction   ok=False        absent
2026-04-11   Fragile-trending   agrees                ok=True         absent
2026-04-11   Fragile-trending   small_override        ok=True         present
2026-04-11   Fragile-trending   large_contradiction   ok=False        absent
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from src.audit.models import ConsultantOverride
from src.audit.orchestrator import run_audit
from src.output.render_consultant import render_consultant_note

# ── Fixture root ───────────────────────────────────────────────────────────────
FIXTURES = Path(__file__).parent.parent / "fixtures" / "weeks"

# Sentinel that must be present/absent in rendered output for override-applied cases.
_OVERRIDE_SENTINEL = "> ⚠️ **顾问调整**"


def _load_json(week: str, filename: str) -> dict:
    return json.loads((FIXTURES / week / filename).read_text(encoding="utf-8"))


def _load_md(week: str, filename: str) -> str:
    return (FIXTURES / week / filename).read_text(encoding="utf-8")


# ── Synthetic base fixtures for rejection-path tests ──────────────────────────

def _base_override(week_end: str = "2026-05-15") -> dict:
    """Minimal valid, no-op override dict.  Mutate a copy to trigger specific rules."""
    return {
        "week_end": week_end,
        "override_applied": False,
        "delta_weights_engine":     {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15},
        "delta_weights_consultant": {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15},
        "research_findings": [
            {"signal": "s_t",     "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
            {"signal": "h_t",     "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
            {"signal": "rho_t",   "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
            {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
        ],
        "news_citations": [],
        "override_justification": None,
    }


def _empty_briefing() -> dict:
    """Briefing with no sources — used when we only need the JSON structure."""
    return {"sources": {}}


# ── Golden parametrized cases ──────────────────────────────────────────────────

_GOLDEN_CASES = [
    # (week, scenario, expected_audit_ok, expected_override_block_in_rendered)
    ("2026-05-15", "agrees",              True,  False),
    ("2026-05-15", "small_override",      True,  True),
    ("2026-05-15", "large_contradiction", False, False),
    ("2026-04-18", "agrees",              True,  False),
    ("2026-04-18", "small_override",      True,  True),
    ("2026-04-18", "large_contradiction", False, False),
    ("2026-04-11", "agrees",              True,  False),
    ("2026-04-11", "small_override",      True,  True),
    ("2026-04-11", "large_contradiction", False, False),
]


@pytest.mark.parametrize("week,scenario,expect_ok,expect_block", _GOLDEN_CASES)
def test_golden_fixture(
    week: str,
    scenario: str,
    expect_ok: bool,
    expect_block: bool,
) -> None:
    """Audit + renderer pipeline produces the expected outcome for each frozen fixture."""
    week_end = date.fromisoformat(week)
    override_data = _load_json(week, f"agy_response_{scenario}.json")
    briefing_data = _load_json(week, "briefing.json")
    markdown = _load_md(week, f"agy_response_{scenario}.md")

    # ── Audit ──────────────────────────────────────────────────────────────────
    audit = run_audit(override_data, briefing_data, week_end)
    assert audit.ok is expect_ok, (
        f"{week}/{scenario}: expected audit.ok={expect_ok}, "
        f"got ok={audit.ok}, failed_rules={audit.failed_rules}"
    )

    # ── Render ─────────────────────────────────────────────────────────────────
    override = ConsultantOverride.from_dict(override_data)
    rendered = render_consultant_note(markdown, override, audit)

    if expect_block:
        assert _OVERRIDE_SENTINEL in rendered, (
            f"{week}/{scenario}: expected canonical override block in rendered output;\n"
            f"rendered (first 400 chars):\n{rendered[:400]}"
        )
    else:
        assert _OVERRIDE_SENTINEL not in rendered, (
            f"{week}/{scenario}: expected no override block in rendered output;\n"
            f"rendered (first 400 chars):\n{rendered[:400]}"
        )


# ── Additional assertions for accepted override cases ─────────────────────────

@pytest.mark.parametrize("week", ["2026-05-15", "2026-04-18", "2026-04-11"])
def test_small_override_block_is_canonical(week: str) -> None:
    """The injected override block for small_override uses programmatic format."""
    week_end = date.fromisoformat(week)
    override_data = _load_json(week, "agy_response_small_override.json")
    briefing_data = _load_json(week, "briefing.json")
    markdown = _load_md(week, "agy_response_small_override.md")

    audit = run_audit(override_data, briefing_data, week_end)
    assert audit.ok, f"{week}/small_override audit unexpectedly rejected: {audit.failed_rules}"

    override = ConsultantOverride.from_dict(override_data)
    rendered = render_consultant_note(markdown, override, audit)

    # Canonical block must include the engine/consultant weight summary lines.
    assert "引擎建议：" in rendered, f"{week}: missing 引擎建议 in rendered"
    assert "顾问建议：" in rendered, f"{week}: missing 顾问建议 in rendered"
    assert "触发信号：" in rendered, f"{week}: missing 触发信号 in rendered"

    # The cross-validation table heading must still be present after injection.
    assert "### 外部研究交叉验证" in rendered, f"{week}: research table heading missing"


@pytest.mark.parametrize("week", ["2026-05-15", "2026-04-18", "2026-04-11"])
def test_large_contradiction_fails_soft_cap(week: str) -> None:
    """Large override fixtures must specifically fail Rule 4 (soft_cap)."""
    week_end = date.fromisoformat(week)
    override_data = _load_json(week, "agy_response_large_contradiction.json")
    briefing_data = _load_json(week, "briefing.json")

    audit = run_audit(override_data, briefing_data, week_end)

    assert not audit.ok
    assert "soft_cap" in audit.failed_rules, (
        f"{week}/large_contradiction: expected soft_cap in failed_rules, "
        f"got {audit.failed_rules}"
    )


# ── Rejection-path tests — one targeted rule failure each ─────────────────────

def test_rejection_schema_violation() -> None:
    """Rule 1 fails on a missing required field; early exit with exactly one result."""
    data = _base_override()
    del data["research_findings"]  # drop required field

    audit = run_audit(data, _empty_briefing(), date(2026, 5, 15))

    assert not audit.ok
    assert audit.failed_rules == ["schema_validity"]
    # Schema failure triggers early exit — only one AuditCheckResult in all_results.
    assert len(audit.all_results) == 1, (
        f"Expected exactly 1 result (schema only), got {len(audit.all_results)}"
    )


def test_rejection_uncited_claim() -> None:
    """Rule 3 fails when a non-insufficient_evidence finding has no evidence_refs."""
    data = _base_override()
    data["research_findings"][0] = {
        "signal": "s_t",
        "stance": "corroborated",  # non-exempt stance
        "summary": "Looks strong",
        "evidence_refs": [],       # ← missing refs → citation_completeness violation
    }

    audit = run_audit(data, _empty_briefing(), date(2026, 5, 15))

    assert not audit.ok
    assert "citation_completeness" in audit.failed_rules


def test_rejection_pit_violation() -> None:
    """Rule 2 fails when a news citation is dated after week_end."""
    data = _base_override()
    data["news_citations"] = [
        {
            "title": "Future event",
            "url": "https://example.com/future-news",
            "date": "2026-05-22",  # ← one week after week_end 2026-05-15
        }
    ]

    audit = run_audit(data, _empty_briefing(), date(2026, 5, 15))

    assert not audit.ok
    assert "pit_compliance" in audit.failed_rules


def test_rejection_phantom_citation() -> None:
    """Rule 7 fails when a briefing: ref does not resolve in the supplied briefing."""
    data = _base_override()
    data["research_findings"][0] = {
        "signal": "s_t",
        "stance": "corroborated",
        "summary": "Looks strong",
        "evidence_refs": ["briefing:market_signals.nonexistent_key"],  # ← phantom
    }
    # The empty briefing has no sources, so the ref cannot resolve.
    audit = run_audit(data, _empty_briefing(), date(2026, 5, 15))

    assert not audit.ok
    assert "phantom_citation" in audit.failed_rules
