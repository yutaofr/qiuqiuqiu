"""Round-trip tests for ConsultantOverride dataclasses."""
from datetime import date
from src.audit.models import (
    ConsultantOverride,
    ResearchFinding,
    NewsCitation,
    OverrideJustification,
)


_VALID_OVERRIDE_DICT = {
    "week_end": "2026-05-15",
    "override_applied": True,
    "delta_weights_engine": {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15},
    "delta_weights_consultant": {"s_t": 0.35, "h_t": 0.22, "rho_t": 0.25, "k_hat_t": 0.18},
    "research_findings": [
        {
            "signal": "s_t",
            "stance": "tension_softer",
            "summary": "GDPNow revision signals softer growth.",
            "evidence_refs": ["briefing:market_signals.yield_curve_2s10s_bps"],
        },
        {
            "signal": "h_t",
            "stance": "corroborated",
            "summary": "Momentum confirms engine.",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        },
        {
            "signal": "rho_t",
            "stance": "corroborated",
            "summary": "VIX in line with engine risk estimate.",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        },
        {
            "signal": "k_hat_t",
            "stance": "insufficient_evidence",
            "summary": "No strong signal on regime.",
            "evidence_refs": [],
        },
    ],
    "news_citations": [
        {"title": "Fed signals pause", "url": "https://example.com/fed", "date": "2026-05-14"},
    ],
    "override_justification": None,
}


def test_roundtrip_parse_and_to_dict():
    override = ConsultantOverride.from_dict(_VALID_OVERRIDE_DICT)
    assert override.week_end == date(2026, 5, 15)
    assert override.override_applied is True
    assert len(override.research_findings) == 4
    assert len(override.news_citations) == 1
    d = override.to_dict()
    assert d["week_end"] == "2026-05-15"
    assert d["delta_weights_engine"]["s_t"] == 0.40


def test_research_finding_stance_enum():
    finding = ResearchFinding.from_dict({
        "signal": "s_t",
        "stance": "tension_softer",
        "summary": "x",
        "evidence_refs": [],
    })
    assert finding.stance == "tension_softer"


def test_research_finding_rejects_invalid_stance():
    import pytest
    with pytest.raises(ValueError, match="stance"):
        ResearchFinding.from_dict({
            "signal": "s_t",
            "stance": "totally_made_up",
            "summary": "x",
            "evidence_refs": [],
        })


def test_override_justification_none_allowed():
    override = ConsultantOverride.from_dict(_VALID_OVERRIDE_DICT)
    assert override.override_justification is None


def test_news_citation_roundtrip():
    citation = NewsCitation.from_dict({
        "title": "Test article",
        "url": "https://example.com",
        "date": "2026-05-10",
    })
    assert citation.date == date(2026, 5, 10)
    d = citation.to_dict()
    assert d["date"] == "2026-05-10"
