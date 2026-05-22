# Research-Augmented Weekly Deduction — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Evolve the weekly launchd job so the AI agent fetches its own PIT-compliant research, cross-checks engine signals, and may emit a bounded consultant override — gated by a 9-rule deterministic audit and recorded in an append-only journal.

**Architecture:** Four-stage pipeline (engine → briefing fetcher → research-augmented agy → override audit + Discord renderer). Engine artifacts remain pristine. AI override is additive, audited, and journaled. Rollback path = revert `AGY_CMD` to v1 prompt.

**Tech Stack:** Python 3.13, yfinance 0.2.54, pandas 3.0.1, pytest 9, FRED REST API, Atlanta Fed GDPNow CSV, `agy` (Claude CLI), launchd, Discord webhook.

**Design reference:** `docs/plans/2026-05-22-research-augmented-deduction-design.md` (all section references below refer to this doc unless noted otherwise).

**Conventions:**
- Tests in `tests/briefing/`, `tests/audit/`, `tests/integration/`. Mirror existing repo convention (snake_case `test_*.py`).
- Source code under `src/briefing/`, `src/audit/`, `src/adapters/`. Mirror `src/output/` pattern.
- Every task = failing test → minimal impl → passing test → commit. No untested code (AGENTS.md hard rule).
- Commit messages follow existing repo style (`feat:`, `test:`, `fix:`, `docs:`).
- No look-ahead bias: every adapter PIT-clips to `week_end Friday 16:15 ET`.

---

## Phase A: Briefing Pack Foundation

Goal: build the scaffold + the simplest adapter (market signals via yfinance) end-to-end before tackling harder sources.

### Task A1: Create briefing module skeleton + schema dataclasses

**Files:**
- Create: `src/briefing/__init__.py`
- Create: `src/briefing/schema.py`
- Create: `tests/briefing/__init__.py`
- Create: `tests/briefing/test_schema.py`

**Step 1: Write the failing test**

```python
# tests/briefing/test_schema.py
from datetime import date, datetime, timezone
from src.briefing.schema import BriefingItem, BriefingSource, Briefing

def test_briefing_item_roundtrip():
    item = BriefingItem(
        name="vix_close", value=14.2,
        as_of=date(2026, 5, 15),
        source_url="https://example.com",
        confidence="medium",
        engine_corresponds_to="rho_t",
    )
    payload = item.to_dict()
    assert payload["name"] == "vix_close"
    assert payload["as_of"] == "2026-05-15"
    assert payload["engine_corresponds_to"] == "rho_t"

def test_briefing_assembly_manifest_sha_deterministic():
    src = BriefingSource(status="ok", items=[
        BriefingItem(name="a", value=1.0, as_of=date(2026, 5, 15),
                     source_url="u", confidence="high", engine_corresponds_to="s_t"),
    ])
    brief1 = Briefing(week_end=date(2026, 5, 15),
                     as_of_utc=datetime(2026, 5, 15, 20, 15, tzinfo=timezone.utc),
                     fetcher_version="0.1.0",
                     sources={"market_signals": src})
    brief2 = Briefing(week_end=date(2026, 5, 15),
                     as_of_utc=datetime(2026, 5, 15, 20, 15, tzinfo=timezone.utc),
                     fetcher_version="0.1.0",
                     sources={"market_signals": src})
    assert brief1.manifest_sha256() == brief2.manifest_sha256()
```

**Step 2: Run test to verify it fails**

Run: `pytest tests/briefing/test_schema.py -v`
Expected: FAIL — module `src.briefing.schema` not found.

**Step 3: Implement `src/briefing/schema.py`**

Use frozen dataclasses, ISO date strings in `to_dict`, sha256 over a deterministic JSON dump (`sort_keys=True`, no `as_of_utc` in hash — hash is over data, not fetch wall-clock). Stance/confidence enums are simple `Literal[...]` types.

**Step 4: Run test to verify it passes**

Run: `pytest tests/briefing/test_schema.py -v`
Expected: PASS (2 tests).

**Step 5: Commit**

```bash
git add src/briefing/ tests/briefing/
git commit -m "feat(briefing): add briefing pack schema dataclasses"
```

---

### Task A2: PIT clipping helper

**Files:**
- Create: `src/briefing/pit.py`
- Create: `tests/briefing/test_pit.py`

**Step 1: Write the failing tests** (covering Friday 16:15 ET cutoff, naive vs tz-aware date)

```python
# tests/briefing/test_pit.py
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from src.briefing.pit import week_end_cutoff_utc, is_pit_compliant

def test_week_end_cutoff_returns_friday_1615_ET_in_utc():
    cutoff = week_end_cutoff_utc(date(2026, 5, 15))
    expected = datetime(2026, 5, 15, 16, 15, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
    assert cutoff == expected

def test_pit_rejects_publish_after_cutoff():
    assert is_pit_compliant(datetime(2026, 5, 16, 0, 0, tzinfo=timezone.utc),
                            week_end=date(2026, 5, 15)) is False

def test_pit_accepts_publish_at_or_before_cutoff():
    cutoff = week_end_cutoff_utc(date(2026, 5, 15))
    assert is_pit_compliant(cutoff, week_end=date(2026, 5, 15)) is True
    assert is_pit_compliant(cutoff.replace(hour=0), week_end=date(2026, 5, 15)) is True

def test_pit_accepts_naive_date_as_of():
    assert is_pit_compliant(date(2026, 5, 15), week_end=date(2026, 5, 15)) is True
    assert is_pit_compliant(date(2026, 5, 16), week_end=date(2026, 5, 15)) is False
```

**Step 2: Run** — Expected: FAIL (module missing).

**Step 3: Implement `src/briefing/pit.py`** — small pure functions:
- `week_end_cutoff_utc(week_end: date) -> datetime`: Fri 16:15 ET → UTC
- `is_pit_compliant(ts: datetime|date, week_end: date) -> bool`: accepts both `datetime` and `date`; naive `date` is treated as end-of-day of that date.

**Step 4: Run** — Expected: PASS (4 tests).

**Step 5: Commit**

```bash
git add src/briefing/pit.py tests/briefing/test_pit.py
git commit -m "feat(briefing): add PIT clipping helper with Friday 16:15 ET cutoff"
```

---

### Task A3: First adapter — market signals via yfinance (VIX, MOVE, 2s10s)

**Files:**
- Create: `src/adapters/__init__.py`
- Create: `src/adapters/market_signals.py`
- Create: `tests/briefing/test_adapter_market_signals.py`
- Create: `tests/fixtures/yfinance_market_signals_2026-05-15.json` (canned response — script its capture below)

**Step 1: Capture fixture** (one-time, manual)

```bash
python3 -c "
import yfinance as yf, json
from datetime import date
end = date(2026, 5, 15)
data = {}
for sym in ['^VIX', '^MOVE', '^TNX', '^FVX', 'XLK', 'XLF', '^NDX']:
    h = yf.Ticker(sym).history(start='2026-05-08', end='2026-05-16', auto_adjust=False)
    data[sym] = h.reset_index().to_dict(orient='records')
print(json.dumps(data, default=str, indent=2))
" > tests/fixtures/yfinance_market_signals_2026-05-15.json
```

**Step 2: Write the failing test**

```python
# tests/briefing/test_adapter_market_signals.py
import json, pathlib
from datetime import date
from unittest.mock import patch
import pandas as pd
from src.adapters.market_signals import fetch_market_signals

FIXTURE = pathlib.Path("tests/fixtures/yfinance_market_signals_2026-05-15.json")

def _build_mock_history():
    raw = json.loads(FIXTURE.read_text())
    def _ticker_history(self):
        sym = self.ticker if hasattr(self, "ticker") else self._symbol
        df = pd.DataFrame(raw[sym])
        df["Date"] = pd.to_datetime(df["Date"])
        return df.set_index("Date")
    return _ticker_history

def test_market_signals_clips_to_week_end_and_emits_expected_items(monkeypatch):
    raw = json.loads(FIXTURE.read_text())
    def _fake_history(self, *a, **kw):
        sym = self.ticker
        df = pd.DataFrame(raw[sym])
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")
    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert {"vix_close", "move_close", "yield_curve_2s10s_bps", "xlk_vs_xlf_5d_rel"}.issubset(names)
    for item in src.items:
        assert item.as_of <= date(2026, 5, 15)
        assert item.engine_corresponds_to in {"s_t", "h_t", "rho_t", "k_hat_t"}
    assert src.status == "ok"

def test_market_signals_returns_degraded_on_empty_history(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker.history",
                        lambda self, *a, **kw: pd.DataFrame())
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    assert src.status in {"degraded", "unavailable"}
```

**Step 3: Run** — Expected: FAIL (adapter missing).

**Step 4: Implement `src/adapters/market_signals.py`**

Function signature: `fetch_market_signals(week_end: date) -> BriefingSource`.

Pull `^VIX`, `^MOVE`, `^TNX` (10y), `^FVX` (2y proxy via 5y or use `^IRX`), `XLK`, `XLF`. PIT-clip each ticker's bars to `<= week_end`. Compute:
- `vix_close`, `move_close`: last close ≤ week_end.
- `yield_curve_2s10s_bps`: 10y minus 2y, in basis points.
- `xlk_vs_xlf_5d_rel`: 5-day return XLK minus 5-day return XLF.

If any required ticker has zero rows, mark source `degraded` and emit only the items we could compute. If *all* fail, mark `unavailable`.

**Step 5: Run** — Expected: PASS (2 tests).

**Step 6: Commit**

```bash
git add src/adapters/market_signals.py tests/briefing/test_adapter_market_signals.py tests/fixtures/yfinance_market_signals_2026-05-15.json
git commit -m "feat(adapters): add yfinance market signals adapter with PIT clipping"
```

---

### Task A4: Briefing assembler + CLI entry point

**Files:**
- Create: `src/briefing/assemble.py`
- Create: `scripts/fetch_weekly_briefing.py`
- Create: `tests/briefing/test_assemble.py`

**Step 1: Write the failing test**

```python
# tests/briefing/test_assemble.py
import json, pathlib
from datetime import date
import pandas as pd
from src.briefing.assemble import build_briefing

def test_build_briefing_emits_complete_envelope(monkeypatch, tmp_path):
    raw = json.loads(pathlib.Path("tests/fixtures/yfinance_market_signals_2026-05-15.json").read_text())
    def _fake_history(self, *a, **kw):
        df = pd.DataFrame(raw[self.ticker])
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")
    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    brief = build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "briefing.json")
    payload = json.loads((tmp_path / "briefing.json").read_text())
    assert payload["week_end"] == "2026-05-15"
    assert "sources" in payload
    assert "manifest_sha256" in payload
    assert isinstance(payload.get("degraded_modules"), list)
```

**Step 2: Run** — Expected: FAIL.

**Step 3: Implement** — `build_briefing` calls each registered adapter, catches per-adapter exceptions (logs to stderr, sets source status to `unavailable`), assembles `Briefing`, writes JSON atomically (`tmp` + `os.replace`). Initially only `market_signals` is registered; later phases append.

Then `scripts/fetch_weekly_briefing.py` — thin argparse wrapper: `--week-end YYYY-MM-DD --output PATH`. Exits non-zero only on catastrophic failure (e.g., output path unwritable); per-source failures degrade gracefully.

**Step 4: Run** — Expected: PASS.

**Step 5: Commit**

```bash
git add src/briefing/assemble.py scripts/fetch_weekly_briefing.py tests/briefing/test_assemble.py
git commit -m "feat(briefing): add assembler and CLI entry point"
```

---

## Phase B: Remaining Adapters

Build the other adapters one-by-one. Each follows the same TDD pattern as A3.

### Task B1: GDPNow adapter

**Files:**
- Create: `src/adapters/gdpnow.py`
- Create: `tests/briefing/test_adapter_gdpnow.py`
- Create: `tests/fixtures/gdpnow_csv_2026-05-15.csv`

Source: Atlanta Fed `https://www.atlantafed.org/-/media/documents/cqer/researchcq/gdpnow/RealGDPTrackingSlides.pdf` — actually use the CSV at `https://www.atlantafed.org/-/media/documents/cqer/researchcq/gdpnow/gdpnow-forecast-evolution.csv`. Fixture: capture once, redact path.

**Test:**
- Adapter clips to rows with `Forecast Date ≤ week_end`.
- Returns single `BriefingItem` for the most recent in-window forecast.
- `engine_corresponds_to = "s_t"`.
- Empty CSV → source `unavailable`.

**Implement:** `requests.get(url, timeout=10)` → `pandas.read_csv(StringIO(...))` → filter rows → take last. Use `monkeypatch` on `requests.get` in test.

**Commit:** `feat(adapters): add Atlanta Fed GDPNow adapter`

---

### Task B2: FRED PMI flash + jobless claims adapter

**Files:**
- Create: `src/adapters/fred_macro.py`
- Modify: existing FRED client if present (`grep -r "fredapi\|FRED_API_KEY" src/` first to locate)
- Create: `tests/briefing/test_adapter_fred_macro.py`
- Create: `tests/fixtures/fred_icsa_2026-05-15.json`
- Create: `tests/fixtures/fred_pmi_2026-05-15.json`

Use FRED realtime API: `series/observations?series_id=ICSA&realtime_start=...&realtime_end=...&api_key=...`. **Critical:** `realtime_end = week_end` enforces vintage-as-of-week-end (FRED's built-in PIT).

**Test:**
- Adapter passes `realtime_end=week_end` to mocked HTTP call.
- Returns `BriefingItem` for ICSA (`engine_corresponds_to="s_t"`) and a PMI item when available (PMI is harder — may use S&P proxy ID).
- PMI degraded (FRED doesn't always carry flash) → marked degraded but ICSA still emitted.

**Implement:** Function `fetch_fred_macro(week_end: date) -> BriefingSource`. Reads `FRED_API_KEY` from env. On 200 → parse JSON → emit items. On non-200 or network error → source unavailable.

Register adapter in `src/briefing/assemble.py`.

**Commit:** `feat(adapters): add FRED macro nowcast adapter (ICSA, PMI flash)`

---

### Task B3: Fed Funds futures-implied rate adapter

**Files:**
- Create: `src/adapters/fed_funds.py`
- Create: `tests/briefing/test_adapter_fed_funds.py`
- Create: `tests/fixtures/yfinance_zq_2026-05-15.json` (CME ZQ contracts via yfinance front-month proxy)

Use yfinance `ZQ=F` (Fed Funds front-month) close. Implied rate = `100 - close`.

**Test:** Adapter clips to last close ≤ week_end; emits `BriefingItem(name="fed_funds_futures_front_implied_rate", engine_corresponds_to="s_t")`.

**Commit:** `feat(adapters): add CME Fed Funds futures-implied rate adapter`

---

### Task B4: QQQ-specific signals (NDX skew, SOXX rel, top-5 concentration)

**Files:**
- Modify: `src/adapters/market_signals.py` (extend, not new file — these are conceptually market signals)
- Modify: `tests/briefing/test_adapter_market_signals.py` (add three tests)
- Create: `tests/fixtures/ndx_options_2026-05-15.json` (yfinance options chain snapshot)
- Existing: reuse `captures/` or `normalized/` Invesco holdings file for top-5 concentration

**Implementation notes:**
- **NDX 25-delta skew:** yfinance `yf.Ticker("^NDX").option_chain(<nearest-expiry-30d>)`. Compute implied vol at 25-delta put minus 25-delta call. If options chain unavailable, mark item missing but source still `ok` (skew is one of many).
- **SOXX vs QQQ 5d rel:** simple price-return difference.
- **Top-5 concentration:** read latest Invesco holdings file in `normalized/` with `as_of ≤ week_end`, sum weights of AAPL+MSFT+NVDA+GOOGL+AMZN.

**Test** each with its own fixture. Per-item failures degrade individually (source stays `ok` if at least one item present).

**Commit:** `feat(adapters): add NDX skew, SOXX-QQQ rel, top-5 concentration items`

---

### Task B5: Earnings calendar + static macro_calendar.yaml

**Files:**
- Create: `src/adapters/earnings.py`
- Create: `configs/macro_calendar.yaml` (hand-curated; see Section 9 of design)
- Create: `src/adapters/macro_calendar.py` (reads YAML)
- Create: `tests/briefing/test_adapter_earnings.py`
- Create: `tests/briefing/test_adapter_macro_calendar.py`

**`configs/macro_calendar.yaml` initial content** (you to refine before merge — see "Domain input" below):

```yaml
# Forward catalysts the consultant cares about. PIT-safe by construction.
look_ahead_weeks: 4
events:
  - {name: "FOMC", recurrence: "fomc_schedule", source: "manual"}
  - {name: "CPI", recurrence: "monthly_bls", source: "manual"}
  - {name: "NFP", recurrence: "first_friday", source: "manual"}
qqq_top10_tickers: [AAPL, MSFT, NVDA, GOOGL, AMZN, META, TSLA, AVGO, COST, NFLX]
```

**Domain input request:** Refine this YAML before merge — confirm the 10 ticker list (Invesco's current top-10 may differ slightly from above), set `look_ahead_weeks`, and add specific FOMC/CPI/NFP dates for the next 12 months in a `manual_events:` block. Approximately 15 lines of YAML.

**Test:** Earnings adapter reads top-10 tickers, calls yfinance `Ticker.calendar` for each, returns events with `date > week_end` and `date ≤ week_end + look_ahead_weeks*7`. Macro calendar adapter reads manual events similarly.

**Commit:** `feat(adapters): add earnings calendar and macro event calendar adapters`

---

### Task B6: Register all adapters + briefing determinism test

**Files:**
- Modify: `src/briefing/assemble.py`
- Modify: `tests/briefing/test_assemble.py`

Register all adapters built in B1-B5. Add test:

```python
def test_briefing_manifest_sha_stable_across_runs(monkeypatch, tmp_path):
    # ... patch all HTTP calls with the same fixtures ...
    brief1 = build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "b1.json")
    brief2 = build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "b2.json")
    p1 = json.loads((tmp_path / "b1.json").read_text())
    p2 = json.loads((tmp_path / "b2.json").read_text())
    assert p1["manifest_sha256"] == p2["manifest_sha256"]
```

**Commit:** `feat(briefing): register all adapters and verify manifest determinism`

---

## Phase C: Override Audit (the 9 rules)

Goal: build the deterministic gatekeeper. Pure JSON-in / JSON-out — no LLM in this path.

### Task C1: Audit module skeleton + Pydantic models for consultant_override.json

**Files:**
- Create: `src/audit/__init__.py`
- Create: `src/audit/models.py` (dataclasses or pydantic — match repo style; existing code uses dataclasses, stick with that)
- Create: `tests/audit/__init__.py`
- Create: `tests/audit/test_models.py`

**Test:** Round-trip parse of a hand-written `consultant_override.json` example into dataclasses and back to dict; field validation on enums.

**Commit:** `feat(audit): add consultant_override.json dataclasses`

---

### Task C2: Rule 1 — Schema validity

**Files:**
- Create: `src/audit/rules.py`
- Create: `tests/audit/test_rule_schema.py`

**Test cases:**
- Valid full override → `AuditResult(ok=True)`.
- Missing required field (`week_end`) → `rejected_schema_violation` with field name.
- Stance enum invalid (`"foo"`) → rejected.
- Confidence enum invalid → rejected.

**Implement:** `check_schema(data: dict) -> AuditCheckResult`. Pure function.

**Commit:** `feat(audit): rule 1 - schema validity check`

---

### Task C3: Rule 2 — PIT compliance on citations

**Files:**
- Modify: `src/audit/rules.py`
- Create: `tests/audit/test_rule_pit.py`

**Test cases:**
- All citations dated ≤ week_end → ok.
- One news citation dated `week_end + 1` → `rejected_pit_violation` listing the offending ref.
- One `briefing:*` ref resolves to item with `as_of > week_end` → rejected.

**Implement:** `check_pit_compliance(override, briefing, week_end)`. Iterates `research_findings[*].evidence_refs` + `news_citations`.

**Commit:** `feat(audit): rule 2 - PIT compliance check`

---

### Task C4: Rule 3 — Citation completeness

**Files:**
- Modify: `src/audit/rules.py`
- Create: `tests/audit/test_rule_citation.py`

**Test cases:**
- Every non-`insufficient_evidence` finding has ≥1 evidence ref → ok.
- `corroborated` stance with empty `evidence_refs` → `rejected_uncited_claim`.
- `insufficient_evidence` stance with empty refs → ok (allowed).

**Commit:** `feat(audit): rule 3 - citation completeness check`

---

### Task C5: Rule 4 — Soft-cap (dual-bound)

**Files:**
- Modify: `src/audit/rules.py`
- Create: `tests/audit/test_rule_soft_cap.py`

**Test cases (parametrized matrix):**

```python
import pytest
@pytest.mark.parametrize("engine,consultant,expect_ok,reason", [
    (0.40, 0.32, True,  None),               # 8pp abs, 20% rel — at the edge, accept
    (0.40, 0.31, False, "unbounded_override"), # 9pp abs, 22.5% rel — exceeds both bounds
    (0.10, 0.05, True,  None),               # 5pp abs, 50% rel — abs bound saves it
    (0.10, 0.04, False, "unbounded_override"), # 6pp abs, 60% rel — exceeds both
    (0.50, 0.40, True,  None),               # 10pp abs, 20% rel — at edge
    # Domain owner to add 3-5 more rows here
])
def test_soft_cap_dual_bound(engine, consultant, expect_ok, reason):
    ...
```

**Domain input request:** Add 3-5 more boundary rows that match how the engine's `delta_weights` actually distributes in your data (look at `outputs/weekly/*/run_status.json` history). Specifically: what does an "extreme" engine value look like in practice? 0.6? 0.8?

**Implement:** Rule allows override if `abs(consultant - engine) ≤ 0.05` OR `abs((consultant - engine) / engine) ≤ 0.20` (handle engine=0 edge case: any non-zero consultant is unbounded relative; fall back to absolute only). If exceeds both, require `contradiction` stance for ≥1 finding AND structured `override_justification` (object, not string).

**Commit:** `feat(audit): rule 4 - dual-bound soft-cap with structured justification`

---

### Task C6: Rule 5 — Sign-flip

**Files:**
- Modify: `src/audit/rules.py`
- Create: `tests/audit/test_rule_sign_flip.py`

**Test cases:**
- Engine `+0.4`, consultant `+0.3` → not a flip; ok.
- Engine `+0.4`, consultant `-0.1` with `contradiction` stance for that signal → ok.
- Engine `+0.4`, consultant `-0.1` without `contradiction` stance → `rejected_unjustified_sign_flip`.
- Engine `0.0` → never a flip (no sign to compare).

**Commit:** `feat(audit): rule 5 - sign-flip requires contradiction stance`

---

### Task C7: Rules 6, 7, 8, 9 (coverage, phantom citation, news date parse, stance-action consistency)

**Files:**
- Modify: `src/audit/rules.py`
- Create: `tests/audit/test_rule_coverage.py`
- Create: `tests/audit/test_rule_phantom_citation.py`
- Create: `tests/audit/test_rule_news_date.py`
- Create: `tests/audit/test_rule_stance_action.py`

One test file per rule. Each ~3-5 cases.

**Rule 6 (stance coverage):** `research_findings` must have exactly 4 entries (one per `s_t`, `h_t`, `rho_t`, `k_hat_t`). Missing signal → `rejected_incomplete_coverage`. Duplicate signal → also rejected.

**Rule 7 (phantom citation):** Every `briefing:<category>.<name>` evidence ref must resolve to an item that exists in `briefing.json`. Unresolved → `rejected_phantom_citation`.

**Rule 8 (news date parsing):** Every news citation has `date` parseable ISO and ≤ week_end. Unparseable → `rejected_pit_violation` (same code as Rule 2 for caller simplicity).

**Rule 9 (stance-action consistency):** Find each signal's stance and check `delta_weights_consultant[signal]` vs `delta_weights_engine[signal]`:
- `corroborated` stance → consultant must not move opposite to engine direction.
- `tension_softer` → consultant must move toward zero (smaller magnitude).
- `tension_stronger` → consultant must move away from zero (larger magnitude) OR flip with `contradiction`.

**Commit each rule separately:**
- `feat(audit): rule 6 - stance coverage exactly one per engine signal`
- `feat(audit): rule 7 - phantom citation resolution`
- `feat(audit): rule 8 - news citation date parseability`
- `feat(audit): rule 9 - stance-to-action consistency`

---

### Task C8: Audit orchestrator + journal writer

**Files:**
- Create: `src/audit/orchestrator.py`
- Create: `scripts/audit_override.py`
- Create: `tests/audit/test_orchestrator.py`
- Create: `tests/audit/test_journal.py`
- Create: `src/audit/journal.py`

**`run_audit()` function:**
- Run all 9 checks in order.
- Short-circuit on first failure? **No** — run all 9 and report all failures, so operator sees the full picture.
- Returns `AuditResult(ok: bool, failed_rules: list[str], details: dict)`.

**Journal writer:**
- Append-only `outputs/weekly/<week>/override_journal.jsonl`.
- One line per audit run; never modifies existing lines.
- Includes audit_check_results dict (which rule passed/failed).

**Test journal append-only:** write two runs, assert file has exactly 2 lines and second append did not modify first line.

**`scripts/audit_override.py`** — thin CLI wrapper: `--override PATH --sanitized PATH --briefing PATH --week-end DATE --journal-out PATH`. Exit 0 if accepted, exit 1 if rejected (caller decides fallback). Always writes journal regardless of outcome.

**Commit:** `feat(audit): add orchestrator, CLI, and append-only journal writer`

---

## Phase D: Prompt v2

### Task D1: Author `conductor/weekly_deduction_v2.md`

**Files:**
- Create: `conductor/weekly_deduction_v2.md`
- (do not modify v1)

Content structure (Chinese, per §5.1 of design):
1. Role 角色 — 资深量化策略架构师 + 高级宏观研究员
2. Inputs 输入 — list of all three inputs (sanitized JSON, briefing JSON, web search guidance)
3. PIT 规则 — strict, with reject-on-future-date rule for web searches
4. Signal Map 信号映射 — table of engine signal → which briefing items map to it
5. Synthesis 综合分析 — for each engine signal, emit a `research_findings` entry with stance enum
6. Override Rules 顾问调整规则 — soft cap, structured justification when exceeded
7. Guardrails 护栏 — read-only, no fabrication, citation required
8. Output 输出 — markdown to stdout + sidecar JSON to `<run_dir>/consultant_override.json`

Include the example output structure verbatim from §5.3 of design (Discord layout with override block and validation table).

**Commit:** `feat(conductor): add weekly_deduction_v2 prompt with research synthesis`

---

### Task D2: Side-by-side comparison harness

**Files:**
- Create: `scripts/compare_prompts_offline.py`

A read-only script that:
- Takes a list of historical `week_end` dates from `outputs/weekly/`.
- For each: builds briefing fresh (using current adapters), runs `agy` against v1 prompt and v2 prompt, captures both outputs.
- Writes a side-by-side diff to `scratch/prompt_comparison_<timestamp>.md`.
- Never sends to Discord; never modifies engine artifacts.

**Domain input request:** Pick 3 historical weeks to use for this comparison — these become the fixture weeks for Phase G (overheating, correction, fragile-trending regimes). Look at `outputs/weekly/*/run_status.json` to identify suitable candidates.

No tests for this script — it's a developer aid. Document its usage in the docstring.

**Commit:** `feat(scripts): add offline v1/v2 prompt comparison harness`

---

## Phase E: Orchestration Integration

### Task E1: Add `WEEKLY_RESEARCH_MODE` env var gate

**Files:**
- Modify: `scripts/run_weekly_orchestration.sh`
- Modify: `tests/test_orchestration_dry_run.py` (if exists; else create)

Add early in script:

```bash
WEEKLY_RESEARCH_MODE="${WEEKLY_RESEARCH_MODE:-v1}"   # v1 = current behavior; v2 = research-augmented
```

All new stages gated behind `if [[ "$WEEKLY_RESEARCH_MODE" == "v2" ]]; then ... fi`.

**Test:** dry-run the shell script with `WEEKLY_RESEARCH_MODE=v1` → no briefing fetch, no audit; matches current behavior byte-for-byte. With `v2` → expect new stages logged.

**Commit:** `feat(orchestration): add WEEKLY_RESEARCH_MODE env gate (default v1)`

---

### Task E2: Insert briefing fetch stage

**Files:**
- Modify: `scripts/run_weekly_orchestration.sh`

Between `sanitizer` stage and `trigger_build` stage, insert:

```bash
if [[ "$WEEKLY_RESEARCH_MODE" == "v2" ]]; then
  BRIEFING_JSON="$RUN_DIR/briefing.json"
  if ! "$PYTHON_BIN" "$SCRIPT_ROOT/scripts/fetch_weekly_briefing.py" \
        --week-end "$WEEK_END" --output "$BRIEFING_JSON" >>"$LOG" 2>&1; then
    log "stage=briefing status=failed_falling_back_to_v1"
    BRIEFING_JSON=""   # disables v2 downstream
  else
    log "stage=briefing path=$BRIEFING_JSON"
  fi
fi
```

Modify the trigger prompt builder (existing Python heredoc) to point at v2 prompt and include briefing path when v2 is active.

**Test:** with `WEEKLY_RESEARCH_MODE=v2 --dry-run`, assert `briefing.json` is created and logged.

**Commit:** `feat(orchestration): insert briefing fetch stage gated on v2 mode`

---

### Task E3: Insert audit + journal stage between agy and discord send

**Files:**
- Modify: `scripts/run_weekly_orchestration.sh`

After `agy_output` stage and before `discord` stage, insert audit invocation. If audit accepts → render Discord body with override block (Task F1). If audit rejects → fall back to v1-style engine-only body, send to error webhook.

```bash
if [[ "$WEEKLY_RESEARCH_MODE" == "v2" && -n "${BRIEFING_JSON:-}" ]]; then
  CONSULTANT_OVERRIDE="$RUN_DIR/consultant_override.json"
  JOURNAL_PATH="$WEEK_DIR/override_journal.jsonl"
  if "$PYTHON_BIN" "$SCRIPT_ROOT/scripts/audit_override.py" \
        --override "$CONSULTANT_OVERRIDE" --sanitized "$SANITIZED_JSON" \
        --briefing "$BRIEFING_JSON" --week-end "$WEEK_END" \
        --journal-out "$JOURNAL_PATH" >>"$LOG" 2>&1; then
    log "stage=audit status=accepted"
    RENDER_MODE="v2_with_override"
  else
    log "stage=audit status=rejected_falling_back"
    RENDER_MODE="v1_engine_only"
  fi
fi
```

**Commit:** `feat(orchestration): insert audit stage with engine-only fallback on reject`

---

### Task E4: Extend `run_status.json` with override_summary + briefing_health

**Files:**
- Modify: `scripts/run_weekly_orchestration.sh` (the `write_status` Python heredoc)

Add optional fields. Backward compatible — consumers reading `run_status.json` that don't know about these fields will simply ignore them.

**Test:** with v2 mode + accepted audit, assert `run_status.json` contains `override_summary.audit_result == "accepted"`.

**Commit:** `feat(orchestration): extend run_status.json with override_summary and briefing_health`

---

## Phase F: Discord Renderer

### Task F1: Override block + cross-validation table renderer

**Files:**
- Create: `src/output/render_consultant.py`
- Create: `tests/output/test_render_consultant.py`

**Function:** `render_consultant_note(consultant_md: str, override: ConsultantOverride, audit: AuditResult) -> str`.

If `audit.ok and override.override_applied`: inject the `> ⚠️ **顾问调整**` blockquote above the `### 外部研究交叉验证` table (the AI's markdown already contains the validation table; we just splice in the override block above it).

If `audit.ok and not override.override_applied`: pass through AI markdown unchanged.

If `not audit.ok`: return the v1-style engine-only body (use existing v1 path).

**Test cases:**
- Override applied → output contains both `引擎建议` and `顾问建议` lines.
- No override → output matches AI markdown verbatim.
- Audit rejected → output matches v1 engine-only template.

**Commit:** `feat(output): add consultant note renderer with override block injection`

---

### Task F2: Wire renderer into `send_insight.py`

**Files:**
- Modify: `src/output/send_insight.py`

Add new mode `--mode insight_v2 --override PATH --audit-result PATH`. v2 mode reads override + audit, calls `render_consultant_note`, sends to Discord. Existing `--mode insight` (v1) unchanged.

**Test:** dry-run mock of Discord client; assert correct mode dispatches correct renderer.

**Commit:** `feat(output): wire consultant renderer into send_insight v2 mode`

---

## Phase G: Golden Integration Tests

### Task G1: Capture three fixture weeks

**Files:**
- Create: `tests/fixtures/weeks/<DATE_A>/sanitized_report.json`
- Create: `tests/fixtures/weeks/<DATE_A>/briefing.json`
- Repeat for `<DATE_B>` (correction regime) and `<DATE_C>` (fragile-trending regime)

**Procedure:** for each chosen week, run the engine + briefing fetcher offline, capture both JSONs. Document the regime each represents in `tests/fixtures/weeks/README.md`.

**Domain input:** The three week dates come from the Task D2 comparison run. Confirm which weeks before capturing.

**Commit:** `test(fixtures): add three regime fixture weeks for integration tests`

---

### Task G2: Author 9 mocked `agy` response variants (3 weeks × 3 scenarios)

**Files:**
- Create: `tests/fixtures/weeks/<DATE>/agy_response_agrees.md`
- Create: `tests/fixtures/weeks/<DATE>/agy_response_agrees_override.json`
- Create: `tests/fixtures/weeks/<DATE>/agy_response_small_override.md`
- Create: `tests/fixtures/weeks/<DATE>/agy_response_small_override.json`
- Create: `tests/fixtures/weeks/<DATE>/agy_response_large_contradiction.md`
- Create: `tests/fixtures/weeks/<DATE>/agy_response_large_contradiction.json`
- (× 3 weeks = 18 files)

Each `.md` is the AI's markdown body; each `.json` is the corresponding `consultant_override.json`.

**Commit:** `test(fixtures): add 9 mocked agy response variants across regimes`

---

### Task G3: Golden integration test runner

**Files:**
- Create: `tests/integration/__init__.py`
- Create: `tests/integration/test_weekly_orchestration_e2e.py`

For each (week, scenario) pair, run the audit + renderer pipeline against the frozen fixtures and assert the rendered output matches a golden `expected_insight_<scenario>.md` file (also committed under fixtures). Use `pytest.parametrize` to enumerate the 9 cases.

Add 4 rejection-path tests (uncited claim, PIT violation, schema violation, phantom citation) — each uses a hand-crafted bad override JSON.

**Commit:** `test(integration): add e2e golden file tests across 3 weeks × 3 scenarios + 4 rejections`

---

## Phase H: Canary + Cutover

### Task H1: `scripts/smoke_briefing.py` — live data smoke test

**Files:**
- Create: `scripts/smoke_briefing.py`

Hits real network: yfinance, FRED, Atlanta Fed. Writes briefing to `.temp/smoke/briefing_<timestamp>.json`. Exit non-zero if any source is `unavailable` (for canary alerting), exit 0 with warning if any source `degraded`.

**Commit:** `feat(scripts): add live-network briefing smoke test`

---

### Task H2: Weekly canary launchd plist

**Files:**
- Create: `launchd/com.qqq.canary.weekly.plist`
- Modify: `docs/canary_setup.md` (or create)

Schedule: Saturday 09:00 ET (after Friday close + briefing fetch window). Runs:
1. `scripts/smoke_briefing.py`
2. Real `agy` invocation with v2 prompt against the *previous* week's frozen fixtures (dry-run; output discarded).
3. Audit the dry-run output.
4. Alert if audit rejects three weeks running OR any briefing source `unavailable` two weeks running.

This is independent of the production orchestration plist.

**Commit:** `feat(launchd): add weekly canary plist independent of prod orchestration`

---

### Task H3: Shadow run for two weeks before cutover

**No code change — operational task.**

1. Set `WEEKLY_RESEARCH_MODE=v2` in `.env` (or env override) for the shadow process only.
2. Modify the prod orchestration plist to run v2 with `--dry-run` (no Discord post for v2 outputs).
3. Compare v1 (prod-sent) vs v2 (shadow) Discord bodies offline for two weeks.
4. Human-review v2 output for hallucinations, prompt violations, override correctness.
5. After two clean weeks: flip prod plist to `WEEKLY_RESEARCH_MODE=v2` (no longer dry-run).

Document the comparison procedure in `docs/canary_setup.md`.

**Commit (at cutover):** `chore(orchestration): cutover to WEEKLY_RESEARCH_MODE=v2 in production`

---

## Domain-Input Checklist (consolidated)

These items require your domain knowledge before merge to main. Each is small (5-15 lines).

1. **`configs/macro_calendar.yaml`** (Task B5): refine top-10 ticker list against current Invesco holdings; add 12 months of FOMC/CPI/NFP dates.
2. **`configs/audit_alerts.yaml`** (referenced in design §6.6): pick channel + severity for `unbounded_override` and `unjustified_sign_flip`.
3. **Soft-cap parametrize matrix** (Task C5): add 3-5 boundary rows that reflect your engine's actual `delta_weights` distribution.
4. **Three fixture weeks** (Task D2 + G1): pick the three week dates representing overheating / correction / fragile-trending regimes.

---

## Verification Before Each Phase Completion

Per the verification-before-completion skill:

- After each task: run the test (`pytest tests/...`), confirm PASS, then commit.
- After each phase: run the full `pytest` suite, confirm no regressions in pre-existing tests.
- Before Phase H cutover: full e2e dry-run with mocked agy, then full canary run with real agy against last week's fixture; both must pass.

Evidence required for "complete" claim: passing test output, not "looks right."

---

## Rollback

- **Per-task:** `git revert <commit>`. Each task is independently revertable.
- **Phase E (orchestration) revert:** set `WEEKLY_RESEARCH_MODE=v1` in env. Zero code change required. All v2 code remains on disk but dormant.
- **Full rollback:** revert all phases through `git revert`; v1 prompt and v1 send_insight unchanged throughout the entire plan.

---

## Estimated Effort

| Phase | Tasks | Approx engineering hours |
|---|---|---|
| A — foundation | 4 | 4-6 |
| B — adapters | 6 | 8-12 |
| C — audit (9 rules) | 8 | 10-14 |
| D — prompt v2 | 2 | 4-6 (lots of prompt iteration) |
| E — orchestration | 4 | 4-6 |
| F — renderer | 2 | 3-4 |
| G — golden tests | 3 | 6-8 |
| H — canary + cutover | 3 | 4-6 + 2 weeks operational shadow |
| **Total** | **32** | **~45-60 hours, plus 2 weeks of shadow** |
