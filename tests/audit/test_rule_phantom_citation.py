"""Tests for Rule 7: phantom citation resolution."""
import copy
from src.audit.rules import check_phantom_citation
from src.audit.models import ConsultantOverride

_BRIEFING = {
    "week_end": "2026-05-15",
    "sources": {
        "market_signals": {
            "status": "ok",
            "items": [
                {"name": "vix_close",  "as_of": "2026-05-15", "value": 14.2,
                 "source_url": "u", "confidence": "high", "engine_corresponds_to": "rho_t"},
                {"name": "move_close", "as_of": "2026-05-15", "value": 96.0,
                 "source_url": "u", "confidence": "high", "engine_corresponds_to": "rho_t"},
            ],
        }
    },
}

_BASE = {
    "week_end": "2026-05-15",
    "override_applied": False,
    "delta_weights_engine": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "delta_weights_consultant": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "research_findings": [
        {"signal": "s_t",     "stance": "corroborated",          "summary": "x",
         "evidence_refs": ["briefing:market_signals.vix_close"]},
        {"signal": "h_t",     "stance": "corroborated",          "summary": "x",
         "evidence_refs": ["briefing:market_signals.move_close"]},
        {"signal": "rho_t",   "stance": "corroborated",          "summary": "x",
         "evidence_refs": ["briefing:market_signals.vix_close"]},
        {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "x",
         "evidence_refs": []},
    ],
    "news_citations": [],
    "override_justification": None,
}


def test_all_refs_resolve_passes():
    override = ConsultantOverride.from_dict(_BASE)
    result = check_phantom_citation(override, _BRIEFING)
    assert result.ok is True
    assert result.rule == "phantom_citation"


def test_nonexistent_item_name_rejected():
    bad = copy.deepcopy(_BASE)
    bad["research_findings"][0]["evidence_refs"] = ["briefing:market_signals.nonexistent_item"]
    override = ConsultantOverride.from_dict(bad)
    result = check_phantom_citation(override, _BRIEFING)
    assert result.ok is False
    assert result.code == "rejected_phantom_citation"
    assert "nonexistent_item" in result.detail


def test_nonexistent_category_rejected():
    bad = copy.deepcopy(_BASE)
    bad["research_findings"][0]["evidence_refs"] = ["briefing:ghost_source.vix_close"]
    override = ConsultantOverride.from_dict(bad)
    result = check_phantom_citation(override, _BRIEFING)
    assert result.ok is False
    assert result.code == "rejected_phantom_citation"


def test_non_briefing_refs_ignored():
    """External URL refs (not briefing:) are not subject to phantom check."""
    data = copy.deepcopy(_BASE)
    data["research_findings"][0]["evidence_refs"] = ["https://fred.stlouisfed.org/series/ICSA"]
    override = ConsultantOverride.from_dict(data)
    result = check_phantom_citation(override, _BRIEFING)
    assert result.ok is True
