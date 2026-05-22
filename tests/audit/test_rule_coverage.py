"""Tests for Rule 6: exactly one finding per engine signal."""
import copy
from src.audit.rules import check_coverage
from src.audit.models import ConsultantOverride

_FULL = {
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
    "news_citations": [],
    "override_justification": None,
}


def test_four_distinct_signals_passes():
    override = ConsultantOverride.from_dict(_FULL)
    result = check_coverage(override)
    assert result.ok is True
    assert result.rule == "stance_coverage"


def test_missing_signal_rejected():
    bad = copy.deepcopy(_FULL)
    bad["research_findings"] = [f for f in bad["research_findings"] if f["signal"] != "h_t"]
    override = ConsultantOverride.from_dict(bad)
    result = check_coverage(override)
    assert result.ok is False
    assert result.code == "rejected_incomplete_coverage"
    assert "h_t" in result.detail


def test_duplicate_signal_rejected():
    bad = copy.deepcopy(_FULL)
    # Replace rho_t with a second s_t
    bad["research_findings"][2]["signal"] = "s_t"
    override = ConsultantOverride.from_dict(bad)
    result = check_coverage(override)
    assert result.ok is False
    assert result.code == "rejected_incomplete_coverage"


def test_extra_signal_rejected():
    """Five findings (one extra) should also fail — must be exactly 4."""
    bad = copy.deepcopy(_FULL)
    bad["research_findings"].append(
        {"signal": "s_t", "stance": "corroborated", "summary": "dup", "evidence_refs": ["u"]}
    )
    override = ConsultantOverride.from_dict(bad)
    result = check_coverage(override)
    assert result.ok is False
