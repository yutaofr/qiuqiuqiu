"""Tests for Rule 1: schema validity check."""
import copy
from src.audit.rules import check_schema

_VALID = {
    "week_end": "2026-05-15",
    "override_applied": True,
    "delta_weights_engine": {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15},
    "delta_weights_consultant": {"s_t": 0.35, "h_t": 0.22, "rho_t": 0.25, "k_hat_t": 0.18},
    "research_findings": [
        {"signal": "s_t",     "stance": "tension_softer",      "summary": "x", "evidence_refs": ["briefing:a.b"]},
        {"signal": "h_t",     "stance": "corroborated",        "summary": "x", "evidence_refs": ["briefing:a.c"]},
        {"signal": "rho_t",   "stance": "corroborated",        "summary": "x", "evidence_refs": ["briefing:a.d"]},
        {"signal": "k_hat_t", "stance": "insufficient_evidence","summary": "x", "evidence_refs": []},
    ],
    "news_citations": [
        {"title": "t", "url": "https://example.com", "date": "2026-05-14"},
    ],
    "override_justification": None,
}


def test_valid_override_passes():
    result = check_schema(_VALID)
    assert result.ok is True
    assert result.rule == "schema_validity"


def test_missing_week_end_rejected():
    bad = copy.deepcopy(_VALID)
    del bad["week_end"]
    result = check_schema(bad)
    assert result.ok is False
    assert "week_end" in result.detail


def test_invalid_stance_rejected():
    bad = copy.deepcopy(_VALID)
    bad["research_findings"][0]["stance"] = "totally_wrong"
    result = check_schema(bad)
    assert result.ok is False
    assert result.code == "rejected_schema_violation"


def test_invalid_signal_rejected():
    bad = copy.deepcopy(_VALID)
    bad["research_findings"][0]["signal"] = "not_a_signal"
    result = check_schema(bad)
    assert result.ok is False
    assert result.code == "rejected_schema_violation"


def test_unparseable_week_end_rejected():
    bad = copy.deepcopy(_VALID)
    bad["week_end"] = "not-a-date"
    result = check_schema(bad)
    assert result.ok is False
    assert result.code == "rejected_schema_violation"
