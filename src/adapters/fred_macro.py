"""FRED macro nowcast adapter — Initial Jobless Claims (ICSA) + Industrial Production.

Uses FRED realtime API with realtime_end=week_end to enforce point-in-time
vintage fetching. Without realtime_end, FRED returns revised values that
weren't available at week_end — a look-ahead violation.

Series fetched:
  ICSA   — Initial Jobless Claims (weekly, high-freq macro health proxy → h_t)
  INDPRO — Industrial Production: Total Index (monthly, manufacturing momentum → s_t)

Note: the ISM Manufacturing PMI is proprietary and not available on FRED.
INDPRO is the standard FRED proxy for manufacturing/industrial momentum.

Requires FRED_API_KEY environment variable (load from .env in production).
"""
from __future__ import annotations

import os
import sys
from datetime import date

import requests

from src.briefing.schema import BriefingItem, BriefingSource

_FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"

# Industrial Production Index — standard FRED proxy for manufacturing/macro momentum.
# ISM Manufacturing PMI is proprietary (not on FRED); INDPRO is the closest public
# equivalent with monthly frequency and realtime vintage support.
_INDPRO_SERIES = "INDPRO"


def _fetch_series(series_id: str, week_end: date, api_key: str) -> list[dict]:
    """Fetch FRED series observations with realtime_end=week_end for PIT compliance."""
    url = (
        f"{_FRED_BASE}?series_id={series_id}"
        f"&realtime_start=2000-01-01"
        f"&realtime_end={week_end.isoformat()}"
        f"&sort_order=asc"
        f"&api_key={api_key}"
        f"&file_type=json"
    )
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    return resp.json().get("observations", [])


def _latest_valid_obs(obs: list[dict], week_end: date) -> dict | None:
    """Return the most recent observation with date <= week_end and a numeric value."""
    valid = [
        o for o in obs
        if o.get("value", ".") != "."
        and date.fromisoformat(o["date"]) <= week_end
    ]
    return valid[-1] if valid else None


def fetch_fred_macro(*, week_end: date) -> BriefingSource:
    """Return BriefingSource with ICSA and optionally PMI items."""
    api_key = os.environ.get("FRED_API_KEY", "")
    items: list[BriefingItem] = []
    icsa_ok = False

    # --- ICSA (Initial Jobless Claims) ---
    try:
        obs = _fetch_series("ICSA", week_end, api_key)
        last = _latest_valid_obs(obs, week_end)
        if last:
            items.append(BriefingItem(
                name="icsa_weekly_claims",
                value=float(last["value"]),
                as_of=date.fromisoformat(last["date"]),
                source_url=f"https://fred.stlouisfed.org/series/ICSA",
                confidence="high",
                engine_corresponds_to="s_t",
            ))
            icsa_ok = True
    except Exception as exc:
        print(f"[fred_macro] ICSA failed: {exc}", file=sys.stderr)
        return BriefingSource(status="unavailable", items=[])

    if not icsa_ok:
        return BriefingSource(status="unavailable", items=[])

    # --- INDPRO (Industrial Production Index — degraded-ok if absent) ---
    indpro_ok = False
    try:
        obs = _fetch_series(_INDPRO_SERIES, week_end, api_key)
        last = _latest_valid_obs(obs, week_end)
        if last:
            items.append(BriefingItem(
                name="indpro_index",
                value=float(last["value"]),
                as_of=date.fromisoformat(last["date"]),
                source_url=f"https://fred.stlouisfed.org/series/{_INDPRO_SERIES}",
                confidence="medium",
                engine_corresponds_to="s_t",
            ))
            indpro_ok = True
    except Exception as exc:
        print(f"[fred_macro] INDPRO failed: {exc}", file=sys.stderr)

    status = "ok" if indpro_ok else "degraded"
    return BriefingSource(status=status, items=items)
