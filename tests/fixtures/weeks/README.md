# Fixture Weeks

Three regime archetypes for golden integration tests (G1-G3).

| Week      | Regime           | Source    | s_t  | h_t  | rho_t | k_hat_t |
|-----------|------------------|-----------|------|------|-------|---------|
| 2026-05-15 | Overheating      | **Real**  | 0.94 | 0.002 | 0.66 | 4 |
| 2026-04-18 | Correction       | Synthetic | 0.25 | 0.82  | 0.15 | 2 |
| 2026-04-11 | Fragile-trending | Synthetic | 0.62 | 0.45  | 0.38 | 3 |

## Regime Descriptions

**Overheating (2026-05-15)**: Very high macro momentum, negligible fragility, elevated
breakage risk, expansion cycle regime 4. Engine is aggressively positioned long.
Research cross-check: does research corroborate or find hidden fragility?

**Correction (2026-04-18)**: Decelerating macro momentum, high micro fragility, low
breakage risk, contraction cycle regime 2. Engine is defensively positioned.
Research cross-check: is the correction deeper than engine estimates?

**Fragile-trending (2026-04-11)**: Moderate momentum, moderate-to-high fragility,
moderate breakage risk, regime 3/4 boundary. Mixed signals, caution warranted.
Research cross-check: regime 3 vs 4 boundary call is most sensitive here.

## Fixture Files

Each week directory contains:
- `sanitized_report.json` — the weekly engine output (phase14/15 signals, sanitized)
- `briefing.json` — the research briefing pack (market signals + macro nowcasts)
- `agy_response_agrees.md` / `.json` — scenario: AI corroborates engine, no override
- `agy_response_small_override.md` / `.json` — scenario: AI applies a bounded override
- `agy_response_large_contradiction.md` / `.json` — scenario: AI override exceeds soft-cap

## Synthetic Data Note

The `2026-04-18` and `2026-04-11` fixtures use synthetic signal values designed to
represent distinct cycle regimes. The `briefing.json` values (VIX, GDP, etc.) are
plausible but not historically accurate. They are suitable for testing the pipeline
logic (audit rules + renderer dispatch) but must not be used for any live analysis.
