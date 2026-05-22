"""Audit rules for consultant_override.json validation.

Each rule is a pure function returning AuditCheckResult(ok, rule, code, detail).
Rules never raise; they return ok=False with a descriptive code/detail instead.
The orchestrator runs ALL rules and collects failures — no short-circuiting.

Rules implemented here:
  1. check_schema         — schema validity (required fields, enum values)
  2. check_pit_compliance — all citations dated ≤ week_end
  3. check_citation_completeness — non-insufficient_evidence findings need ≥1 ref
  4. check_soft_cap       — dual-bound |abs| ≤ 0.05 OR |rel| ≤ 20%
  5. check_sign_flip      — sign flip requires contradiction stance
  6. check_coverage       — exactly 4 findings, one per engine signal
  7. check_phantom_citation — briefing refs must resolve to real items
  8. check_news_date_parse  — news citation dates must be parseable ISO
  9. check_stance_action_consistency — stance must match direction of delta change
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from src.audit.models import (
    VALID_SIGNALS,
    VALID_STANCES,
    ConsultantOverride,
    ResearchFinding,
)


# ── Shared result type ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AuditCheckResult:
    ok: bool
    rule: str
    code: str = ""
    detail: str = ""


def _pass(rule: str) -> AuditCheckResult:
    return AuditCheckResult(ok=True, rule=rule)


def _fail(rule: str, code: str, detail: str) -> AuditCheckResult:
    return AuditCheckResult(ok=False, rule=rule, code=code, detail=detail)


# ── Rule 1: Schema validity ────────────────────────────────────────────────────

def _resolve_briefing_ref(ref: str, briefing: dict) -> dict | None:
    """Resolve a 'briefing:category.item_name' ref to its item dict, or None."""
    if not ref.startswith("briefing:"):
        return None
    rest = ref[len("briefing:"):]
    if "." not in rest:
        return None
    category, item_name = rest.split(".", 1)
    source = briefing.get("sources", {}).get(category, {})
    for item in source.get("items", []):
        if item.get("name") == item_name:
            return item
    return None


def check_schema(data: dict) -> AuditCheckResult:
    """Rule 1 — verify required fields exist and enums are valid.

    Works directly on the raw dict so it runs before from_dict() parsing,
    giving precise error messages about which field is wrong.
    """
    rule = "schema_validity"

    # Required top-level fields
    for field_name in ("week_end", "override_applied",
                       "delta_weights_engine", "delta_weights_consultant",
                       "research_findings"):
        if field_name not in data:
            return _fail(rule, "rejected_schema_violation",
                         f"Missing required field: {field_name!r}")

    # week_end must be a parseable ISO date
    try:
        date.fromisoformat(str(data["week_end"]))
    except (ValueError, TypeError):
        return _fail(rule, "rejected_schema_violation",
                     f"week_end {data['week_end']!r} is not a valid ISO date")

    # research_findings: validate each finding's enums
    findings = data.get("research_findings", [])
    if not isinstance(findings, list):
        return _fail(rule, "rejected_schema_violation",
                     "research_findings must be a list")

    for i, f in enumerate(findings):
        stance = f.get("stance", "")
        if stance not in VALID_STANCES:
            return _fail(rule, "rejected_schema_violation",
                         f"findings[{i}] has invalid stance {stance!r}")
        signal = f.get("signal", "")
        if signal not in VALID_SIGNALS:
            return _fail(rule, "rejected_schema_violation",
                         f"findings[{i}] has invalid signal {signal!r}")

    # news_citations: if present, each must have a date field
    for i, c in enumerate(data.get("news_citations", [])):
        if "date" not in c:
            return _fail(rule, "rejected_schema_violation",
                         f"news_citations[{i}] missing 'date' field")

    return _pass(rule)


# ── Rule 2: PIT compliance ─────────────────────────────────────────────────────

def check_pit_compliance(
    override: ConsultantOverride,
    briefing: dict,
    week_end: date,
) -> AuditCheckResult:
    """Rule 2 — all citations and briefing refs must be dated ≤ week_end."""
    rule = "pit_compliance"

    # Check news citations
    for citation in override.news_citations:
        if citation.date > week_end:
            return _fail(rule, "rejected_pit_violation",
                         f"News citation dated {citation.date.isoformat()} "
                         f"is after week_end {week_end.isoformat()}: {citation.url!r}")

    # Check briefing: refs on evidence_refs
    for finding in override.research_findings:
        for ref in finding.evidence_refs:
            item = _resolve_briefing_ref(ref, briefing)
            if item is None:
                continue  # unresolved refs handled by Rule 7
            try:
                as_of = date.fromisoformat(str(item["as_of"]))
            except (KeyError, ValueError):
                continue
            if as_of > week_end:
                return _fail(rule, "rejected_pit_violation",
                             f"Briefing ref {ref!r} has as_of={as_of.isoformat()} "
                             f"which is after week_end {week_end.isoformat()}")

    return _pass(rule)


# ── Rule 3: Citation completeness ─────────────────────────────────────────────

_EXEMPT_STANCES = frozenset(["insufficient_evidence"])


def check_citation_completeness(override: ConsultantOverride) -> AuditCheckResult:
    """Rule 3 — every non-insufficient_evidence finding must have ≥1 evidence_ref."""
    rule = "citation_completeness"
    for finding in override.research_findings:
        if finding.stance in _EXEMPT_STANCES:
            continue
        if not finding.evidence_refs:
            return _fail(rule, "rejected_uncited_claim",
                         f"Finding for signal {finding.signal!r} has stance "
                         f"{finding.stance!r} but no evidence_refs")
    return _pass(rule)


# ── Rule 4: Dual-bound soft-cap ────────────────────────────────────────────────

_ABS_CAP = 0.05   # 5 percentage points
_REL_CAP = 0.20   # 20% relative change
_EPS = 1e-9       # floating-point guard for exact-boundary cases


def _within_cap(engine_val: float, consultant_val: float) -> bool:
    """Return True if the override is within the dual-bound soft cap.

    Uses a small epsilon guard to handle IEEE 754 boundary cases such as
    0.40 - 0.32 = 0.08000000000000002 rather than exactly 0.08.
    """
    abs_diff = abs(consultant_val - engine_val)
    if abs_diff <= _ABS_CAP + _EPS:
        return True
    if engine_val == 0.0:
        # Relative cap undefined at zero; fall back to absolute only
        return False
    rel_diff = abs_diff / abs(engine_val)
    return rel_diff <= _REL_CAP + _EPS


def check_soft_cap(override: ConsultantOverride) -> AuditCheckResult:
    """Rule 4 — each signal's delta must satisfy abs≤5pp OR rel≤20%.

    If exceeded: requires ≥1 contradiction stance AND a structured
    override_justification object (not None/string).
    """
    rule = "soft_cap"
    violations: list[str] = []

    for signal in VALID_SIGNALS:
        engine_val = override.delta_weights_engine.get(signal, 0.0)
        consultant_val = override.delta_weights_consultant.get(signal, 0.0)
        if not _within_cap(engine_val, consultant_val):
            violations.append(signal)

    if not violations:
        return _pass(rule)

    # Cap exceeded — check escape hatch: contradiction stance + structured justification
    stances = {f.signal: f.stance for f in override.research_findings}
    has_contradiction = any(stances.get(sig) == "contradiction" for sig in violations)
    has_justification = isinstance(override.override_justification, object) and \
                        override.override_justification is not None and \
                        hasattr(override.override_justification, "reason")

    if has_contradiction and has_justification:
        return _pass(rule)

    return _fail(rule, "unbounded_override",
                 f"Signals {violations} exceed abs≤{_ABS_CAP} AND rel≤{_REL_CAP*100:.0f}% cap; "
                 f"requires contradiction stance + structured justification "
                 f"(has_contradiction={has_contradiction}, has_justification={has_justification})")


# ── Rule 5: Sign-flip ──────────────────────────────────────────────────────────

def _sign(x: float) -> int:
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


def check_sign_flip(override: ConsultantOverride) -> AuditCheckResult:
    """Rule 5 — a sign flip (engine +, consultant − or vice versa) requires
    a contradiction stance for that signal. Engine weight of zero has no sign
    and is never considered a flip.
    """
    rule = "sign_flip"
    stances = {f.signal: f.stance for f in override.research_findings}
    unjustified: list[str] = []

    for signal in VALID_SIGNALS:
        engine_val = override.delta_weights_engine.get(signal, 0.0)
        consultant_val = override.delta_weights_consultant.get(signal, 0.0)
        if engine_val == 0.0:
            continue  # no sign to flip
        if _sign(engine_val) != _sign(consultant_val):
            if stances.get(signal) != "contradiction":
                unjustified.append(signal)

    if unjustified:
        return _fail(rule, "rejected_unjustified_sign_flip",
                     f"Signals {unjustified} have a sign flip without contradiction stance")
    return _pass(rule)


# ── Rule 6: Stance coverage ────────────────────────────────────────────────────

def check_coverage(override: ConsultantOverride) -> AuditCheckResult:
    """Rule 6 — research_findings must have exactly one entry per engine signal."""
    rule = "stance_coverage"
    seen: dict[str, int] = {}
    for f in override.research_findings:
        seen[f.signal] = seen.get(f.signal, 0) + 1

    missing = [s for s in VALID_SIGNALS if seen.get(s, 0) == 0]
    duplicates = [s for s, n in seen.items() if n > 1]
    extra = [s for s in seen if s not in VALID_SIGNALS]

    problems = missing + duplicates + extra
    if problems:
        return _fail(rule, "rejected_incomplete_coverage",
                     f"Coverage problems — missing: {missing}, "
                     f"duplicates: {duplicates}, unknown: {extra}")
    return _pass(rule)


# ── Rule 7: Phantom citation ───────────────────────────────────────────────────

def check_phantom_citation(override: ConsultantOverride, briefing: dict) -> AuditCheckResult:
    """Rule 7 — every briefing: ref must resolve to an item in briefing.json."""
    rule = "phantom_citation"
    for finding in override.research_findings:
        for ref in finding.evidence_refs:
            if not ref.startswith("briefing:"):
                continue  # external URLs are not checked here
            item = _resolve_briefing_ref(ref, briefing)
            if item is None:
                return _fail(rule, "rejected_phantom_citation",
                             f"Evidence ref {ref!r} in signal {finding.signal!r} "
                             f"does not resolve to any item in the briefing")
    return _pass(rule)


# ── Rule 8: News citation date parse ──────────────────────────────────────────

def check_news_date_parse(override: ConsultantOverride, week_end: date) -> AuditCheckResult:
    """Rule 8 — every news citation date must be parseable ISO and ≤ week_end."""
    rule = "news_date_parse"
    for citation in override.news_citations:
        # date is already parsed by NewsCitation.from_dict; just re-check ≤ week_end
        if citation.date > week_end:
            return _fail(rule, "rejected_pit_violation",
                         f"News citation {citation.url!r} dated {citation.date.isoformat()} "
                         f"is after week_end {week_end.isoformat()}")
    return _pass(rule)


# ── Rule 9: Stance-action consistency ─────────────────────────────────────────

def check_stance_action_consistency(override: ConsultantOverride) -> AuditCheckResult:
    """Rule 9 — the direction/magnitude of the delta change must match the stated stance.

    corroborated    → consultant must not move opposite to engine (sign must match)
    tension_softer  → consultant must reduce magnitude (abs(consultant) < abs(engine))
    tension_stronger→ consultant must increase magnitude (abs(consultant) > abs(engine))
    contradiction   → no directional constraint (sign flip is already audited by Rule 5)
    insufficient_evidence → no constraint
    """
    rule = "stance_action_consistency"
    stances = {f.signal: f.stance for f in override.research_findings}

    for signal in VALID_SIGNALS:
        engine_val = override.delta_weights_engine.get(signal, 0.0)
        consultant_val = override.delta_weights_consultant.get(signal, 0.0)
        stance = stances.get(signal, "insufficient_evidence")

        if stance == "corroborated":
            # Must not move opposite: if engine non-zero, signs must agree
            if engine_val != 0.0 and _sign(engine_val) != _sign(consultant_val):
                return _fail(rule, "rejected_stance_action_mismatch",
                             f"Signal {signal!r}: stance=corroborated but consultant "
                             f"({consultant_val}) has opposite sign to engine ({engine_val})")

        elif stance == "tension_softer":
            if abs(consultant_val) > abs(engine_val) + _EPS:
                return _fail(rule, "rejected_stance_action_mismatch",
                             f"Signal {signal!r}: stance=tension_softer but consultant "
                             f"magnitude ({abs(consultant_val):.4f}) > engine ({abs(engine_val):.4f})")

        elif stance == "tension_stronger":
            if abs(consultant_val) < abs(engine_val) - _EPS:
                return _fail(rule, "rejected_stance_action_mismatch",
                             f"Signal {signal!r}: stance=tension_stronger but consultant "
                             f"magnitude ({abs(consultant_val):.4f}) < engine ({abs(engine_val):.4f})")

        # contradiction / insufficient_evidence → no directional constraint

    return _pass(rule)
