"""Briefing pack schema dataclasses.

Hash (manifest_sha256) covers data content only — not the fetch wall-clock
as_of_utc — so two runs fetching identical data always produce the same digest.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal


Confidence = Literal["high", "medium", "low"]
SourceStatus = Literal["ok", "degraded", "unavailable"]
EngineSignal = Literal["s_t", "h_t", "rho_t", "k_hat_t"]


@dataclass(frozen=True)
class BriefingItem:
    name: str
    value: float
    as_of: date
    source_url: str
    confidence: Confidence
    engine_corresponds_to: EngineSignal

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "as_of": self.as_of.isoformat(),
            "source_url": self.source_url,
            "confidence": self.confidence,
            "engine_corresponds_to": self.engine_corresponds_to,
        }


@dataclass(frozen=True)
class BriefingSource:
    status: SourceStatus
    items: tuple[BriefingItem, ...]

    def __init__(self, status: SourceStatus, items: list[BriefingItem] | tuple[BriefingItem, ...]):
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "items", tuple(items))

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True)
class Briefing:
    week_end: date
    as_of_utc: datetime
    fetcher_version: str
    sources: dict[str, BriefingSource]

    def manifest_sha256(self) -> str:
        """SHA-256 over data content only (no as_of_utc wall-clock)."""
        payload = {
            "week_end": self.week_end.isoformat(),
            "fetcher_version": self.fetcher_version,
            "sources": {k: v.to_dict() for k, v in self.sources.items()},
        }
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def to_dict(self) -> dict:
        degraded = [k for k, v in self.sources.items() if v.status != "ok"]
        return {
            "week_end": self.week_end.isoformat(),
            "as_of_utc": self.as_of_utc.isoformat(),
            "fetcher_version": self.fetcher_version,
            "sources": {k: v.to_dict() for k, v in self.sources.items()},
            "degraded_modules": degraded,
            "manifest_sha256": self.manifest_sha256(),
        }
