"""Tests for Rule 5: sign-flip requires contradiction stance."""
import copy
import pytest
from src.audit.rules import check_sign_flip
from src.audit.models import ConsultantOverride


def _make(engine: dict, consultant: dict, stances: dict) -> ConsultantOverride:
    findings = []
    for sig in ["s_t", "h_t", "rho_t", "k_hat_t"]:
        findings.append({
            "signal": sig,
            "stance": stances.get(sig, "corroborated"),
            "summary": "x",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        })
    return ConsultantOverride.from_dict({
        "week_end": "2026-05-15",
        "override_applied": True,
        "delta_weights_engine": engine,
        "delta_weights_consultant": consultant,
        "research_findings": findings,
        "news_citations": [],
        "override_justification": None,
    })


_E = {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15}
_C_SAME_SIGN = {"s_t": 0.30, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15}
_C_FLIP_S    = {"s_t": -0.10, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15}


def test_no_flip_passes():
    override = _make(_E, _C_SAME_SIGN, {})
    result = check_sign_flip(override)
    assert result.ok is True
    assert result.rule == "sign_flip"


def test_flip_with_contradiction_passes():
    override = _make(_E, _C_FLIP_S, {"s_t": "contradiction"})
    result = check_sign_flip(override)
    assert result.ok is True


def test_flip_without_contradiction_rejected():
    override = _make(_E, _C_FLIP_S, {"s_t": "corroborated"})
    result = check_sign_flip(override)
    assert result.ok is False
    assert result.code == "rejected_unjustified_sign_flip"
    assert "s_t" in result.detail


def test_flip_with_tension_softer_rejected():
    """tension_softer is not sufficient — only contradiction allows a sign flip."""
    override = _make(_E, _C_FLIP_S, {"s_t": "tension_softer"})
    result = check_sign_flip(override)
    assert result.ok is False
    assert result.code == "rejected_unjustified_sign_flip"


def test_engine_zero_never_a_flip():
    """Engine weight of zero has no sign — any consultant value is fine."""
    e = {**_E, "s_t": 0.0}
    c = {**_C_SAME_SIGN, "s_t": -0.15}
    override = _make(e, c, {"s_t": "corroborated"})
    result = check_sign_flip(override)
    assert result.ok is True


def test_multiple_flips_all_need_contradiction():
    e = {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15}
    c = {"s_t": -0.10, "h_t": -0.05, "rho_t": 0.25, "k_hat_t": 0.15}
    # Only s_t has contradiction; h_t flip is unjustified
    override = _make(e, c, {"s_t": "contradiction", "h_t": "corroborated"})
    result = check_sign_flip(override)
    assert result.ok is False
    assert "h_t" in result.detail
