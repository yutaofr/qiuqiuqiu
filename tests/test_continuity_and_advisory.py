"""Regression tests for micro-layer holiday/non-equity fixes, macro advisory, Ops SLA, and Phase 14 backfill."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from qqq_cycle.config import load_config
from qqq_cycle.core.calendar import (
    is_us_equity_market_holiday,
    us_equity_market_holidays,
    us_equity_trading_days,
)
from qqq_cycle.data_contracts.constituents import CsvConstituentStore, PITConstituentSnapshot
from qqq_cycle.data_contracts.pit_adjustment import PITAdjustmentEngine
from qqq_cycle.ops.alerts import build_alert_log
from qqq_cycle.ops.publishing import publish_from_live_summary_path
from qqq_cycle.ops.regime_monitor import load_latest_snapshot_per_week
from qqq_cycle.ops.revision_audit import build_revision_detail, load_snapshot_history
from qqq_cycle.ops.status import build_ops_status_summary
from qqq_cycle.pipeline import PipelineContracts, _compute_weekly_h_t_from_stores
from qqq_cycle.portfolio.delta import build_portfolio_delta
from qqq_cycle.portfolio.order_simulator import simulate_hypothetical_orders
from qqq_cycle.portfolio.policy import load_portfolio_policy
from qqq_cycle.portfolio.portfolio_snapshot import PaperPortfolioSnapshot
from qqq_cycle.portfolio.reporting import build_execution_summary, render_execution_sandbox_report
from qqq_cycle.portfolio.signal_gate import evaluate_signal_eligibility
from qqq_cycle.portfolio.target_weights import compute_macro_degraded_advisory, generate_target_weights
from scripts.sanitize_weekly_report import sanitize_report

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "configs" / "portfolio_policy_v1.yaml"


# ---------------------------------------------------------------------------
# 1. US equity holiday calendar & micro continuity across holidays
# ---------------------------------------------------------------------------


def test_us_equity_holidays_2026() -> None:
    holidays = us_equity_market_holidays(2026)
    # 2026-01-01 (Thu), 2026-04-03 (Good Friday), 2026-06-19 (Juneteenth),
    # 2026-07-03 (July 4 observed Fri), 2026-11-26 (Thanksgiving), 2026-12-25 (Christmas)
    for expected in (
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    ):
        assert expected in holidays
        assert is_us_equity_market_holiday(expected)

    assert not is_us_equity_market_holiday(date(2026, 11, 27))
    days = us_equity_trading_days("2026-11-23", "2026-11-27")
    assert [d.strftime("%Y-%m-%d") for d in days] == [
        "2026-11-23",
        "2026-11-24",
        "2026-11-25",
        "2026-11-27",
    ]


def test_us_equity_holidays_new_years_day_saturday_not_observed_on_dec31() -> None:
    """NYSE Rule 7.2: Saturday Jan 1 is NOT observed on Friday Dec 31; Sunday Jan 1 -> Mon Jan 2."""

    # 2022-01-01 and 2028-01-01 are Saturdays -> Dec 31 of 2021 and 2027 are open trading days.
    assert not is_us_equity_market_holiday(date(2021, 12, 31))
    assert not is_us_equity_market_holiday(date(2027, 12, 31))
    # 2023-01-01 is Sunday -> observed Monday 2023-01-02.
    assert is_us_equity_market_holiday(date(2023, 1, 2))


class _HolidayAwareConstituentStore:
    """Only serves snapshots on real US equity trading days (raises on holidays)."""

    def __init__(self, members: frozenset[str]) -> None:
        self.members = members

    def get_snapshot(self, trade_date: pd.Timestamp, asof: pd.Timestamp) -> PITConstituentSnapshot:
        ts = pd.Timestamp(trade_date).normalize()
        if is_us_equity_market_holiday(ts):
            from qqq_cycle.data_contracts.pit_adjustment import DataNotAvailableError

            raise DataNotAvailableError(f"market closed on holiday {ts.date()}")
        return PITConstituentSnapshot(ts, self.members, pd.Timestamp(asof))


class _HolidayAwareWeightStore:
    def __init__(self, weights: dict[str, float]) -> None:
        self.weights = weights

    def get_weights(self, trade_date: pd.Timestamp, asof: pd.Timestamp) -> dict[str, float]:
        del asof
        ts = pd.Timestamp(trade_date).normalize()
        if is_us_equity_market_holiday(ts):
            from qqq_cycle.data_contracts.pit_adjustment import DataNotAvailableError

            raise DataNotAvailableError(f"market closed on holiday {ts.date()}")
        return dict(self.weights)


class _DeterministicStrictPITEngine(PITAdjustmentEngine):
    asof_semantics = "strict_pit"

    def get_adjusted_window(
        self, ticker: str, end_date: pd.Timestamp, window: int, asof: pd.Timestamp
    ) -> pd.Series:
        del asof
        idx = pd.bdate_range(end=pd.Timestamp(end_date), periods=window)
        phase = 0.2 if ticker == "A" else 0.7 if ticker == "B" else 1.3
        day_num = pd.Timestamp(end_date).toordinal()
        t = np.arange(window, dtype=float)
        values = 100.0 + 5.0 * np.sin(0.15 * (t + day_num % 17) + phase) + 0.05 * t
        return pd.Series(values, index=idx, dtype=float)


def test_weekly_h_t_survives_thanksgiving_holiday_without_nan_reset() -> None:
    """Friday 2026-11-27 (day after Thanksgiving 2026-11-26) must still produce finite h_t."""

    weeks = pd.date_range(end="2026-11-27", periods=30, freq="W-FRI")
    contracts = PipelineContracts(
        pit_engine=_DeterministicStrictPITEngine(),
        constituent_store=_HolidayAwareConstituentStore(frozenset({"A", "B", "C"})),
        weight_store=_HolidayAwareWeightStore({"A": 0.4, "B": 0.35, "C": 0.25}),
    )

    h_t = _compute_weekly_h_t_from_stores(weeks, contracts, load_config())

    assert np.isfinite(h_t.loc[pd.Timestamp("2026-11-27")]), (
        "Thanksgiving holiday must not reset lagged weights on Friday 2026-11-27"
    )


# ---------------------------------------------------------------------------
# 2. Non-equity constituent filtering
# ---------------------------------------------------------------------------


def test_csv_constituent_store_excludes_non_equity_and_cash_placeholders(tmp_path: Path) -> None:
    path = tmp_path / "constituents.csv"
    pd.DataFrame(
        [
            {
                "trade_date": "2026-11-27",
                "ticker": "CUSIP:037833100",
                "asof_timestamp": "2026-11-27T16:00:00",
                "asset_class": "equity",
            },
            {
                "trade_date": "2026-11-27",
                "ticker": "CUSIP:NQZ6",
                "asof_timestamp": "2026-11-27T16:00:00",
                "asset_class": "index future",
            },
            {
                "trade_date": "2026-11-27",
                "ticker": "CUSIP:USDMTM",
                "asof_timestamp": "2026-11-27T16:00:00",
                "asset_class": "currency collateral",
            },
            {
                "trade_date": "2026-11-27",
                "ticker": "CUSIP:CASHUSD00",
                "asof_timestamp": "2026-11-27T16:00:00",
                "asset_class": "equity",
            },
            {
                "trade_date": "2026-11-27",
                "ticker": "CUSIP:722304102",
                "asof_timestamp": "2026-11-27T16:00:00",
                "asset_class": "American Depository Receipt - NY",
            },
            {
                "trade_date": "2026-11-27",
                "ticker": None,
                "asof_timestamp": "2026-11-27T16:00:00",
                "asset_class": "equity",
            },
        ]
    ).to_csv(path, index=False)

    store = CsvConstituentStore(path)
    snap = store.get_snapshot(
        pd.Timestamp("2026-11-27"), asof=pd.Timestamp("2026-11-27T23:59:59")
    )
    assert snap.members == frozenset({"CUSIP:037833100", "CUSIP:722304102"})
    assert "NAN" not in snap.members


def test_extend_canonical_master_maps_adr_to_equity_and_non_equity_join_flag() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "extend_canonical_master_test", ROOT / "scripts" / "extend_canonical_master.py"
    )
    assert spec is not None and spec.loader is not None
    ecm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ecm)

    master_cols = [
        "instrument_id", "canonical_symbol", "id_type", "primary_listing_exchange", "isin", "cusip",
        "sedol", "share_class", "asset_class", "active_from", "active_to", "source", "source_version",
    ]
    master = pd.DataFrame(columns=master_cols)
    normalized = pd.DataFrame(
        [
            {
                "raw_symbol": "PDD",
                "cusip": "722304102",
                "normalization_status": "unresolved",
                "asset_class": "American Depository Receipt - NY",
                "exchange": "NASDAQ",
                "isin": "",
                "sedol": "",
            },
            {
                "raw_symbol": "NQZ6",
                "cusip": "NQZ6",
                "normalization_status": "unresolved",
                "asset_class": "index future",
                "exchange": "CME",
                "isin": "",
                "sedol": "",
            },
        ]
    )
    adds = ecm.new_master_rows(
        normalized, master, week_end="2026-11-27", effective_date="2026-11-26"
    )
    assert dict(zip(adds["instrument_id"], adds["asset_class"])) == {
        "CUSIP:722304102": "equity",
        "CUSIP:NQZ6": "index future",
    }
    ns = pd.DataFrame(
        columns=[
            "instrument_id", "canonical_symbol", "price_symbol", "price_source",
            "available_from", "available_to", "asset_class", "price_join_required",
        ]
    )
    ns_adds = ecm.new_price_namespace_rows(adds, ns)
    assert dict(zip(ns_adds["instrument_id"], ns_adds["price_join_required"])) == {
        "CUSIP:722304102": "True",
        "CUSIP:NQZ6": "False",
    }


def test_write_backfill_stores_drops_unresolved_empty_instrument_ids(tmp_path: Path) -> None:
    from qqq_cycle.ops.backfill_ingest import BackfillDecision, write_backfill_stores

    frame = pd.DataFrame(
        [
            {
                "instrument_id": "CUSIP:037833100",
                "canonical_symbol": "AAPL",
                "asset_class": "equity",
                "normalization_status": "resolved_by_primary_id",
                "normalized_weight": 0.995,
            },
            {
                "instrument_id": "",
                "canonical_symbol": "",
                "asset_class": "common stock",
                "normalization_status": "unresolved",
                "normalized_weight": 0.005,
            },
        ]
    )
    decision = BackfillDecision(
        scheme="strict_recovery",
        reason="strict_recovery_verified_pit_availability",
        strict_eligible=True,
        strict_validation_ok=True,
        degraded_validation_ok=True,
    )
    out = write_backfill_stores(
        normalized_holdings=frame,
        decision=decision,
        week_end="2026-11-27",
        store_root=tmp_path,
    )
    assert out.strict_constituents_path is not None
    assert out.strict_weights_path is not None
    cons = pd.read_csv(out.strict_constituents_path)
    wts = pd.read_csv(out.strict_weights_path)
    assert list(cons["instrument_id"]) == ["CUSIP:037833100"]
    assert list(wts["instrument_id"]) == ["CUSIP:037833100"]


def test_refresh_micro_prices_non_destructive_merge_and_exact_trading_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.refresh_micro_prices as rmp

    existing = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-11-25", "2026-11-27", "2026-12-04"]),
            "raw_close": [100.0, 101.0, 105.0],
            "adj_close": [100.0, 101.0, 105.0],
            "asof_timestamp": [
                "2026-11-25T16:00:00",
                "2026-11-27T16:00:00",
                "2026-12-04T16:00:00",
            ],
        }
    )
    fetched = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-11-25", "2026-11-27"]),
            "raw_close": [100.0, 101.5],
            "adj_close": [100.0, 101.5],
            "asof_timestamp": ["2026-11-25T16:00:00", "2026-11-27T16:00:00"],
        }
    )
    merged = rmp.merge_price_history(existing, fetched)
    # 2026-12-04 preserved (not truncated); 2026-11-27 updated.
    assert [d.strftime("%Y-%m-%d") for d in merged["trade_date"]] == [
        "2026-11-25",
        "2026-11-27",
        "2026-12-04",
    ]
    assert float(merged.loc[merged["trade_date"] == pd.Timestamp("2026-11-27"), "raw_close"].iloc[0]) == 101.5

    # Exact trading day gate: 2026-11-27 is trading day; 2026-04-03 is Good Friday -> 2026-04-02.
    assert rmp.expected_last_trading_day("2026-11-27") == pd.Timestamp("2026-11-27")
    assert rmp.expected_last_trading_day("2026-04-03") == pd.Timestamp("2026-04-02")

    # End-to-end main(): new IPO with only 1 bar on 2026-11-27 succeeds; stale (2026-11-25) fails closed.
    prices_dir = tmp_path / "prices"
    strict_dir = tmp_path / "strict_prices"
    holdings_path = tmp_path / "holdings.csv"
    pd.DataFrame(
        [
            {
                "canonical_symbol": "NEWIPO",
                "instrument_id": "CUSIP:999999999",
                "normalized_weight": 0.005,
                "asset_class": "equity",
            }
        ]
    ).to_csv(holdings_path, index=False)

    monkeypatch.setattr(rmp, "PRICES_DIR", prices_dir)
    monkeypatch.setattr(rmp, "STRICT_PRICES_DIR", strict_dir)

    one_bar_fresh = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-11-27"]),
            "raw_close": [50.0],
            "adj_close": [50.0],
            "asof_timestamp": ["2026-11-27T16:00:00"],
        }
    )
    monkeypatch.setattr(rmp, "fetch_prices", lambda *a, **kw: one_bar_fresh)
    rc_ok = rmp.main(["--week-end", "2026-11-27", "--holdings", str(holdings_path), "--sync-strict-store"])
    assert rc_ok == 0
    assert (strict_dir / "CUSIP:999999999.csv").exists()

    # Stale bar (2026-11-25 when 2026-11-27 is a trading day) must fail closed.
    stale_bar = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-11-25"]),
            "raw_close": [49.0],
            "adj_close": [49.0],
            "asof_timestamp": ["2026-11-25T16:00:00"],
        }
    )
    (prices_dir / "CUSIP:999999999.csv").unlink()
    monkeypatch.setattr(rmp, "fetch_prices", lambda *a, **kw: stale_bar)
    rc_stale = rmp.main(["--week-end", "2026-11-27", "--holdings", str(holdings_path)])
    assert rc_stale == 1


# ---------------------------------------------------------------------------
# 3. Macro-degraded advisory weights in Phase 15 & digest sanitizer
# ---------------------------------------------------------------------------


def _degraded_macro_healthy_snapshot(*, s_t: float, p_t: list[float], k_hat_t: int = 0) -> dict:
    return {
        "week_end": "2026-11-27",
        "mode": "degraded",
        "backfill_mode": "strict_recovery",
        "strict_gate_passed": True,
        "execution_permitted": False,
        "h_t": None,
        "rho_t": None,
        "k_hat_t": k_hat_t,
        "p_t": p_t,
        "s_t": s_t,
        "source_hash": "hash1127",
        "interpretability": {"drift_probe_raw": -0.1204},
    }


def test_macro_degraded_advisory_low_and_high_stress_preserves_safety_gates() -> None:
    policy = load_portfolio_policy(POLICY_PATH)
    prior = {"QQQ": 0.6, "BIL": 0.4}

    # Low stress in S1 (like 2026-11-27): cautious midpoint caps at risk_mid (60/40)
    snap_calm = _degraded_macro_healthy_snapshot(
        s_t=6.18e-7, p_t=[0.9154, 0.0551, 0.0025, 0.0251, 0.0019]
    )
    gate_calm = evaluate_signal_eligibility(
        snap_calm, paper_only=True, broker_submission_allowed=False
    )
    assert gate_calm.signal_eligible is False
    assert gate_calm.execution_allowed is False
    target_calm = generate_target_weights(snap_calm, gate_calm, policy, prior_target_weights=prior)
    assert target_calm.target_weights == prior
    assert target_calm.advisory_mode == "macro_degraded_advisory"
    assert target_calm.advisory_rho_bucket == "risk_mid"
    assert target_calm.advisory_target_weights == {"QQQ": 0.6, "BIL": 0.4}
    assert target_calm.advisory_macro_risk_floor == pytest.approx(0.0, abs=1e-4)
    assert target_calm.advisory_macro_risk_cautious == pytest.approx(0.375, abs=1e-3)

    # High stress in S1 (like 2026-11-20): cautious score exceeds 0.65 -> risk_high (20/80)
    snap_stress = _degraded_macro_healthy_snapshot(
        s_t=0.9221, p_t=[0.9858, 0.0100, 0.0002, 0.0040, 0.0000]
    )
    gate_stress = evaluate_signal_eligibility(
        snap_stress, paper_only=True, broker_submission_allowed=False
    )
    target_stress = generate_target_weights(
        snap_stress, gate_stress, policy, prior_target_weights=prior
    )
    assert target_stress.target_weights == prior  # executable target stays locked
    assert target_stress.advisory_mode == "macro_degraded_advisory"
    assert target_stress.advisory_rho_bucket == "risk_high"
    assert target_stress.advisory_target_weights == {"QQQ": 0.2, "BIL": 0.8}
    assert target_stress.advisory_delta_weights == pytest.approx({"QQQ": -0.4, "BIL": 0.4})

    # Reporting + sanitizer surface advisory fields while keeping execution_allowed=False
    portfolio_snap = PaperPortfolioSnapshot(
        account_id="acct",
        week_end="2026-11-27",
        positions=(),
        weights=prior,
        quantities={"QQQ": 1.0, "BIL": 4.0},
        prices={"QQQ": 600.0, "BIL": 100.0},
        market_values={"QQQ": 600.0, "BIL": 400.0},
        cash=0.0,
        nav=1000.0,
        source="test",
        paper_only=True,
        broker_submission_allowed=False,
    )
    delta = build_portfolio_delta(portfolio_snap, target_stress, gate_stress, policy)
    orders = simulate_hypothetical_orders(portfolio_snap, delta, gate_stress, policy)
    summary = build_execution_summary(
        week_end="2026-11-27",
        phase14_snapshot=snap_stress,
        signal_gate=gate_stress,
        target=target_stress,
        delta=delta,
        orders=orders,
    )
    report_md = render_execution_sandbox_report(summary, target_stress, delta, orders)
    assert summary["execution_allowed"] is False
    assert summary["orders_count"] == 0
    assert summary["advisory_mode"] == "macro_degraded_advisory"
    assert summary["advisory_target_weights"] == {"QQQ": 0.2, "BIL": 0.8}
    assert "## Macro Degraded Advisory (Non-Executable)" in report_md

    sanitized, _ = sanitize_report(
        {
            "week_end": "2026-11-27",
            "generated_at_utc": "2026-11-28T12:00:00Z",
            "system": "qiuqiuqiu",
            "phase14": {"mode": "degraded", "k_hat_t": 0, "s_t": 0.9221, "h_t": None, "rho_t": None},
            "phase15": summary,
        }
    )
    assert sanitized["phase15"]["advisory_mode"] == "macro_degraded_advisory"
    assert sanitized["phase15"]["advisory_target_weights"] == {"QQQ": 0.2, "BIL": 0.8}


def test_macro_degraded_advisory_absent_for_controlled_block_or_missing_macro() -> None:
    policy = load_portfolio_policy(POLICY_PATH)
    base = _degraded_macro_healthy_snapshot(s_t=0.5, p_t=[0.2, 0.2, 0.2, 0.2, 0.2])

    # Controlled block & degraded_backfill suppress advisory
    for bad_mode in ("block", "degraded_backfill"):
        snap = dict(base, backfill_mode=bad_mode)
        assert compute_macro_degraded_advisory(snap, policy) is None

    # NaN s_t or invalid p_t sum suppress advisory
    assert compute_macro_degraded_advisory(dict(base, s_t=float("nan")), policy) is None
    assert compute_macro_degraded_advisory(dict(base, p_t=[0.5, 0.5, 0.5, 0.0, 0.0]), policy) is None

    # Stale core macro freshness (qqq_prices or fred_macro) suppresses advisory
    for stale_source in ("qqq_prices", "fred_macro"):
        snap_stale = dict(
            base,
            freshness=[
                {"source_label": stale_source, "fresh_enough": False, "blocking_level": "block"}
            ],
        )
        assert compute_macro_degraded_advisory(snap_stale, policy) is None

    # High drift |drift_probe_raw| > theta_hi blends omega_t toward neutral=0.6 (§10.1)
    # With p_t=[1,0,0,0,0] (omega_state[0]=1.0) and s_t=0.8:
    #   low drift -> m_t = 1.0 * 0.8 = 0.80; high drift -> m_t = 0.6 * 0.8 = 0.48.
    snap_low_drift = _degraded_macro_healthy_snapshot(
        s_t=0.8, p_t=[1.0, 0.0, 0.0, 0.0, 0.0]
    )
    snap_low_drift["interpretability"] = {"drift_probe_raw": 0.0}
    snap_high_drift = dict(snap_low_drift, interpretability={"drift_probe_raw": 5.0})
    adv_low = compute_macro_degraded_advisory(snap_low_drift, policy)
    adv_high = compute_macro_degraded_advisory(snap_high_drift, policy)
    assert adv_low is not None and adv_high is not None
    assert adv_low["advisory_macro_risk_floor"] == pytest.approx(0.8)
    assert adv_high["advisory_macro_risk_floor"] == pytest.approx(0.48)


# ---------------------------------------------------------------------------
# 4. Ops early-publish handling (before SLA cutoff when newer week exists)
# ---------------------------------------------------------------------------


def _write_ops_summary(
    path: Path,
    *,
    week_end: str,
    mode: str = "degraded",
    execution_state: str = "degrade",
    fresh_enough: bool = True,
) -> None:
    payload = {
        "run_timestamp": "2026-11-28T11:00:00Z",
        "week_end": week_end,
        "mode": mode,
        "execution_state": execution_state,
        "execution_permitted": execution_state == "execute",
        "signal_valid_but_not_executable": False,
        "backfill_mode": "strict_recovery" if fresh_enough else None,
        "micro_state_frozen": False,
        "micro_envelope_internal_state": 0.5,
        "micro_breaker_internal_state": "inactive",
        "micro_rho_update_state": "decayed_missing_observation",
        "contract_source": "stores_strict" if fresh_enough else "none",
        "strict_gate_passed": fresh_enough,
        "degraded_reason": "h_t unavailable for this week: micro data window not satisfied",
        "execution_block_reason": None if fresh_enough else "constituent_store not provided",
        "strict_contracts_satisfied": False,
        "k_hat_t": 0,
        "p_t": [0.9, 0.05, 0.02, 0.02, 0.01],
        "s_t": 0.1,
        "h_t": None,
        "rho_t": None,
        "I_t": {"A_t": {}, "C_t": {}, "D_t": {}, "H_t": {"h_macro": 1}},
        "interpretability": {"H": -1.8, "I": -0.9, "drift_flag": 0},
        "omega_qqq_final": 0.6,
        "omega_shy_final": 0.4,
        "circuit_breaker_active": False,
        "rebalance_required": False,
        "reason": "rho_t_missing",
        "freshness": [
            {
                "source_label": "constituents",
                "last_observation_date": week_end if fresh_enough else "unknown",
                "fresh_enough": fresh_enough,
                "blocking_level": "block",
                "reason": None if fresh_enough else "constituent_store not provided",
            }
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def test_ops_early_published_newer_week_avoids_false_block_before_sla(tmp_path: Path) -> None:
    out_dir = tmp_path / "phase14"
    s_new = tmp_path / "live_1127.json"
    _write_ops_summary(s_new, week_end="2026-11-27", execution_state="degrade", fresh_enough=True)
    publish_from_live_summary_path(
        summary_path=s_new, output_dir=out_dir, published_at="2026-11-28T11:17:59Z"
    )

    # Case A: 2026-11-20 missing, 2026-11-27 published before Sat 12:00 ET SLA cutoff
    history_dir = out_dir / "history"
    latest = load_latest_snapshot_per_week(history_dir)
    rev = build_revision_detail(load_snapshot_history(history_dir))
    now_before_sla = pd.Timestamp("2026-11-28T09:00:00-05:00")
    alerts = build_alert_log(
        latest_view=latest, revision_detail=rev, now=now_before_sla, config=load_config()
    )
    summary = build_ops_status_summary(
        latest_view=latest,
        revision_detail=rev,
        alert_log=alerts,
        now=now_before_sla,
        config=load_config(),
    )
    assert "missing_required_snapshot" not in alerts["alert_code"].tolist()
    assert "historical_snapshot_gap" in alerts["alert_code"].tolist()
    assert summary["current_status"] == "DEGRADE"
    assert summary["freshness"]["published_by_sla"] is True

    # Case B: 2026-11-20 backfilled as macro-only (blocked), 2026-11-27 fresh degraded
    s_prev = tmp_path / "live_1120.json"
    _write_ops_summary(s_prev, week_end="2026-11-20", execution_state="block", fresh_enough=False)
    publish_from_live_summary_path(
        summary_path=s_prev, output_dir=out_dir, published_at="2026-11-28T14:00:00Z"
    )
    latest2 = load_latest_snapshot_per_week(history_dir)
    rev2 = build_revision_detail(load_snapshot_history(history_dir))
    alerts2 = build_alert_log(
        latest_view=latest2, revision_detail=rev2, now=now_before_sla, config=load_config()
    )
    summary2 = build_ops_status_summary(
        latest_view=latest2,
        revision_detail=rev2,
        alert_log=alerts2,
        now=now_before_sla,
        config=load_config(),
    )
    assert summary2["current_status"] == "DEGRADE"
    assert summary2["data_health"]["status"] == "ok"

    # Case C: future-dated snapshot > 7 days ahead must NOT mask missing required_week_end
    far_dir = tmp_path / "phase14_far_future"
    s_far = tmp_path / "live_1211.json"
    _write_ops_summary(s_far, week_end="2026-12-11", execution_state="degrade", fresh_enough=True)
    publish_from_live_summary_path(
        summary_path=s_far, output_dir=far_dir, published_at="2026-11-28T11:17:59Z"
    )
    latest_far = load_latest_snapshot_per_week(far_dir / "history")
    alerts_far = build_alert_log(
        latest_view=latest_far, now=now_before_sla, config=load_config()
    )
    assert "missing_required_snapshot" in alerts_far["alert_code"].tolist()
    summary_far = build_ops_status_summary(
        latest_view=latest_far, alert_log=alerts_far, now=now_before_sla, config=load_config()
    )
    assert summary_far["current_status"] == "BLOCK"


# ---------------------------------------------------------------------------
# 5. Daily micro script holiday/weekend skip + Phase 14 macro backfill script
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("trade_date", "expected_reason"),
    [
        ("2026-11-26", "market_closed_holiday"),
        ("2026-11-28", "market_closed_weekend"),
    ],
)
def test_daily_micro_script_skips_closed_market_days(
    trade_date: str, expected_reason: str
) -> None:
    proc = subprocess.run(
        ["bash", str(ROOT / "scripts" / "run_daily_micro_capture.sh"), "--trade-date", trade_date],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert expected_reason in proc.stdout


def test_backfill_phase14_macro_history_restores_latest_pointer(tmp_path: Path) -> None:
    seed_src = ROOT / "state" / "live_state_20260501"
    staging_csv = ROOT / "cache" / "real_replay" / "staging" / "weekly_inputs.csv"
    if not seed_src.exists() or not staging_csv.exists():
        pytest.skip("requires live_state_20260501 and staging CSV")

    phase14_dir = tmp_path / "phase14"
    # Pre-seed a newer 2026-05-22 snapshot to verify *_latest pointer stays on 2026-05-22.
    newest_summary = tmp_path / "live_0522.json"
    _write_ops_summary(newest_summary, week_end="2026-05-22", execution_state="degrade", fresh_enough=True)
    publish_from_live_summary_path(
        summary_path=newest_summary,
        output_dir=phase14_dir,
        published_at="2026-05-23T12:00:00Z",
    )

    from scripts.backfill_phase14_macro_history import backfill_phase14_macro_history

    published = backfill_phase14_macro_history(
        seed_state_dir=seed_src,
        staging_csv=staging_csv,
        phase14_dir=phase14_dir,
        start_after="2026-05-01",
        end_week="2026-05-15",
    )
    assert published == ["2026-05-08", "2026-05-15"]
    latest_payload = json.loads(
        (phase14_dir / "cycle_snapshot_latest.json").read_text(encoding="utf-8")
    )
    assert latest_payload["week_end"] == "2026-05-22"

    # Re-running is idempotent (publishes 0 new weeks)
    again = backfill_phase14_macro_history(
        seed_state_dir=seed_src,
        staging_csv=staging_csv,
        phase14_dir=phase14_dir,
        start_after="2026-05-01",
        end_week="2026-05-15",
    )
    assert again == []

    # Mismatched seed state manifest week_end vs start_after fails fast
    with pytest.raises(ValueError, match="does not match --start-after"):
        backfill_phase14_macro_history(
            seed_state_dir=seed_src,
            staging_csv=staging_csv,
            phase14_dir=phase14_dir,
            start_after="2026-04-24",
            end_week="2026-05-15",
        )
