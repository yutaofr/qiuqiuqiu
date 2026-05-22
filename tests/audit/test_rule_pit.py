"""Tests for Rule 2: PIT compliance on citations."""
import copy
from datetime import date
from src.audit.rules import check_pit_compliance
from src.audit.models import ConsultantOverride

_WEEK_END = date(2026, 5, 15)

_BASE = {
    "week_end": "2026-05-15",
    "override_applied": False,
    "delta_weights_engine": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "delta_weights_consultant": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "research_findings": [
        {"signal": "s_t",     "stance": "corroborated",         "summary": "x", "evidence_refs": ["briefing:market_signals.vix_close"]},
        {"signal": "h_t",     "stance": "corroborated",         "summary": "x", "evidence_refs": []},
        {"signal": "rho_t",   "stance": "corroborated",         "summary": "x", "evidence_refs": []},
        {"signal": "k_hat_t", "stance": "insufficient_evidence","summary": "x", "evidence_refs": []},
    ],
    "news_citations": [
        {"title": "ok article", "url": "https://example.com", "date": "2026-05-14"},
    ],
    "override_justification": None,
}

# Minimal briefing dict for resolving briefing: refs
_BRIEFING = {
    "week_end": "2026-05-15",
    "sources": {
        "market_signals": {
            "status": "ok",
            "items": [
                {"name": "vix_close", "value": 14.2, "as_of": "2026-05-15",
                 "source_url": "u", "confidence": "high", "engine_corresponds_to": "rho_t"},
            ],
        }
    },
}


def test_all_citations_in_window_passes():
    override = ConsultantOverride.from_dict(_BASE)
    result = check_pit_compliance(override, _BRIEFING, _WEEK_END)
    assert result.ok is True
    assert result.rule == "pit_compliance"


def test_news_citation_after_week_end_rejected():
    bad = copy.deepcopy(_BASE)
    bad["news_citations"][0]["date"] = "2026-05-16"  # one day after week_end
    override = ConsultantOverride.from_dict(bad)
    result = check_pit_compliance(override, _BRIEFING, _WEEK_END)
    assert result.ok is False
    assert result.code == "rejected_pit_violation"
    assert "2026-05-16" in result.detail


def test_briefing_ref_with_future_as_of_rejected():
    # Briefing item as_of is after week_end
    future_briefing = copy.deepcopy(_BRIEFING)
    future_briefing["sources"]["market_signals"]["items"][0]["as_of"] = "2026-05-16"
    override = ConsultantOverride.from_dict(_BASE)
    result = check_pit_compliance(override, future_briefing, _WEEK_END)
    assert result.ok is False
    assert result.code == "rejected_pit_violation"


def test_unknown_briefing_ref_passes_rule2():
    """Phantom refs are caught by Rule 7, not Rule 2 — so unknown ref is ok here."""
    data = copy.deepcopy(_BASE)
    data["research_findings"][0]["evidence_refs"] = ["briefing:unknown_source.no_item"]
    override = ConsultantOverride.from_dict(data)
    result = check_pit_compliance(override, _BRIEFING, _WEEK_END)
    # Rule 2 only checks as_of on resolvable refs; unresolved refs pass through
    assert result.ok is True
