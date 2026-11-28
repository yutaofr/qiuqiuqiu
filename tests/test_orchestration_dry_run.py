"""Dry-run integration tests for run_weekly_orchestration.sh.

These tests call the shell script via subprocess. They are safe to run in CI
because:
- All tests use --dry-run (exits before agy and Discord are called).
- test_v2_mock_agy_* uses a Python mock for agy that never calls the real API.
- PYTHONPATH is forwarded so fetch_weekly_briefing.py can import src.*

The briefing fetcher gracefully degrades when network APIs are unavailable
(gdpnow, fred_macro fail but the file is still created — exit 0).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
SCRIPT = REPO / "scripts" / "run_weekly_orchestration.sh"
WEEK_END = "2026-05-15"


# ── Helpers ────────────────────────────────────────────────────────────────────

def _base_env() -> dict:
    """Environment suitable for subprocess calls to the shell script.

    SAFETY GUARANTEE: This MUST never let the real production webhook reach
    the orchestration subprocess.  The trap: stripping DISCORD_WEBHOOK_URL is
    NOT enough, because the orchestration's load_safe_env follows dotenv
    convention — "if env var unset, load from .env".  Stripping is what
    triggers loading.

    Fix: pre-set a sentinel test webhook (and AGY_CMD).  load_safe_env then
    sees pre-existing values and leaves them alone, so the real webhook in
    .env never reaches the test subprocess.  The sentinel value points at
    .invalid TLD (RFC 2606) so any accidental send fails DNS.
    """
    env = os.environ.copy()
    # Ensure src.* imports work inside scripts called by the shell script
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO}:{existing}" if existing else str(REPO)
    # Use the same Python interpreter that pytest is running under so that
    # installed packages (yfinance, pandas, etc.) are available to child
    # scripts.  Without this, the shell script's `python3` may resolve to the
    # system Python which lacks the project's virtual-env packages.
    env["PYTHON_BIN"] = sys.executable
    # Strip developer-env leakage AND replace with safe sentinels so
    # load_safe_env sees pre-existing values and skips the .env load.
    # Sentinels must be syntactically valid URLs / paths so the orchestration
    # script doesn't crash on validation, but must not resolve / execute.
    env["DISCORD_WEBHOOK_URL"] = "https://discord-test.invalid/webhook"
    env["ALERT_WEBHOOK_URL"]   = "https://alert-test.invalid/webhook"
    env["AGY_CMD"] = "/bin/false"   # individual tests override with mock_agy
    # These tests exercise orchestration wiring against whatever Phase 14/15
    # artifacts the checkout holds, so they opt out of the week_end freshness
    # guard explicitly. TestStaleUpstreamGuard covers the guard itself.
    env["WEEKLY_ALLOW_STALE_UPSTREAM"] = "1"
    env.pop("WEEKLY_RUN_UPSTREAM", None)  # never hit the network from tests
    return env


def _run_script(
    tmp_path: Path,
    *,
    dry_run: bool = True,
    extra_env: dict | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """Run the orchestration script with outputs isolated to tmp_path.

    --output-dir keeps the WEEK_DIR in tmp_path while the CWD stays at REPO,
    so src/main.py and other relative-path code continues to work.

    Pre-setting AGY_CMD / DISCORD_WEBHOOK_URL in _base_env() takes priority
    over the developer's .env because load_safe_env now respects pre-existing
    env vars (standard dotenv convention added in E1 patch).
    """
    env = _base_env()
    env.update(extra_env or {})
    args = [
        "bash", str(SCRIPT),
        "--week-end", WEEK_END,
        "--output-dir", str(tmp_path),
    ]
    if dry_run:
        args.append("--dry-run")
    args.extend(extra_args or [])
    return subprocess.run(args, env=env, capture_output=True, text=True,
                          timeout=180, cwd=str(REPO))


# Alias used by the dry-run tests
def _run_dry(
    tmp_path: Path,
    *,
    extra_env: dict | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    return _run_script(tmp_path, dry_run=True, extra_env=extra_env,
                       extra_args=extra_args)


def _read_log(tmp_path: Path) -> str:
    """Return the most recent log file written to REPO/logs/weekly/."""
    log_dir = REPO / "logs" / "weekly"
    if not log_dir.exists():
        return ""
    logs = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime)
    return logs[-1].read_text() if logs else ""


def _read_run_status(tmp_path: Path) -> dict:
    status_file = tmp_path / WEEK_END / "run_status.json"
    return json.loads(status_file.read_text()) if status_file.exists() else {}


def _read_trigger(run_dir: str) -> str:
    trigger = Path(run_dir) / "agy_trigger.md"
    return trigger.read_text() if trigger.exists() else ""


# ── E1: WEEKLY_RESEARCH_MODE gate ─────────────────────────────────────────────

class TestResearchModeGate:
    def test_v1_dry_run_exits_0(self, tmp_path):
        """Default v1 mode dry-run completes successfully."""
        result = _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v1"})
        assert result.returncode == 0, result.stderr

    def test_v1_dry_run_no_briefing_stage(self, tmp_path):
        """v1 mode must not attempt briefing fetch."""
        _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v1"})
        log = _read_log(tmp_path)
        assert "stage=briefing" not in log

    def test_v1_dry_run_no_audit_stage(self, tmp_path):
        """v1 mode must not run the audit stage."""
        _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v1"})
        log = _read_log(tmp_path)
        assert "stage=audit" not in log

    def test_default_mode_is_v1(self, tmp_path):
        """If WEEKLY_RESEARCH_MODE is unset, behaviour must be identical to v1."""
        env = _base_env()
        env.pop("WEEKLY_RESEARCH_MODE", None)   # ensure it's absent
        result = subprocess.run(
            ["bash", str(SCRIPT), "--dry-run", "--week-end", WEEK_END,
             "--output-dir", str(tmp_path)],
            env=env, capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 0, result.stderr
        log = _read_log(tmp_path)
        assert "stage=briefing" not in log

    def test_v2_dry_run_exits_0(self, tmp_path):
        """v2 mode dry-run completes successfully (briefing may degrade)."""
        result = _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v2"})
        assert result.returncode == 0, result.stderr

    def test_run_status_written_on_dry_run(self, tmp_path):
        """run_status.json must exist after a successful dry-run."""
        _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v1"})
        status = _read_run_status(tmp_path)
        assert status.get("success") is True
        assert status.get("week_end") == WEEK_END


# ── E2: Briefing fetch stage ───────────────────────────────────────────────────

class TestBriefingFetchStage:
    def test_v2_dry_run_briefing_stage_in_log(self, tmp_path):
        """v2 mode must attempt briefing fetch — stage=briefing must appear in log."""
        _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v2"})
        log = _read_log(tmp_path)
        assert "stage=briefing" in log

    def test_v2_dry_run_briefing_failure_falls_back_gracefully(self, tmp_path):
        """When briefing fails, script must still exit 0 (graceful v1 fallback)."""
        # Without a real FRED_API_KEY the briefing may partially degrade but
        # fetch_weekly_briefing.py still exits 0, so this tests the happy path.
        # If network is fully blocked, the log will contain
        # 'failed_falling_back_to_v1' and exit is still 0.
        result = _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v2"})
        assert result.returncode == 0, result.stderr

    def test_v2_dry_run_trigger_uses_v2_prompt_when_briefing_succeeds(self, tmp_path):
        """When briefing is created, trigger file must reference v2 prompt."""
        _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v2"})
        status = _read_run_status(tmp_path)
        run_dir = status.get("run_dir", "")
        trigger = _read_trigger(run_dir)
        log = _read_log(tmp_path)

        if "stage=briefing path=" in log:
            # Briefing succeeded — trigger must reference v2 prompt
            assert "weekly_deduction_v2.md" in trigger, (
                f"Expected v2 prompt reference in trigger, got:\n{trigger[:400]}"
            )
            assert "briefing" in trigger.lower()
        else:
            # Briefing failed — trigger falls back to v1
            assert "weekly_deduction.md" in trigger

    def test_v1_trigger_uses_v1_prompt(self, tmp_path):
        """v1 mode trigger must always reference the v1 conductor prompt."""
        _run_dry(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v1"})
        status = _read_run_status(tmp_path)
        run_dir = status.get("run_dir", "")
        trigger = _read_trigger(run_dir)
        assert "weekly_deduction.md" in trigger
        assert "weekly_deduction_v2.md" not in trigger


# ── E3: Audit stage (mock agy) ────────────────────────────────────────────────

# A minimal mock agy Python script used for E3 tests.  It is written to a
# temp file and called via AGY_CMD.  It:
#   1. Writes a valid consultant_override.json to the path embedded in the trigger.
#   2. Prints a valid markdown insight to stdout (the agy "output").
_MOCK_AGY_SCRIPT = textwrap.dedent("""\
    #!/usr/bin/env python3
    \"\"\"Mock agy for orchestration E3 tests.\"\"\"
    import json, re, sys
    from pathlib import Path

    # run_with_timeout passes: cmd --add-dir DIR --dangerously-skip-permissions
    #                               --print-timeout Xs --print <prompt>
    args = sys.argv[1:]
    prompt = ""
    for i, a in enumerate(args):
        if a == "--print" and i + 1 < len(args):
            prompt = args[i + 1]
            break

    # Write valid consultant_override.json if path present in trigger
    m = re.search(r"consultant_override\\.json sidecar to:\\s*(\\S+)", prompt)
    if m:
        override_path = m.group(1).strip()
        Path(override_path).parent.mkdir(parents=True, exist_ok=True)
        override = {
            "week_end": "2026-05-15",
            "override_applied": False,
            "delta_weights_engine": {
                "s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15,
            },
            "delta_weights_consultant": {
                "s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15,
            },
            "research_findings": [
                {"signal": "s_t",     "stance": "insufficient_evidence",
                 "summary": "mock", "evidence_refs": []},
                {"signal": "h_t",     "stance": "insufficient_evidence",
                 "summary": "mock", "evidence_refs": []},
                {"signal": "rho_t",   "stance": "insufficient_evidence",
                 "summary": "mock", "evidence_refs": []},
                {"signal": "k_hat_t", "stance": "insufficient_evidence",
                 "summary": "mock", "evidence_refs": []},
            ],
            "news_citations": [],
            "override_justification": None,
        }
        Path(override_path).write_text(json.dumps(override), encoding="utf-8")

    # Agy insight → stdout
    print("### 周期状态观察\\n\\nMock test output.\\n\\n**系统结论**：Mock.", end="")
    sys.exit(0)
""")


class TestAuditStage:
    @pytest.fixture()
    def mock_agy(self, tmp_path) -> str:
        """Return path to a mock agy executable that creates a valid override JSON.

        Uses sys.executable as the shebang so the right Python is always used.
        Returned as a bare path (no "python3 /path") so run_with_timeout can
        use it as cmd_parts[0] directly.
        """
        script = tmp_path / "mock_agy"
        # Prepend the exact Python interpreter used by pytest as shebang
        content = f"#!{sys.executable}\n" + "\n".join(
            _MOCK_AGY_SCRIPT.splitlines()[1:]  # drop the #!/usr/bin/env python3 line
        )
        script.write_text(content)
        script.chmod(0o755)
        return str(script)

    def _run_full(
        self,
        tmp_path: Path,
        mock_agy: str,
        *,
        extra_env: dict | None = None,
    ) -> tuple[subprocess.CompletedProcess, str]:
        """Run the script WITHOUT --dry-run (so agy and audit stages fire).

        work-root=tmp_path prevents load_safe_env from finding the developer's
        .env, ensuring AGY_CMD=mock_agy is honoured and Discord is never sent.
        """
        result = _run_script(
            tmp_path,
            dry_run=False,
            extra_env={
                "AGY_CMD": mock_agy,
                "AGY_TIMEOUT_SECONDS": "30",
                "WEEKLY_RESEARCH_MODE": "v2",
                # Pin the Claude engine: this suite exercises the agy/Claude v2
                # path via mock_agy. Without this, the default codex_orchestrated
                # engine would invoke the real `codex` binary.
                "WEEKLY_AI_ENGINE": "claude",
                **(extra_env or {}),
            },
        )
        log = _read_log(tmp_path)
        return result, log

    def test_v2_audit_stage_runs_after_agy(self, tmp_path, mock_agy):
        """In v2 mode with a valid override, audit stage must appear in the log."""
        _, log = self._run_full(tmp_path, mock_agy)
        assert "stage=audit" in log, (
            f"Expected 'stage=audit' in log. Log tail:\n{log[-800:]}"
        )

    def test_v2_audit_accepted_when_override_valid(self, tmp_path, mock_agy):
        """Valid override (all insufficient_evidence) → audit accepted."""
        _, log = self._run_full(tmp_path, mock_agy)
        if "stage=audit" in log:
            assert "status=accepted" in log, (
                f"Expected audit accepted. Log:\n{log[-800:]}"
            )

    def test_v2_audit_journal_written(self, tmp_path, mock_agy):
        """After an accepted audit, override_journal.jsonl must exist."""
        self._run_full(tmp_path, mock_agy)
        log = _read_log(tmp_path)
        if "stage=audit status=accepted" in log:
            # Journal goes to WEEK_DIR; with --output-dir it's <tmp_path>/<week_end>/
            journal = tmp_path / WEEK_END / "override_journal.jsonl"
            assert journal.exists(), f"Expected journal at {journal}"
            lines = journal.read_text().splitlines()
            assert len(lines) >= 1
            entry = json.loads(lines[0])
            assert entry.get("outcome") == "accepted"

    def test_v1_mode_no_audit_stage(self, tmp_path, mock_agy):
        """v1 mode must never run the audit stage, even with a mock agy."""
        _run_script(tmp_path, dry_run=False, extra_env={
            "AGY_CMD": mock_agy,
            "AGY_TIMEOUT_SECONDS": "30",
            "WEEKLY_RESEARCH_MODE": "v1",
        })
        log = _read_log(tmp_path)
        assert "stage=audit" not in log


# ── Stale upstream guard ───────────────────────────────────────────────────────

class TestStaleUpstreamGuard:
    def test_stale_snapshot_blocks_digest(self, tmp_path):
        # The checkout's Phase 14 latest never covers this far-future week.
        week = "2099-01-02"
        env = _base_env()
        env.pop("WEEKLY_ALLOW_STALE_UPSTREAM")
        result = subprocess.run(
            ["bash", str(SCRIPT), "--week-end", week, "--output-dir", str(tmp_path), "--dry-run"],
            env=env, capture_output=True, text=True, timeout=180, cwd=str(REPO),
        )
        assert result.returncode == 1, result.stderr
        status = json.loads((tmp_path / week / "run_status.json").read_text())
        assert status["success"] is False
        assert status["stage"] == "stale_upstream"
        # Dry-run must never send the Discord alert.
        assert not (tmp_path / week / "notified_error_stale_upstream.ok").exists()
