"""Tests for src/output/render_consultant.py.

Covers the three dispatch cases of render_consultant_note():
  1. audit.ok + override_applied=True  → canonical override block injected
  2. audit.ok + override_applied=False → verbatim passthrough
  3. audit.ok=False                    → override block stripped
"""
from __future__ import annotations

from datetime import date

from src.audit.models import ConsultantOverride, ResearchFinding
from src.audit.orchestrator import AuditResult
from src.audit.rules import AuditCheckResult
from src.output.render_consultant import render_consultant_note


# ── Shared fixtures ────────────────────────────────────────────────────────────

_FINDINGS_AGREE = tuple(
    ResearchFinding(signal=s, stance="corroborated", summary="mock", evidence_refs=())
    for s in ("s_t", "h_t", "rho_t", "k_hat_t")
)
_FINDINGS_TENSION = tuple(
    ResearchFinding(
        signal=s,
        stance="tension_stronger" if s == "h_t" else "corroborated",
        summary="mock",
        evidence_refs=(),
    )
    for s in ("s_t", "h_t", "rho_t", "k_hat_t")
)

_ENGINE_WEIGHTS: dict[str, float] = {"s_t": 0.40, "h_t": 0.20, "rho_t": 0.25, "k_hat_t": 0.15}
_CONSULTANT_WEIGHTS: dict[str, float] = {"s_t": 0.40, "h_t": 0.30, "rho_t": 0.25, "k_hat_t": 0.10}


def _make_override(*, applied: bool) -> ConsultantOverride:
    return ConsultantOverride(
        week_end=date(2026, 5, 15),
        override_applied=applied,
        delta_weights_engine=_ENGINE_WEIGHTS,
        delta_weights_consultant=_CONSULTANT_WEIGHTS if applied else dict(_ENGINE_WEIGHTS),
        research_findings=_FINDINGS_TENSION if applied else _FINDINGS_AGREE,
        news_citations=(),
        override_justification=None,
    )


def _make_audit(*, ok: bool) -> AuditResult:
    if ok:
        return AuditResult(ok=True, failed_rules=[], details={}, all_results=())
    return AuditResult(
        ok=False,
        failed_rules=["soft_cap"],
        details={"soft_cap": "exceeds 5pp"},
        all_results=(
            AuditCheckResult(
                ok=False, rule="soft_cap",
                code="rejected_soft_cap", detail="exceeds 5pp",
            ),
        ),
    )


# Minimal v2 markdown without an existing override block
_V2_MD_PLAIN = """\
### 周期状态观察

观察一：宏观动能处于扩张区间 [briefing:gdpnow]。

### 外部研究交叉验证

| 引擎信号 | 引擎值 | 研究证据摘要 | 立场 |
|---|---|---|---|
| `s_t` 宏观动能 | 0.87 | Mock summary | ✅ corroborated |

**系统结论**：Mock conclusion."""

# v2 markdown that already contains an AI-generated override block
_V2_MD_WITH_AI_BLOCK = """\
### 周期状态观察

观察一：宏观动能处于扩张区间。

> ⚠️ **顾问调整**
> 引擎建议：旧格式占位
> 顾问建议：旧格式占位

### 外部研究交叉验证

| 引擎信号 | 引擎值 | 研究证据摘要 | 立场 |
|---|---|---|---|
| `h_t` 微观脆弱 | 0.42 | Tension higher | 🟡↑ tension_stronger |

**系统结论**：Mock override conclusion.
"""


# ── Case 2: no override → verbatim passthrough ────────────────────────────────

def test_no_override_passthrough():
    """When override_applied=False and audit passes, markdown is returned verbatim."""
    override = _make_override(applied=False)
    audit = _make_audit(ok=True)
    result = render_consultant_note(_V2_MD_PLAIN, override, audit)
    assert result == _V2_MD_PLAIN


# ── Case 1: override applied + audit ok → inject canonical block ──────────────

def test_override_applied_contains_engine_and_consultant_labels():
    """Output must contain both 引擎建议 and 顾问建议 lines when override is applied."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=True)
    result = render_consultant_note(_V2_MD_PLAIN, override, audit)
    assert "引擎建议" in result
    assert "顾问建议" in result


def test_override_applied_block_precedes_research_table():
    """Injected override block must appear before ### 外部研究交叉验证."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=True)
    result = render_consultant_note(_V2_MD_PLAIN, override, audit)
    idx_engine = result.find("引擎建议")
    idx_table = result.find("### 外部研究交叉验证")
    assert 0 <= idx_engine < idx_table, (
        "引擎建议 should precede the research table heading"
    )


def test_override_applied_replaces_ai_generated_block():
    """Renderer strips the AI's override block and injects a canonical one."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=True)
    result = render_consultant_note(_V2_MD_WITH_AI_BLOCK, override, audit)
    # Stale AI-generated text must be gone
    assert "旧格式占位" not in result
    # Canonical programmatic values must be present
    assert "引擎建议" in result
    assert "顾问建议" in result


def test_override_applied_shows_trigger_signal():
    """Output must mention the signal(s) that changed (h_t in our fixture)."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=True)
    result = render_consultant_note(_V2_MD_PLAIN, override, audit)
    # h_t weight changed: engine 0.20 → consultant 0.30
    assert "h_t" in result


def test_override_applied_research_table_preserved():
    """The ### 外部研究交叉验证 section must survive override injection."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=True)
    result = render_consultant_note(_V2_MD_PLAIN, override, audit)
    assert "### 外部研究交叉验证" in result


# ── Case 3: audit rejected → strip override block ────────────────────────────

def test_audit_rejected_strips_override_block():
    """When audit is rejected, the ⚠️ 顾问调整 blockquote must be removed."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=False)
    result = render_consultant_note(_V2_MD_WITH_AI_BLOCK, override, audit)
    assert "⚠️ **顾问调整**" not in result


def test_audit_rejected_preserves_research_table():
    """Audit rejection must not delete the research table heading."""
    override = _make_override(applied=True)
    audit = _make_audit(ok=False)
    result = render_consultant_note(_V2_MD_WITH_AI_BLOCK, override, audit)
    assert "### 外部研究交叉验证" in result


def test_audit_rejected_no_override_block_in_plain_md():
    """Audit rejection on markdown without an existing block returns it cleanly."""
    override = _make_override(applied=False)
    audit = _make_audit(ok=False)
    result = render_consultant_note(_V2_MD_PLAIN, override, audit)
    assert "⚠️" not in result
    assert "### 外部研究交叉验证" in result
