"""Atlanta Fed GDPNow adapter.

Fetches the forecast-evolution data and returns the most recent GDP nowcast
dated at or before week_end.  PIT-safe by construction — rows with
Date > week_end are clipped before selecting the last entry.

The Atlanta Fed switched from a CSV to an XLSX workbook in 2025.  This adapter
reads the 'CurrentQtrEvolution' sheet (columns: Date, GDP*).  The legacy CSV
URL env var (GDPNOW_CSV_URL) is still honoured for backward compatibility, but
the default now points to the XLSX.

Override env vars:
  GDPNOW_URL      — override the XLSX URL (preferred)
  GDPNOW_CSV_URL  — legacy fallback (still checked if GDPNOW_URL not set)
"""
from __future__ import annotations

import io
import os
import sys
from datetime import date

import pandas as pd
import requests

from src.briefing.schema import BriefingItem, BriefingSource

_DEFAULT_XLSX_URL = (
    "https://www.atlantafed.org/-/media/Project/Atlanta/FRBA/Documents/"
    "cqer/researchcq/gdpnow/GDPTrackingModelDataAndForecasts.xlsx"
)
_SHEET = "CurrentQtrEvolution"
_DATE_COL = "Date"
_VALUE_COL = "GDP*"


def fetch_gdpnow(*, week_end: date) -> BriefingSource:
    """Return a single BriefingItem for the most recent GDPNow forecast <= week_end."""
    url = (
        os.environ.get("GDPNOW_URL")
        or os.environ.get("GDPNOW_CSV_URL")
        or _DEFAULT_XLSX_URL
    )
    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        df = pd.read_excel(io.BytesIO(resp.content), sheet_name=_SHEET,
                           usecols=[_DATE_COL, _VALUE_COL])
    except Exception as exc:
        print(f"[gdpnow] fetch failed: {exc}", file=sys.stderr)
        return BriefingSource(status="unavailable", items=[])

    if df.empty or _DATE_COL not in df.columns or _VALUE_COL not in df.columns:
        print("[gdpnow] unexpected sheet structure — missing Date or GDP* column",
              file=sys.stderr)
        return BriefingSource(status="unavailable", items=[])

    # PIT clip: keep only rows with Date <= week_end
    df["_date"] = pd.to_datetime(df[_DATE_COL]).dt.date
    clipped = df[df["_date"] <= week_end].dropna(subset=[_VALUE_COL])

    if clipped.empty:
        return BriefingSource(status="unavailable", items=[])

    last = clipped.iloc[-1]
    item = BriefingItem(
        name="gdpnow_forecast_pct",
        value=float(last[_VALUE_COL]),
        as_of=last["_date"],
        source_url=url,
        confidence="medium",
        engine_corresponds_to="s_t",
    )
    return BriefingSource(status="ok", items=[item])
