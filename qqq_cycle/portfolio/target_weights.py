"""Phase 15 target weight generation.

Inputs:
    Current cycle snapshot, signal gate result, frozen portfolio policy, and
    an optional prior target.
Outputs:
    Long-only target weights suitable for paper-only sandbox execution.
Time semantics:
    Uses only the current week's snapshot, current policy, and prior target.
As-of semantics:
    No future prices, fills, or smoothing adjustments are introduced here.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping

import numpy as np

from qqq_cycle.config import load_config
from qqq_cycle.core.risk_layer import blended_state_weight, compute_risk_score
from qqq_cycle.portfolio.policy import PortfolioPolicy
from qqq_cycle.portfolio.signal_gate import SignalEligibilityResult


EPSILON = 1e-9
ADVISORY_MICRO_UNOBSERVED_MIDPOINT_H_LEAD = 0.75


@dataclass(frozen=True)
class TargetWeightsResult:
    week_end: str
    target_weights: dict[str, float]
    policy_id: str
    policy_version: int
    signal_eligible: bool
    generation_mode: str
    rho_bucket: str | None
    reason: str
    gross_exposure: float
    net_exposure: float
    paper_only: bool
    broker_submission_allowed: bool
    known_limitations: list[str]
    advisory_mode: str | None = None
    advisory_rho_bucket: str | None = None
    advisory_macro_risk_floor: float | None = None
    advisory_macro_risk_cautious: float | None = None
    advisory_target_weights: dict[str, float] | None = None
    advisory_delta_weights: dict[str, float] | None = None


def _weight_sums_valid(weights: Mapping[str, float]) -> bool:
    return abs(sum(weights.values()) - 1.0) <= EPSILON


def _validate_weight_symbols(weights: Mapping[str, float], policy: PortfolioPolicy) -> dict[str, float]:
    normalized = {str(symbol): float(value) for symbol, value in weights.items()}
    unknown = set(normalized) - set(policy.symbols)
    if unknown:
        raise ValueError(f"target weights reference unknown assets: {sorted(unknown)}")
    if not _weight_sums_valid(normalized):
        raise ValueError("target weights must sum to 1.0")
    return normalized


def _defensive_cash_proxy_weights(policy: PortfolioPolicy) -> dict[str, float]:
    weights = {symbol: 0.0 for symbol in policy.symbols}
    cash_proxies = [asset.symbol for asset in policy.universe if asset.asset_class == "cash_proxy"]
    if not cash_proxies:
        raise ValueError("portfolio policy must define a cash_proxy asset for defensive fallback")
    weights[cash_proxies[0]] = 1.0
    return weights


def _compute_exposures(weights: Mapping[str, float]) -> tuple[float, float]:
    gross = float(sum(abs(value) for value in weights.values()))
    net = float(sum(weights.values()))
    return gross, net


def _is_finite_number(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _extract_drift_abs(snapshot: Mapping[str, Any]) -> float:
    interp = snapshot.get("interpretability")
    if isinstance(interp, Mapping) and _is_finite_number(interp.get("drift_probe_raw")):
        return abs(float(interp["drift_probe_raw"]))
    audit = snapshot.get("I_t")
    if isinstance(audit, Mapping):
        d_block = audit.get("D_t")
        if isinstance(d_block, Mapping) and _is_finite_number(d_block.get("d_abs")):
            return abs(float(d_block["d_abs"]))
    return 0.0


def compute_macro_degraded_advisory(
    snapshot: Mapping[str, Any],
    policy: PortfolioPolicy,
    prior_target_weights: Mapping[str, float] | None = None,
) -> dict[str, Any] | None:
    """Compute non-executable macro-only advisory weights during micro degradation.

    Inputs:
        snapshot: Weekly Phase 14 snapshot with valid macro tuple (k_hat_t, p_t, s_t).
        policy: Frozen portfolio policy providing rho_buckets and bucket targets.
        prior_target_weights: Optional current/prior weights for advisory deltas.
    Output:
        Advisory dict with official §10.1-§10.3 floor (h_t_lead=0.5, n_t=0) and
        cautious midpoint (h_t_lead=0.75, n_t=0.5) macro risk proxies plus mapped
        non-executable advisory weights, or None when macro signals are absent or
        the week is controlled block/degraded_backfill.
    Time/as-of semantics:
        Uses only values already knowable in the supplied weekly snapshot.
    """

    if str(snapshot.get("mode", "")) != "degraded":
        return None
    if snapshot.get("backfill_mode") in {"block", "degraded_backfill"}:
        return None
    # Suppress advisory if core macro inputs are explicitly marked stale.
    freshness = snapshot.get("freshness")
    if isinstance(freshness, list):
        for record in freshness:
            if (
                isinstance(record, Mapping)
                and str(record.get("source_label") or "") in {"qqq_prices", "fred_macro"}
                and record.get("fresh_enough") is False
            ):
                return None

    k_hat_t = snapshot.get("k_hat_t")
    s_t = snapshot.get("s_t")
    p_t = snapshot.get("p_t")
    if k_hat_t is None or not _is_finite_number(s_t):
        return None
    if not isinstance(p_t, list) or len(p_t) != 5 or not all(_is_finite_number(v) for v in p_t):
        return None
    probs = np.asarray([float(v) for v in p_t], dtype=float)
    if not math.isclose(float(probs.sum()), 1.0, rel_tol=0.0, abs_tol=1e-6):
        return None

    config = load_config()
    omega_t = blended_state_weight(
        probs,
        np.asarray(config.risk.omega_state, dtype=float),
        _extract_drift_abs(snapshot),
        theta_lo=config.drift.theta_lo,
        theta_hi=config.drift.theta_hi,
    )
    risk_floor = compute_risk_score(
        omega_t=omega_t,
        s_t=float(s_t),
        h_t_lead=0.5,
        lambda_rho=config.risk.lambda_rho,
    )
    risk_cautious = compute_risk_score(
        omega_t=omega_t,
        s_t=float(s_t),
        h_t_lead=ADVISORY_MICRO_UNOBSERVED_MIDPOINT_H_LEAD,
        lambda_rho=config.risk.lambda_rho,
    )
    advisory_bucket = policy.locate_rho_bucket(float(risk_cautious.rho_t))
    advisory_weights = _validate_weight_symbols(
        policy.default_state_policy()[advisory_bucket], policy
    )
    advisory_delta: dict[str, float] | None = None
    if prior_target_weights is not None:
        validated_prior = _validate_weight_symbols(prior_target_weights, policy)
        advisory_delta = {
            symbol: float(advisory_weights[symbol] - validated_prior.get(symbol, 0.0))
            for symbol in policy.symbols
        }
    return {
        "advisory_mode": "macro_degraded_advisory",
        "advisory_rho_bucket": advisory_bucket,
        "advisory_macro_risk_floor": float(risk_floor.rho_t),
        "advisory_macro_risk_cautious": float(risk_cautious.rho_t),
        "advisory_target_weights": advisory_weights,
        "advisory_delta_weights": advisory_delta,
    }


def generate_target_weights(
    snapshot: Mapping[str, Any],
    signal_gate: SignalEligibilityResult,
    policy: PortfolioPolicy,
    prior_target_weights: Mapping[str, float] | None = None,
) -> TargetWeightsResult:
    if signal_gate.paper_only is not True or signal_gate.broker_submission_allowed is not False:
        raise ValueError("target weights require paper_only=true and broker_submission_allowed=false")

    limitations = list(policy.known_limitations)
    week_end = str(snapshot.get("week_end", signal_gate.week_end))
    if not signal_gate.signal_eligible:
        if prior_target_weights is not None:
            target_weights = _validate_weight_symbols(prior_target_weights, policy)
            reason = signal_gate.reason
        else:
            target_weights = _defensive_cash_proxy_weights(policy)
            reason = "no_prior_target_defensive_cash_proxy"
        gross_exposure, net_exposure = _compute_exposures(target_weights)
        advisory = compute_macro_degraded_advisory(
            snapshot, policy, prior_target_weights=prior_target_weights
        )
        return TargetWeightsResult(
            week_end=week_end,
            target_weights=target_weights,
            policy_id=policy.policy_id,
            policy_version=policy.policy_version,
            signal_eligible=False,
            generation_mode="hold_prior_or_policy_default",
            rho_bucket=None,
            reason=reason,
            gross_exposure=gross_exposure,
            net_exposure=net_exposure,
            paper_only=True,
            broker_submission_allowed=False,
            known_limitations=limitations,
            advisory_mode=advisory["advisory_mode"] if advisory else None,
            advisory_rho_bucket=advisory["advisory_rho_bucket"] if advisory else None,
            advisory_macro_risk_floor=advisory["advisory_macro_risk_floor"] if advisory else None,
            advisory_macro_risk_cautious=advisory["advisory_macro_risk_cautious"] if advisory else None,
            advisory_target_weights=advisory["advisory_target_weights"] if advisory else None,
            advisory_delta_weights=advisory["advisory_delta_weights"] if advisory else None,
        )

    rho_t = snapshot.get("rho_t")
    if rho_t is None:
        raise ValueError("strict eligible target generation requires rho_t")
    rho_bucket = policy.locate_rho_bucket(float(rho_t))
    target_weights = _validate_weight_symbols(policy.default_state_policy()[rho_bucket], policy)
    gross_exposure, net_exposure = _compute_exposures(target_weights)
    return TargetWeightsResult(
        week_end=week_end,
        target_weights=target_weights,
        policy_id=policy.policy_id,
        policy_version=policy.policy_version,
        signal_eligible=True,
        generation_mode="policy_bucket_mapping",
        rho_bucket=rho_bucket,
        reason="eligible_strict_signal",
        gross_exposure=gross_exposure,
        net_exposure=net_exposure,
        paper_only=True,
        broker_submission_allowed=False,
        known_limitations=limitations,
    )
