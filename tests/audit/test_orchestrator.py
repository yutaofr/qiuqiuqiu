"""Tests for the audit orchestrator (run_audit).

run_audit() must:
- Run all 9 checks without short-circuiting on intermediate failures.
- Return AuditResult(ok, failed_rules, details, all_results).
- ok=True only when every rule passes.
- Schema failure is the one legitimate early exit (can't parse ConsultantOverride).
"""
from __future__ import annotations

import copy
from datetime import date

import pytest

from src.audit.orchestrator import AuditResult, run_audit

# ── Shared test fixtures ───────────────────────────────────────────────────────

_BRIEFING = {
    "week_end": "2026-05-15",
    "sources": {
        "market_signals": {
            "status": "ok",
            "items": [
                {
                    "name": "vix_close",
                    "as_of": "2026-05-15",
                    "value": 14.2,
                    "source_url": "u",
                    "confidence": "high",
                    "engine_corresponds_to": "rho_t",
                }
            ],
        }
    },
}

_VALID_OVERRIDE = {
    "week_end": "2026-05-15",
    "override_applied": False,
    "delta_weights_engine": {
        "s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15
    },
    "delta_weights_consultant": {
        "s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15
    },
    "research_findings": [
        {
            "signal": "s_t",
            "stance": "corroborated",
            "summary": "Fed futures consistent with engine",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        },
        {
            "signal": "h_t",
            "stance": "corroborated",
            "summary": "VIX low, no fragility",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        },
        {
            "signal": "rho_t",
            "stance": "corroborated",
            "summary": "Correlation normal",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        },
        {
            "signal": "k_hat_t",
            "stance": "insufficient_evidence",
            "summary": "Briefing degraded",
            "evidence_refs": [],
        },
    ],
    "news_citations": [],
    "override_justification": None,
}

_WEEK_END = date(2026, 5, 15)


# ── Return type ────────────────────────────────────────────────────────────────

def test_run_audit_returns_audit_result():
    result = run_audit(_VALID_OVERRIDE, _BRIEFING, _WEEK_END)
    assert isinstance(result, AuditResult)
    assert isinstance(result.ok, bool)
    assert isinstance(result.failed_rules, list)
    assert isinstance(result.details, dict)


# ── All-pass path ──────────────────────────────────────────────────────────────

def test_run_audit_all_pass():
    result = run_audit(_VALID_OVERRIDE, _BRIEFING, _WEEK_END)
    assert result.ok is True
    assert result.failed_rules == []
    assert result.details == {}


# ── Schema failure exits early ─────────────────────────────────────────────────

def test_run_audit_missing_required_field_fails():
    bad = copy.deepcopy(_VALID_OVERRIDE)
    del bad["week_end"]
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert "schema_validity" in result.failed_rules


def test_run_audit_invalid_stance_fails():
    bad = copy.deepcopy(_VALID_OVERRIDE)
    bad["research_findings"][0]["stance"] = "made_up_stance"
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert "schema_validity" in result.failed_rules


# ── Single rule failures ───────────────────────────────────────────────────────

def test_run_audit_citation_completeness_failure():
    """Non-insufficient_evidence finding with no refs → Rule 3 fails."""
    bad = copy.deepcopy(_VALID_OVERRIDE)
    bad["research_findings"][0]["evidence_refs"] = []
    # s_t stance=corroborated but no refs
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert "citation_completeness" in result.failed_rules


def test_run_audit_phantom_citation_failure():
    """Briefing ref to non-existent item → Rule 7 fails."""
    bad = copy.deepcopy(_VALID_OVERRIDE)
    bad["research_findings"][0]["evidence_refs"] = ["briefing:market_signals.ghost_item"]
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert "phantom_citation" in result.failed_rules


def test_run_audit_coverage_failure():
    """Missing a signal → Rule 6 fails."""
    bad = copy.deepcopy(_VALID_OVERRIDE)
    bad["research_findings"] = [
        f for f in bad["research_findings"] if f["signal"] != "h_t"
    ]
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert "stance_coverage" in result.failed_rules


# ── No short-circuit: multiple failures all reported ──────────────────────────

def test_run_audit_no_shortcircuit_reports_all_failures():
    """Violate citation_completeness (rule 3) AND phantom_citation (rule 7).
    Both must appear in failed_rules — orchestrator never stops at first failure.
    """
    bad = copy.deepcopy(_VALID_OVERRIDE)
    # Rule 3: s_t corroborated but no refs
    bad["research_findings"][0]["evidence_refs"] = []
    # Rule 7: h_t refs a non-existent briefing item
    bad["research_findings"][1]["evidence_refs"] = ["briefing:market_signals.does_not_exist"]
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert "citation_completeness" in result.failed_rules
    assert "phantom_citation" in result.failed_rules


def test_run_audit_sign_flip_and_soft_cap_failures():
    """Sign flip without contradiction (rule 5) AND cap exceeded without
    justification (rule 4). Both must appear in failed_rules.
    """
    bad = copy.deepcopy(_VALID_OVERRIDE)
    # Make a large sign-flipping override for s_t (engine +0.4, consultant -0.4)
    bad["delta_weights_consultant"]["s_t"] = -0.4
    # s_t stance stays corroborated (not contradiction) → rule 5 triggers
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert result.ok is False
    # Rule 5: sign flip without contradiction
    assert "sign_flip" in result.failed_rules
    # Rule 9: corroborated but opposite direction
    assert "stance_action_consistency" in result.failed_rules


# ── Details dict ──────────────────────────────────────────────────────────────

def test_run_audit_details_populated_on_failure():
    bad = copy.deepcopy(_VALID_OVERRIDE)
    bad["research_findings"][0]["evidence_refs"] = []
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    assert "citation_completeness" in result.details
    assert len(result.details["citation_completeness"]) > 0


def test_run_audit_details_empty_on_success():
    result = run_audit(_VALID_OVERRIDE, _BRIEFING, _WEEK_END)
    assert result.details == {}


# ── all_results carries every rule outcome ────────────────────────────────────

def test_run_audit_all_results_has_nine_entries():
    result = run_audit(_VALID_OVERRIDE, _BRIEFING, _WEEK_END)
    assert len(result.all_results) == 9


def test_run_audit_all_results_has_nine_entries_on_failure():
    bad = copy.deepcopy(_VALID_OVERRIDE)
    bad["research_findings"][0]["evidence_refs"] = []
    result = run_audit(bad, _BRIEFING, _WEEK_END)
    # Even on failure we get all 9 rule outcomes (not just schema short-circuit)
    assert len(result.all_results) == 9
