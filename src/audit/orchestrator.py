"""Audit orchestrator — runs all 9 rules and collects results.

Design contract:
- run_audit() runs all 9 checks without short-circuiting on intermediate failures,
  so the operator sees the full picture in a single pass.
- Schema validity (Rule 1) is the sole legitimate early exit: if the raw dict
  cannot pass schema check, ConsultantOverride.from_dict() will also fail, making
  the remaining 8 rules meaningless.  In that case we return with only the schema
  failure and a 1-element all_results tuple.
- Returns AuditResult(ok, failed_rules, details, all_results) — frozen dataclass.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from src.audit.models import ConsultantOverride
from src.audit.rules import (
    AuditCheckResult,
    check_citation_completeness,
    check_coverage,
    check_news_date_parse,
    check_phantom_citation,
    check_pit_compliance,
    check_schema,
    check_sign_flip,
    check_soft_cap,
    check_stance_action_consistency,
)


# ── Result type ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AuditResult:
    ok: bool
    failed_rules: list[str]
    details: dict                        # rule_name → detail string (failures only)
    all_results: tuple[AuditCheckResult, ...]  # all rule outcomes in order


# ── Orchestrator ───────────────────────────────────────────────────────────────

def run_audit(data: dict, briefing: dict, week_end: date) -> AuditResult:
    """Run all 9 audit rules against *data* (raw override dict).

    Rules 2-9 require a parsed ConsultantOverride object.  If Rule 1 (schema)
    fails the override cannot be parsed, so we return early with only the schema
    failure.  Otherwise all 9 rules run, regardless of intermediate failures.

    Args:
        data:      Raw dict parsed from consultant_override.json.
        briefing:  Parsed briefing.json dict (used by Rules 2 and 7).
        week_end:  Authoritative PIT boundary (used by Rules 2 and 8).

    Returns:
        AuditResult with ok=True only when every rule passes.
    """
    # ── Rule 1: schema (operates on raw dict) ─────────────────────────────────
    schema_result = check_schema(data)
    if not schema_result.ok:
        return AuditResult(
            ok=False,
            failed_rules=[schema_result.rule],
            details={schema_result.rule: schema_result.detail},
            all_results=(schema_result,),
        )

    # ── Parse ConsultantOverride (schema passed, so this should not raise) ────
    try:
        override = ConsultantOverride.from_dict(data)
    except Exception as exc:  # pragma: no cover — schema rule should catch first
        fallback = AuditCheckResult(
            ok=False,
            rule="schema_validity",
            code="rejected_schema_violation",
            detail=f"from_dict() failed after schema passed: {exc}",
        )
        return AuditResult(
            ok=False,
            failed_rules=["schema_validity"],
            details={"schema_validity": fallback.detail},
            all_results=(fallback,),
        )

    # ── Rules 2-9: run all, collect results (no short-circuit) ────────────────
    remaining_results: list[AuditCheckResult] = [
        check_pit_compliance(override, briefing, week_end),       # Rule 2
        check_citation_completeness(override),                    # Rule 3
        check_soft_cap(override),                                 # Rule 4
        check_sign_flip(override),                                # Rule 5
        check_coverage(override),                                 # Rule 6
        check_phantom_citation(override, briefing),               # Rule 7
        check_news_date_parse(override, week_end),                # Rule 8
        check_stance_action_consistency(override),                # Rule 9
    ]

    all_results: tuple[AuditCheckResult, ...] = (schema_result, *remaining_results)

    failed_rules = [r.rule for r in all_results if not r.ok]
    details = {r.rule: r.detail for r in all_results if not r.ok}

    return AuditResult(
        ok=not failed_rules,
        failed_rules=failed_rules,
        details=details,
        all_results=all_results,
    )
