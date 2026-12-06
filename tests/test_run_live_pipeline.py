"""Tests for the live pipeline script helpers."""

from __future__ import annotations

from scripts.run_live_pipeline import _print_result
from qqq_cycle.live.runtime import LiveRunResult


def test_print_result_handles_none_metrics(capsys) -> None:
    result = LiveRunResult(
        asof_week_end="2026-05-01",
        mode="degraded",
        execution_state="block",
        signal_bundle={
            "week_end": "2026-05-01",
            "mode": "degraded",
            "k_hat_t": None,
            "s_t": None,
            "h_t": None,
            "rho_t": None,
            "I_t": None,
        },
        portfolio_bundle={
            "omega_qqq_target": 0.5,
            "omega_shy_target": 0.5,
            "omega_qqq_final": 0.5,
            "omega_shy_final": 0.5,
            "rebalance_required": False,
            "circuit_breaker_active": False,
            "reason": "rho_t_missing",
        },
        interpretability_bundle={},
        state_path="state/live_state_latest",
        degraded_reason="h_t unavailable",
        execution_permitted=False,
        execution_block_reason="missing weights",
        signal_valid_but_not_executable=False,
        freshness_snapshot=[],
    )

    _print_result(result)
    output = capsys.readouterr().out
    assert "s_t=n/a" in output
    assert "h_t=n/a" in output
    assert "rho_t=n/a" in output


def test_load_macro_row_rejects_missing_or_nan_vixcls_by_default(tmp_path, monkeypatch) -> None:
    import numpy as np
    import pandas as pd
    import pytest
    import scripts.run_live_pipeline as live_script

    staging = tmp_path / "weekly_inputs.csv"
    df = pd.DataFrame(
        {
            "DFII10": [2.95],
            "DGS2": [4.86],
            "BAMLH0A0HYM2": [3.48],
            "NFCI": [-0.407],
            "VIXCLS": [np.nan],
            "USEPUINDXD": [162.43],
            "AI_GPR": [136.52],
            "QQQ": [654.41],
        },
        index=pd.DatetimeIndex(["2026-12-04"]),
    )
    df.to_csv(staging, index_label="week_end")
    monkeypatch.setattr(live_script, "REAL_STAGING_CSV", staging)

    with pytest.raises(ValueError, match="VIXCLS"):
        live_script._load_macro_row("2026-12-04")

    row = live_script._load_macro_row("2026-12-04", allow_incomplete=True)
    assert float(row["QQQ"]) == 654.41

    # Also test completely missing column
    df.drop(columns=["VIXCLS"]).to_csv(staging, index_label="week_end")
    with pytest.raises(ValueError, match=r"VIXCLS\(missing\)"):
        live_script._load_macro_row("2026-12-04")
