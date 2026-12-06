# Ops Status Summary

Current status: DEGRADE
Reason: h_t unavailable for this week: micro data window not satisfied
Operator action: see docs/OPS_RUNBOOK.md §2.2

## Snapshot

- required_week_end: 2026-12-04
- latest_available_week_end: 2026-12-04
- published_at: 2026-12-06T20:57:38Z
- current_mode: degraded
- operational_sla_cutoff: SAT 12:00 America/New_York

## Operational Dimensions

- signal_validity: WARN (k_hat_t_changed; p_t_changed)
- execution_readiness: DEGRADE (h_t unavailable for this week: micro data window not satisfied)
- data_health: WARN (snapshot for week_end 2026-12-04 published at 2026-12-06T20:57:38Z after SLA cutoff 2026-12-05T17:00:00Z)

## Runbook

- path: docs/OPS_RUNBOOK.md
- references: §2.2, §3.1, §4.1

## Alerts

- [DEGRADE] execution_readiness / execution_degraded: h_t unavailable for this week: micro data window not satisfied (§3.1)
- [WARN] data_health / late_snapshot_publication: snapshot for week_end 2026-12-04 published at 2026-12-06T20:57:38Z after SLA cutoff 2026-12-05T17:00:00Z (§2.2)
- [WARN] signal_validity / material_revision_latest_week: k_hat_t_changed; p_t_changed (§4.1)
