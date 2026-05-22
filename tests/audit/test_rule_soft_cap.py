"""Tests for Rule 4: dual-bound soft-cap."""
import copy
import pytest
from src.audit.rules import check_soft_cap
from src.audit.models import ConsultantOverride


def _make_override(engine: dict, consultant: dict, with_justification: bool = False,
                   has_contradiction: bool = False) -> ConsultantOverride:
    signals = list(engine.keys())
    findings = []
    for sig in ["s_t", "h_t", "rho_t", "k_hat_t"]:
        stance = "contradiction" if (has_contradiction and sig == signals[0]) else "corroborated"
        findings.append({
            "signal": sig, "stance": stance, "summary": "x",
            "evidence_refs": ["briefing:market_signals.vix_close"],
        })
    just = (
        {"reason": "Macro regime shift", "supporting_refs": ["briefing:gdpnow.gdpnow_forecast_pct"]}
        if with_justification else None
    )
    return ConsultantOverride.from_dict({
        "week_end": "2026-05-15",
        "override_applied": True,
        "delta_weights_engine": engine,
        "delta_weights_consultant": consultant,
        "research_findings": findings,
        "news_citations": [],
        "override_justification": just,
    })


# Full engine/consultant weight dicts (all 4 signals required by dataclass)
def _eng(s_t=0.0): return {"s_t": s_t, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15}
def _con(s_t=0.0): return {"s_t": s_t, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15}


@pytest.mark.parametrize("engine_st,consultant_st,expect_ok,label", [
    # ── from the plan ──────────────────────────────────────────────────────────
    (0.40, 0.32, True,  "8pp abs, 20% rel — at edge, accept"),
    (0.40, 0.31, False, "9pp abs, 22.5% rel — exceeds both bounds"),
    (0.10, 0.05, True,  "5pp abs, 50% rel — abs bound saves it"),
    (0.10, 0.04, False, "6pp abs, 60% rel — exceeds both"),
    (0.50, 0.40, True,  "10pp abs, 20% rel — at edge"),
    # ── additional boundary rows ───────────────────────────────────────────────
    (0.60, 0.48, True,  "12pp abs, 20% rel — rel bound saves it"),
    (0.60, 0.47, False, "13pp abs, 21.7% rel — exceeds both"),
    (0.80, 0.64, True,  "16pp abs, 20% rel — rel bound saves it"),
    (0.80, 0.63, False, "17pp abs, 21.25% rel — exceeds both"),
    (0.02, 0.07, True,  "5pp abs — abs bound saves despite 250% rel"),
    (0.02, 0.08, False, "6pp abs, 300% rel — exceeds both"),
    (0.00, 0.06, False, "engine=0, consultant non-zero — falls back to abs only, exceeds 5pp"),
    (0.00, 0.05, True,  "engine=0, abs exactly 5pp — passes"),
])
def test_soft_cap_dual_bound(engine_st, consultant_st, expect_ok, label):
    override = _make_override(_eng(engine_st), _con(consultant_st))
    result = check_soft_cap(override)
    assert result.ok is expect_ok, f"FAIL [{label}]: got ok={result.ok}, detail={result.detail}"
    if not expect_ok:
        assert result.code == "unbounded_override"


def test_exceeds_cap_but_has_contradiction_and_justification_passes():
    """When cap is exceeded, contradiction stance + structured justification makes it ok."""
    override = _make_override(
        _eng(0.40), _con(0.25),  # 15pp abs, 37.5% rel — exceeds both
        with_justification=True,
        has_contradiction=True,
    )
    result = check_soft_cap(override)
    assert result.ok is True


def test_exceeds_cap_contradiction_without_justification_fails():
    """Contradiction stance alone isn't enough — structured justification also required."""
    override = _make_override(
        _eng(0.40), _con(0.25),
        with_justification=False,
        has_contradiction=True,
    )
    result = check_soft_cap(override)
    assert result.ok is False
    assert result.code == "unbounded_override"


def test_exceeds_cap_justification_without_contradiction_fails():
    """Structured justification alone isn't enough — contradiction stance also required."""
    override = _make_override(
        _eng(0.40), _con(0.25),
        with_justification=True,
        has_contradiction=False,
    )
    result = check_soft_cap(override)
    assert result.ok is False
