# Phase 15 Execution Sandbox Report

## Summary

- week_end: 2026-11-27
- phase14_snapshot_hash: 93a2f14c4636d6c63f4240a9eb50adca0dce27f7e6db1438edc96afd024b0182
- signal_eligible: false
- execution_allowed: false
- target_generation_mode: hold_prior_or_policy_default
- rebalance_required: false
- orders_count: 0
- estimated_turnover: 0.0
- estimated_slippage_cost: 0.0
- estimated_commission: 0.0
- estimated_total_cost: 0.0
- paper_only: true
- broker_submission_allowed: false
- reason: not_strict_mode

## Target Weights

{
  "BIL": 0.4,
  "QQQ": 0.6
}

## Delta

{
  "BIL": 0.0,
  "QQQ": 0.0
}

## Macro Degraded Advisory (Non-Executable)

- advisory_mode: macro_degraded_advisory
- advisory_rho_bucket: risk_mid
- advisory_macro_risk_floor: 0.000001
- advisory_macro_risk_cautious: 0.375000
- execution_allowed: false (macro-only reference while micro layer is unavailable)

{
  "BIL": 0.4,
  "QQQ": 0.6
}

## Known Limitations

- 当前 Target Weights 采用阶梯式离散映射，在 rho_t 边界附近可能触发高换手。Phase 15 不优化该策略平滑问题，只记录其摩擦成本。

## Orders

- orders_count: 0
