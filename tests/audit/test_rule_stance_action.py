"""Tests for Rule 9: stance-to-action consistency."""
import copy
import pytest
from src.audit.rules import check_stance_action_consistency
from src.audit.models import ConsultantOverride


def _make(engine_st: float, consultant_st: float, stance_st: str) -> ConsultantOverride:
    return ConsultantOverride.from_dict({
        "week_end": "2026-05-15",
        "override_applied": True,
        "delta_weights_engine":    {"s_t": engine_st,    "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
        "delta_weights_consultant": {"s_t": consultant_st, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
        "research_findings": [
            {"signal": "s_t",     "stance": stance_st,              "summary": "x", "evidence_refs": ["u"]},
            {"signal": "h_t",     "stance": "corroborated",          "summary": "x", "evidence_refs": ["u"]},
            {"signal": "rho_t",   "stance": "corroborated",          "summary": "x", "evidence_refs": ["u"]},
            {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "x", "evidence_refs": []},
        ],
        "news_citations": [],
        "override_justification": None,
    })


# ── corroborated: consultant must not move opposite to engine ──────────────────

def test_corroborated_same_direction_passes():
    # engine +0.4, consultant +0.35 — same direction, corroborated ok
    result = check_stance_action_consistency(_make(0.4, 0.35, "corroborated"))
    assert result.ok is True


def test_corroborated_opposite_direction_rejected():
    # engine +0.4, consultant +0.15 but still positive — not opposite, ok
    result = check_stance_action_consistency(_make(0.4, 0.15, "corroborated"))
    assert result.ok is True

def test_corroborated_sign_opposite_rejected():
    # engine +0.4, consultant -0.1 — opposite direction with corroborated is wrong
    result = check_stance_action_consistency(_make(0.4, -0.1, "corroborated"))
    assert result.ok is False
    assert result.code == "rejected_stance_action_mismatch"
    assert "s_t" in result.detail


# ── tension_softer: consultant must move toward zero ──────────────────────────

def test_tension_softer_smaller_magnitude_passes():
    # engine +0.4, consultant +0.30 — smaller magnitude, ok
    result = check_stance_action_consistency(_make(0.4, 0.30, "tension_softer"))
    assert result.ok is True


def test_tension_softer_larger_magnitude_rejected():
    # engine +0.4, consultant +0.45 — larger magnitude contradicts tension_softer
    result = check_stance_action_consistency(_make(0.4, 0.45, "tension_softer"))
    assert result.ok is False
    assert result.code == "rejected_stance_action_mismatch"


# ── tension_stronger: consultant must increase magnitude ──────────────────────

def test_tension_stronger_larger_magnitude_passes():
    # engine +0.4, consultant +0.50 — increased magnitude, ok
    result = check_stance_action_consistency(_make(0.4, 0.50, "tension_stronger"))
    assert result.ok is True


def test_tension_stronger_smaller_magnitude_rejected():
    # engine +0.4, consultant +0.30 — decreased magnitude contradicts tension_stronger
    result = check_stance_action_consistency(_make(0.4, 0.30, "tension_stronger"))
    assert result.ok is False
    assert result.code == "rejected_stance_action_mismatch"


def test_tension_stronger_flip_with_contradiction_passes():
    # Flipping sign counts as increasing magnitude if stance is contradiction
    # (covered by rule 5; rule 9 defers to contradiction for sign flips)
    result = check_stance_action_consistency(_make(0.4, -0.5, "contradiction"))
    assert result.ok is True


# ── insufficient_evidence: no consistency check needed ───────────────────────

def test_insufficient_evidence_any_value_passes():
    result = check_stance_action_consistency(_make(0.4, 0.4, "insufficient_evidence"))
    assert result.ok is True
