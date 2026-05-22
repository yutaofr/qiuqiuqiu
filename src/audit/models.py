"""Dataclasses for the consultant_override.json produced by the v2 agy prompt.

These mirror the JSON schema the LLM is instructed to emit. Parsing here is
the first line of defence: if from_dict() succeeds, all field types and enum
values are guaranteed valid before any business-logic audit rule runs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

# ── Enum literals ─────────────────────────────────────────────────────────────

Stance = Literal[
    "corroborated",
    "tension_softer",
    "tension_stronger",
    "contradiction",
    "insufficient_evidence",
]
VALID_STANCES: frozenset[str] = frozenset(
    ["corroborated", "tension_softer", "tension_stronger",
     "contradiction", "insufficient_evidence"]
)

EngineSignal = Literal["s_t", "h_t", "rho_t", "k_hat_t"]
VALID_SIGNALS: frozenset[str] = frozenset(["s_t", "h_t", "rho_t", "k_hat_t"])


# ── Sub-structures ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ResearchFinding:
    signal: EngineSignal
    stance: Stance
    summary: str
    evidence_refs: tuple[str, ...]

    @classmethod
    def from_dict(cls, d: dict) -> "ResearchFinding":
        stance = d.get("stance", "")
        if stance not in VALID_STANCES:
            raise ValueError(f"Invalid stance {stance!r}. Must be one of {sorted(VALID_STANCES)}")
        signal = d.get("signal", "")
        if signal not in VALID_SIGNALS:
            raise ValueError(f"Invalid signal {signal!r}. Must be one of {sorted(VALID_SIGNALS)}")
        return cls(
            signal=signal,
            stance=stance,
            summary=str(d.get("summary", "")),
            evidence_refs=tuple(d.get("evidence_refs", [])),
        )

    def to_dict(self) -> dict:
        return {
            "signal": self.signal,
            "stance": self.stance,
            "summary": self.summary,
            "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True)
class NewsCitation:
    title: str
    url: str
    date: date

    @classmethod
    def from_dict(cls, d: dict) -> "NewsCitation":
        return cls(
            title=str(d.get("title", "")),
            url=str(d.get("url", "")),
            date=date.fromisoformat(str(d["date"])),
        )

    def to_dict(self) -> dict:
        return {"title": self.title, "url": self.url, "date": self.date.isoformat()}


@dataclass(frozen=True)
class OverrideJustification:
    """Structured justification required when soft-cap is exceeded."""
    reason: str
    supporting_refs: tuple[str, ...]

    @classmethod
    def from_dict(cls, d: dict) -> "OverrideJustification":
        return cls(
            reason=str(d.get("reason", "")),
            supporting_refs=tuple(d.get("supporting_refs", [])),
        )

    def to_dict(self) -> dict:
        return {"reason": self.reason, "supporting_refs": list(self.supporting_refs)}


# ── Top-level override envelope ────────────────────────────────────────────────

@dataclass(frozen=True)
class ConsultantOverride:
    week_end: date
    override_applied: bool
    delta_weights_engine: dict[str, float]
    delta_weights_consultant: dict[str, float]
    research_findings: tuple[ResearchFinding, ...]
    news_citations: tuple[NewsCitation, ...]
    override_justification: OverrideJustification | None

    @classmethod
    def from_dict(cls, d: dict) -> "ConsultantOverride":
        if "week_end" not in d:
            raise ValueError("Missing required field: week_end")
        just_raw = d.get("override_justification")
        justification = (
            OverrideJustification.from_dict(just_raw)
            if isinstance(just_raw, dict) else None
        )
        return cls(
            week_end=date.fromisoformat(str(d["week_end"])),
            override_applied=bool(d.get("override_applied", False)),
            delta_weights_engine=dict(d.get("delta_weights_engine", {})),
            delta_weights_consultant=dict(d.get("delta_weights_consultant", {})),
            research_findings=tuple(
                ResearchFinding.from_dict(f) for f in d.get("research_findings", [])
            ),
            news_citations=tuple(
                NewsCitation.from_dict(c) for c in d.get("news_citations", [])
            ),
            override_justification=justification,
        )

    def to_dict(self) -> dict:
        return {
            "week_end": self.week_end.isoformat(),
            "override_applied": self.override_applied,
            "delta_weights_engine": self.delta_weights_engine,
            "delta_weights_consultant": self.delta_weights_consultant,
            "research_findings": [f.to_dict() for f in self.research_findings],
            "news_citations": [c.to_dict() for c in self.news_citations],
            "override_justification": (
                self.override_justification.to_dict()
                if self.override_justification else None
            ),
        }
