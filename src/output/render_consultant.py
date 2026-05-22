"""Consultant override block renderer for the v2 Discord message body.

Public API
----------
render_consultant_note(consultant_md, override, audit) -> str

Three dispatch cases:
  1. audit.ok and override.override_applied=True
       Strip any AI-generated override block; inject a canonical
       programmatic block above ### 外部研究交叉验证.
  2. audit.ok and override.override_applied=False
       Pass through AI markdown verbatim — no override to show.
  3. not audit.ok
       Strip any override block and return clean markdown.
       (Defensive: the shell script routes to the v1 path on audit
        rejection, so this branch is rarely reached in production.)
"""
from __future__ import annotations

import re

from src.audit.models import ConsultantOverride
from src.audit.orchestrator import AuditResult


# ── Constants ──────────────────────────────────────────────────────────────────

_STANCE_ICONS: dict[str, str] = {
    "corroborated":          "✅",
    "tension_softer":        "🟡↓",
    "tension_stronger":      "🟡↑",
    "contradiction":         "🔴",
    "insufficient_evidence": "⬜",
}

# Matches the full ⚠️ 顾问调整 blockquote: the opening line plus any
# continuation lines that start with "> " (greedy, stops at a blank line or
# a line that doesn't start with ">").
_OVERRIDE_BLOCK_RE = re.compile(
    r"> ⚠️ \*\*顾问调整\*\*(?:\n>.*)*\n?",
    re.MULTILINE,
)

_TABLE_HEADING = "### 外部研究交叉验证"


# ── Private helpers ────────────────────────────────────────────────────────────

def _fmt_weights(weights: dict[str, float]) -> str:
    """Format signal weights as a compact readable string, e.g. 's_t +0.40  h_t +0.20'."""
    parts: list[str] = []
    for sig in ("s_t", "h_t", "rho_t", "k_hat_t"):
        val = weights.get(sig)
        if val is not None:
            parts.append(f"{sig} {float(val):+.2f}")
    return "  ".join(parts) if parts else "—"


def _build_override_block(override: ConsultantOverride) -> str:
    """Build the canonical > ⚠️ **顾问调整** blockquote from structured data.

    Uses delta_weights_* for the engine/consultant summary lines and
    research_findings to identify which signals triggered the adjustment
    (i.e. those whose engine and consultant weights differ).
    """
    engine_str = _fmt_weights(override.delta_weights_engine)
    consultant_str = _fmt_weights(override.delta_weights_consultant)

    findings_by_signal = {f.signal: f for f in override.research_findings}
    trigger_parts: list[str] = []
    for sig in ("s_t", "h_t", "rho_t", "k_hat_t"):
        eng_val = override.delta_weights_engine.get(sig)
        con_val = override.delta_weights_consultant.get(sig)
        if eng_val != con_val:
            finding = findings_by_signal.get(sig)
            stance = finding.stance if finding else "—"
            icon = _STANCE_ICONS.get(stance, "")
            trigger_parts.append(f"{sig} {icon} ({stance})")

    trigger_str = "、".join(trigger_parts) if trigger_parts else "—"

    lines = [
        "> ⚠️ **顾问调整**",
        f"> 引擎建议：{engine_str}",
        f"> 顾问建议：{consultant_str}",
        f"> 触发信号：{trigger_str}",
    ]
    if override.override_justification:
        lines.append(f"> 调整依据：{override.override_justification.reason}")

    return "\n".join(lines)


def _strip_override_block(md: str) -> str:
    """Remove any ⚠️ **顾问调整** blockquote from *md*, then normalise whitespace."""
    cleaned = _OVERRIDE_BLOCK_RE.sub("", md)
    # Collapse runs of 3+ blank lines that the strip may leave behind
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _inject_before_table(md: str, block: str) -> str:
    """Insert *block* immediately before ### 外部研究交叉验证.

    If the heading is not found, the block is appended at the end.
    A blank line is ensured between the block and the heading.
    """
    idx = md.find(_TABLE_HEADING)
    if idx == -1:
        return md.rstrip() + "\n\n" + block + "\n"
    return md[:idx] + block + "\n\n" + md[idx:]


# ── Public API ────────────────────────────────────────────────────────────────

def render_consultant_note(
    consultant_md: str,
    override: ConsultantOverride,
    audit: AuditResult,
) -> str:
    """Return the final Discord markdown body for a v2 agy invocation.

    Args:
        consultant_md:  Raw markdown from the v2 agy stdout.
        override:       Parsed ConsultantOverride from consultant_override.json.
        audit:          AuditResult from run_audit().

    Returns:
        Markdown string ready for _build_insight_payload() in send_insight.py.
    """
    if not audit.ok:
        # Audit rejected: strip override block and return clean analysis body.
        return _strip_override_block(consultant_md)

    if not override.override_applied:
        # No adjustment — AI markdown is the complete, correct output.
        return consultant_md

    # Override applied and audit accepted:
    # 1. Remove any AI-generated override block (may be stale or malformatted).
    # 2. Inject the canonical programmatic block above the research table.
    clean = _strip_override_block(consultant_md)
    block = _build_override_block(override)
    return _inject_before_table(clean, block)
