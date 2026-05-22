"""Tests for Rule 3: citation completeness."""
import copy
from src.audit.rules import check_citation_completeness
from src.audit.models import ConsultantOverride

_BASE = {
    "week_end": "2026-05-15",
    "override_applied": False,
    "delta_weights_engine": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "delta_weights_consultant": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "research_findings": [
        {"signal": "s_t",     "stance": "corroborated",          "summary": "x", "evidence_refs": ["briefing:market_signals.vix_close"]},
        {"signal": "h_t",     "stance": "tension_softer",        "summary": "x", "evidence_refs": ["briefing:market_signals.move_close"]},
        {"signal": "rho_t",   "stance": "corroborated",          "summary": "x", "evidence_refs": ["briefing:market_signals.vix_close"]},
        {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
    ],
    "news_citations": [],
    "override_justification": None,
}


def test_all_cited_findings_pass():
    override = ConsultantOverride.from_dict(_BASE)
    result = check_citation_completeness(override)
    assert result.ok is True
    assert result.rule == "citation_completeness"


def test_corroborated_with_no_refs_rejected():
    bad = copy.deepcopy(_BASE)
    bad["research_findings"][0] = {
        "signal": "s_t", "stance": "corroborated", "summary": "x", "evidence_refs": [],
    }
    override = ConsultantOverride.from_dict(bad)
    result = check_citation_completeness(override)
    assert result.ok is False
    assert result.code == "rejected_uncited_claim"
    assert "s_t" in result.detail


def test_tension_softer_with_no_refs_rejected():
    bad = copy.deepcopy(_BASE)
    bad["research_findings"][1]["evidence_refs"] = []
    override = ConsultantOverride.from_dict(bad)
    result = check_citation_completeness(override)
    assert result.ok is False
    assert result.code == "rejected_uncited_claim"


def test_insufficient_evidence_with_no_refs_allowed():
    """insufficient_evidence is explicitly exempt from the citation requirement."""
    override = ConsultantOverride.from_dict(_BASE)
    # k_hat_t has insufficient_evidence + empty refs — must pass
    result = check_citation_completeness(override)
    assert result.ok is True


def test_contradiction_with_no_refs_rejected():
    bad = copy.deepcopy(_BASE)
    bad["research_findings"][2] = {
        "signal": "rho_t", "stance": "contradiction", "summary": "x", "evidence_refs": [],
    }
    override = ConsultantOverride.from_dict(bad)
    result = check_citation_completeness(override)
    assert result.ok is False
    assert result.code == "rejected_uncited_claim"
