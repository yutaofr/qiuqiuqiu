# Research-Augmented Weekly Deduction — Design

**Date:** 2026-05-22
**Status:** Approved (brainstorm complete; ready for implementation planning)
**Scope:** Evolve the weekly launchd orchestration so the AI deduction agent performs its own research and synthesizes it with the engine result. Target instrument: QQQ.

---

## 1. Motivation

The current `scripts/run_weekly_orchestration.sh` pipeline ends with `agy` (Claude CLI) reading a sanitized engine JSON and writing a Discord-bound markdown note. The `conductor/weekly_deduction.md` prompt is intentionally read-only and forbids macro guessing — the AI is a *natural-language renderer* of engine state.

This creates a structural blind spot: the engine's macro inputs (FRED-style official series) carry multi-week publication lags. In weeks where macro reality has shifted but official data has not yet caught up, the engine's `s_t` (macro momentum) reads a stale world. The "private wealth advisor" persona at the bottom of the Discord note then transmits this staleness to readers.

**Goal:** allow the AI to fetch high-frequency, market-knowable, point-in-time-compliant research, cross-check the engine's signals against it, and emit a confidence-weighted consultant view — *without* contaminating engine artifacts or breaking the audit trail.

---

## 2. Locked Decisions (from brainstorm)

| Question | Decision |
|---|---|
| Primary outcome | Confirm/contradict engine signals + fill macro-lag gap |
| Research categories | Macro nowcasts, market signals, forward catalysts, news + sentiment |
| Sourcing approach | Hybrid: pre-fetched briefing pack + bounded agy web search |
| Synthesis voice | Confidence-weighted; AI may override engine |
| Override bounds | Soft cap (5pp absolute OR 20% relative, whichever larger) + structured justification for larger |
| Prompt language | Chinese (consistent with v1) |
| CI fidelity | Mock `agy` in CI; real `agy` in a weekly canary job |
| Fixture coverage | Three fixture weeks across distinct regimes (expansion, correction, fragile-trending) |

---

## 3. Architecture

```
┌────────────────────┐
│ 1. Engine (main.py)│  → weekly_report.json  → sanitized_report.json
│    SRD signals     │     [s_t, h_t, rho_t, k_hat_t, delta_weights]
│    strict PIT      │     (unchanged — pristine, locked)
└─────────┬──────────┘
          │
┌─────────▼──────────────────────┐
│ 2. Briefing Fetcher (NEW)      │  → briefing.json
│    fetch_weekly_briefing.py    │     macro nowcasts, market signals,
│    deterministic, PIT-clipped  │     forward catalysts, source manifest
└─────────┬──────────────────────┘
          │
┌─────────▼──────────────────────┐
│ 3. Research-Augmented AI (agy) │  → consultant_note.md
│    reads sanitized + briefing  │  → consultant_override.json (structured)
│    bounded web search for news │
└─────────┬──────────────────────┘
          │
┌─────────▼──────────────────────┐
│ 4. Override Audit + Renderer   │  → override_journal.jsonl (append)
│    validates 9 rules           │  → rendered_insight.md (Discord body)
└────────────────────────────────┘
```

**Invariants:**

- Engine artifacts (`weekly_report.json`, `sanitized_report.json`) are never modified by AI.
- PIT semantics extend to research: every datapoint must have `as_of ≤ week_end Friday 16:15 ET`.
- Override is additive — engine number and consultant number both reach the Discord reader.
- Audit-first: every override (including no-op) appends to `override_journal.jsonl`.
- Engine flow unchanged: rollback = revert `AGY_CMD` to v1 prompt.

---

## 4. Briefing Pack Contract

### 4.1 Schema (`briefing.json`)

Top-level:
```json
{
  "week_end": "YYYY-MM-DD",
  "as_of_utc": "...",
  "fetcher_version": "0.1.0",
  "sources": {
    "macro_nowcasts": {...},
    "market_signals": {...},
    "forward_catalysts": {...},
    "news_sentiment": {"status": "deferred_to_agy_web", "guidance": "..."}
  },
  "degraded_modules": [],
  "manifest_sha256": "..."
}
```

Each item carries `name`, `value`, `as_of`, `source_url`, `confidence` (`high|medium|low`), and `engine_corresponds_to` (the engine signal it confirms/contradicts).

### 4.2 v1 Source Set

| Category | Items | Adapter |
|---|---|---|
| Macro nowcasts | GDPNow, PMI flash, weekly jobless claims, Fed Funds futures-implied rate | `adapters/gdpnow.py`, extended FRED client, `adapters/cme_ff.py` |
| Market signals | VIX, MOVE, 2s10s, XLK/XLF 5d rel, % above 200d MA QQQ, **NDX 25-delta skew**, **SOXX vs QQQ 5d rel**, **top-5 concentration** | `adapters/market_signals.py` (yfinance) + reuse of existing Invesco holdings capture |
| Forward catalysts | FOMC, CPI, NFP dates, QQQ top-10 earnings calendar | `adapters/earnings.py` + `configs/macro_calendar.yaml` |
| News sentiment | (deferred to `agy` web search, citation-enforced) | — |

**Network dependencies v1:** yfinance + FRED only (already in `.env`). Paid APIs deferred to Phase 2.

### 4.3 Degradation Contract

Per-source status enum: `ok | degraded | unavailable`. The fetcher **never raises** on a single-source failure; it returns a complete briefing with `degraded_modules` populated. Matches the engine's existing graceful-degradation philosophy.

### 4.4 Determinism

`manifest_sha256` is computed over all sorted item values + as_of dates. Same hash → same briefing → replay determinism preserved (paired with deterministic `agy` temperature).

---

## 5. Prompt + Output Format

### 5.1 Prompt Evolution

New file `conductor/weekly_deduction_v2.md`. Old `weekly_deduction.md` retained for rollback. `AGY_CMD` switches to v2 once verified.

v2 structure:
1. Role: 资深量化策略架构师 + 高级宏观研究员 (combined)
2. Inputs: sanitized JSON + briefing JSON + bounded web search for news only
3. PIT rules: all evidence dated ≤ week_end; cite publish dates
4. Signal map: explicit table mapping briefing items → engine signals
5. Synthesis: per engine signal, declare stance (see enum below)
6. Override: rules for emitting `consultant_override.json`
7. Guardrails: read-only, no fabrication, citation required for news
8. Output: markdown to stdout + structured JSON sidecar

### 5.2 Stance Enum

| Stance | Glyph | Meaning |
|---|---|---|
| `corroborated` | ✅ 印证 | Multiple research items independently confirm engine |
| `consistent` | ➖ 一致 | No contradicting evidence; data silent or weakly supportive |
| `tension_softer` | ⬇️ 偏弱 | Research implies engine reading is too aggressive |
| `tension_stronger` | ⬆️ 偏强 | Research implies engine reading is too conservative |
| `contradiction` | ⛔ 矛盾 | Research and engine point opposite directions (sign-flip-eligible) |
| `insufficient_evidence` | ❔ 数据不足 | Briefing degraded or no citable news within PIT window |

Confidence tag (appended to non-trivial stances): `high | medium | low`.

### 5.3 Discord Output Layout

```markdown
### 周期状态观察
(3-5 engine-anchored observations — v1 spec)

[⚠️ 顾问调整 block]                                   ← only when override applied
> ⚠️ **顾问调整**
> 引擎建议：QQQ +28%   →   顾问建议：QQQ +16%   （较上周持仓：-4%）
> 触发信号：h_t 矛盾 (微观脆弱被低估)
> 研究依据：[briefing:top5_concentration]、[briefing:ndx_25d_skew]、[news:Reuters,2026-05-14]

### 外部研究交叉验证                                   ← NEW
| 引擎信号 | 引擎值 | 研究证据 | 立场 |
|---|---|---|---|
| `s_t` 宏观动能 | ... | ... | ✅ 一致 |
| `h_t` 微观脆弱 | ... | ... | ⚠️ 偏高 |
| `rho_t` 断裂风险 | ... | ... | ✅ 一致 |
| `k_hat_t` 周期 regime | ... | ... | ✅ 一致 |

**前瞻催化**（下两周）：...

**系统结论**：(v1 spec; may reference override if emitted)

---

[私人理财顾问总结]
(v1 spec; uses consultant-adjusted weights if override emitted)
```

Override block deliberately placed **above** the validation table — it's the most novel information of the week and must not be buried.

### 5.4 Citation Rules

- Briefing items: `[briefing:fred_macro.indpro_index]` — deterministic, internal. Category names match the briefing.json `sources` keys (`gdpnow`, `fred_macro`, `fed_funds`, `market_signals`, `macro_calendar`, `earnings`).
- News from web: `[news:<publisher>,<YYYY-MM-DD>,"<claim>"]`. Publish date `> week_end` → automatic rejection.
- Hallucination prevention: any sentence asserting a market fact without a citation tag is a prompt violation.

### 5.5 Structured Sidecar (`consultant_override.json`)

Emitted **every week** regardless of whether an override is applied. Schema:

```json
{
  "week_end": "...",
  "agrees_with_engine": true|false,
  "override_applied": true|false,
  "research_findings": [
    {"engine_signal": "s_t", "engine_value": 0.87, "stance": "corroborated",
     "confidence": "high",
     "evidence_refs": ["briefing:...", "briefing:..."]}
  ],
  "news_citations": [...],
  "delta_weights_engine": {...},
  "delta_weights_consultant": {...},
  "override_magnitude_pct": 0.0,
  "override_justification": null  // or structured object — see §6.3
}
```

Exactly one `research_findings` entry per engine signal (`s_t`, `h_t`, `rho_t`, `k_hat_t`) is required. Stance coverage enforced by audit.

---

## 6. Override Audit Layer

### 6.1 New Script: `scripts/audit_override.py`

Runs **between** `agy` invocation and `send_insight.py`. Pure rule-based — no LLM in the audit path. Inputs: `consultant_override.json` + `sanitized_report.json` + `briefing.json`.

### 6.2 Nine Validation Rules

| # | Rule | Failure code |
|---|---|---|
| 1 | Schema validity, enum-valid stances | `rejected_schema_violation` |
| 2 | All citations dated ≤ `week_end` | `rejected_pit_violation` |
| 3 | Every non-`insufficient_evidence` stance ≥1 citation | `rejected_uncited_claim` |
| 4 | Soft-cap: dual-bound (5pp abs OR 20% rel) — exceeds requires `contradiction` stance + structured justification | `rejected_unbounded_override` |
| 5 | Sign-flip: any `delta_weights_consultant[k]` opposite-sign vs engine requires `contradiction` stance for that signal | `rejected_unjustified_sign_flip` |
| 6 | **Stance coverage**: exactly one entry per engine signal | `rejected_incomplete_coverage` |
| 7 | **Evidence-ref resolution**: every `briefing:*` ref resolves to an item in this week's briefing | `rejected_phantom_citation` |
| 8 | **News citation date parsing**: every `news:*` citation has parseable ISO date ≤ `week_end` | `rejected_pit_violation` |
| 9 | **Stance-to-action consistency**: `corroborated` stance cannot pair with consultant weight moving opposite to engine | `rejected_incoherent_stance` |

All must pass; any failure → engine-only Discord output (degraded mode) + error webhook alert.

### 6.3 Structured Justification (for large overrides)

When override exceeds soft cap, `override_justification` must be an object, not free text:

```json
{
  "contradiction_signal": "h_t",
  "research_basis": [
    {"ref": "briefing:...", "interpretation": "..."},
    {"ref": "briefing:...", "interpretation": "..."}
  ],
  "counterfactual": "If h_t were correctly ~0.65 instead of 0.42, engine would shrink long exposure by ~15pp.",
  "confidence": "medium"
}
```

Audit enforces: ≥2 `research_basis` entries; ≥1 must be `briefing:*` (not pure news); `counterfactual` non-empty and references a specific engine signal value.

### 6.4 Override Journal (`override_journal.jsonl`)

Append-only, one line per week:

```json
{"week_end": "...", "run_id": "...", "audit_result": "accepted",
 "engine_delta_weights": {...}, "consultant_delta_weights": {...},
 "override_magnitude_pct": 12.4,
 "stances": {"s_t": "corroborated:high", "h_t": "tension_stronger:medium", ...},
 "news_citation_count": 3, "briefing_manifest_sha256": "...",
 "audit_check_results": {"schema": "ok", ..., "stance_coverage": "ok"},
 "audit_timestamp_utc": "..."}
```

Forensic tools (`jq`, pandas `read_json(lines=True)`) work directly. The journal builds a labeled dataset over time for evaluating whether AI overrides correlate with realized returns.

### 6.5 `run_status.json` Extension

Two new optional fields: `override_summary` and `briefing_health`. Backward compatible.

### 6.6 Alert Routing

`configs/audit_alerts.yaml` (to be populated during implementation by domain owner):
```yaml
alert_routing:
  schema_violation:       {channel: error_webhook, severity: warn}
  pit_violation:          {channel: error_webhook, severity: error}
  uncited_claim:          {channel: error_webhook, severity: warn}
  unbounded_override:     {channel: ?, severity: ?}    # to fill
  unjustified_sign_flip:  {channel: ?, severity: ?}    # to fill
  phantom_citation:       {channel: error_webhook, severity: error}
  incoherent_stance:      {channel: error_webhook, severity: error}
```

---

## 7. Testing Strategy

### 7.1 Layout

```
tests/
  briefing/      — per-adapter + PIT clipping + determinism + degradation
  audit/         — per-rule + journal append-only + parametrized soft-cap matrix
  integration/   — e2e with mocked agy + override accepted/rejected paths
  fixtures/weeks/<DATE>/  — frozen sanitized_report, briefing, mock agy responses
```

### 7.2 Critical Test Categories

1. **PIT enforcement (top priority):** each adapter fed mixed-vintage data; assert only `publish_date ≤ week_end` items survive.
2. **Audit determinism:** pure function of inputs; full parametrized matrix for soft-cap and sign-flip rules.
3. **Golden-file integration:** 3 fixture weeks × 3 agy response variants = 9 frozen output baselines.
4. **Degradation:** briefing partial, briefing unavailable, sidecar malformed — each verified to fall back gracefully.

### 7.3 Fixture Weeks

| Fixture | Regime | Purpose |
|---|---|---|
| `2026-05-15` (or current) | `k_hat_t = 3` overheating, engine confident | "Engine sure → AI corroborates" path |
| Historical correction week | `k_hat_t = 4-5`, engine de-risking | Tests behavior in violent disagreement scenarios |
| Historical fragile-trending week | high `h_t` divergence | The macro-lag-gap scenario this design targets |

For each: 3 mocked agy responses (agrees / small override / contradiction with large override) = 9 golden files.

### 7.4 CI / Canary Tiers

| Tier | Trigger | Real agy | Purpose |
|---|---|---|---|
| Unit | every push | no | logic bugs |
| Golden integration | every push | mocked | contract regressions |
| Weekly canary | scheduled launchd, separate from prod | yes (dry-run) | prompt/model drift, source breakage |
| Manual smoke | before prompt changes | yes (dry-run) | human-eye validation |

### 7.5 Coverage Targets

- Adapters: 100% line coverage on fetch + PIT logic.
- Audit rules: 100% branch coverage on all nine rules.
- Integration: covered by golden fixtures (not line-count).

---

## 8. Rollout Plan (high level — to be expanded in implementation plan)

1. Build briefing fetcher + adapters + tests (no orchestration change yet).
2. Build audit script + journal + tests (with mocked agy fixtures only).
3. Author `conductor/weekly_deduction_v2.md`; run side-by-side with v1 against historical weeks; human-review output.
4. Modify `scripts/run_weekly_orchestration.sh` to insert briefing fetch + audit stages, gated by env var `WEEKLY_RESEARCH_MODE=v2`.
5. Run two parallel weeks: v1 default, v2 shadow (no Discord post for v2; outputs compared offline).
6. Flip default to v2 once two clean canary runs confirm stability.
7. Add weekly canary job to launchd as a separate launchd plist.

---

## 9. Open Implementation-Phase Items

These are deferred to the implementation plan, not the design:

- `configs/macro_calendar.yaml` content (domain-curated event list).
- `configs/audit_alerts.yaml` routing for `unbounded_override` and `unjustified_sign_flip` (operator tolerance call).
- Soft-cap parametrize matrix boundary cases (domain-curated rows for pytest).
- Specific historical weeks chosen for fixtures #2 and #3.

---

## 10. Out of Scope (Phase 2+)

- Paid data feeds (Polygon, Benzinga, CFTC).
- Options gamma exposure modeling.
- Sentiment series (AAII, NAAIM).
- Multi-instrument support (current scope: QQQ only).
- Automated learning from override journal → engine recalibration loop.
