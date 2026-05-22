"""Tests for Rule 8: news citation date parseability."""
import copy
from datetime import date
from src.audit.rules import check_news_date_parse
from src.audit.models import ConsultantOverride

_BASE = {
    "week_end": "2026-05-15",
    "override_applied": False,
    "delta_weights_engine": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "delta_weights_consultant": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
    "research_findings": [
        {"signal": "s_t",     "stance": "corroborated",          "summary": "x", "evidence_refs": ["u"]},
        {"signal": "h_t",     "stance": "corroborated",          "summary": "x", "evidence_refs": ["u"]},
        {"signal": "rho_t",   "stance": "corroborated",          "summary": "x", "evidence_refs": ["u"]},
        {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
    ],
    "news_citations": [
        {"title": "Good article", "url": "https://example.com", "date": "2026-05-14"},
    ],
    "override_justification": None,
}
_WEEK_END = date(2026, 5, 15)


def test_valid_date_passes():
    override = ConsultantOverride.from_dict(_BASE)
    result = check_news_date_parse(override, _WEEK_END)
    assert result.ok is True
    assert result.rule == "news_date_parse"


def test_date_after_week_end_rejected():
    bad = copy.deepcopy(_BASE)
    bad["news_citations"][0]["date"] = "2026-05-16"
    override = ConsultantOverride.from_dict(bad)
    result = check_news_date_parse(override, _WEEK_END)
    assert result.ok is False
    assert result.code == "rejected_pit_violation"


def test_no_citations_passes():
    data = copy.deepcopy(_BASE)
    data["news_citations"] = []
    override = ConsultantOverride.from_dict(data)
    result = check_news_date_parse(override, _WEEK_END)
    assert result.ok is True


def test_multiple_citations_one_bad_rejected():
    bad = copy.deepcopy(_BASE)
    bad["news_citations"].append(
        {"title": "Future article", "url": "https://example.com/future", "date": "2026-05-20"}
    )
    override = ConsultantOverride.from_dict(bad)
    result = check_news_date_parse(override, _WEEK_END)
    assert result.ok is False
    assert "2026-05-20" in result.detail
