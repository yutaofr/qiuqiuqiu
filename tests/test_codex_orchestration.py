"""Integration tests for the Codex-orchestrated AI engine in
run_weekly_orchestration.sh.

These tests are CI-safe:
- A mock `codex` CLI replaces the real binary (handles `login status` + `exec`).
- A mock `agy`/Claude CLI replaces the fallback engine.
- A local HTTP server stands in for the Discord webhook.
No real network LLM call is ever made.

What is covered:
- happy path: codex engine emits markdown + fenced JSON -> split -> audit -> send
- fallback: codex operational failure -> Claude engine takes over -> send
- graceful: codex emits markdown but NO override block -> v1 engine-only render
- dry-run: v2 default engine builds the codex orchestrator trigger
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


# ── Mock CLIs ────────────────────────────────────────────────────────────────

# Mock `codex`: supports `codex login status` (exit 0) and
# `codex exec ... -o <raw> <trigger>`.  Behaviour is controlled by the
# MOCK_CODEX_MODE env var: ok | fail | auth_fail | no_override.
_MOCK_CODEX = textwrap.dedent('''\
    #!__PYTHON__
    import json, os, sys
    from pathlib import Path

    args = sys.argv[1:]
    mode = os.environ.get("MOCK_CODEX_MODE", "ok")

    if args and args[0] == "login":
        # `codex login status`
        if mode == "auth_fail":
            sys.exit(1)
        print("Logged in using MOCK")
        sys.exit(0)

    if args and args[0] == "exec":
        if mode == "auth_fail":
            # should never reach exec, but be safe
            sys.exit(1)
        if mode == "fail":
            sys.stderr.write("mock codex exec hard failure\\n")
            sys.exit(3)
        raw = None
        for i, a in enumerate(args):
            if a == "-o" and i + 1 < len(args):
                raw = args[i + 1]
        md = "### 周期状态观察\\n\\nMock codex orchestrated output.\\n\\n**系统结论**：Mock."
        if mode == "no_override":
            Path(raw).write_text(md + "\\n", encoding="utf-8")
            sys.exit(0)
        override = {
            "week_end": "2026-05-15",
            "override_applied": False,
            "delta_weights_engine":     {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
            "delta_weights_consultant": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
            "research_findings": [
                {"signal": "s_t",     "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
                {"signal": "h_t",     "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
                {"signal": "rho_t",   "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
                {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
            ],
            "news_citations": [],
            "override_justification": None,
        }
        block = md + "\\n\\n```json\\n" + json.dumps(override) + "\\n```\\n"
        Path(raw).write_text(block, encoding="utf-8")
        sys.exit(0)

    sys.exit(0)
''')

# Mock `agy`/Claude fallback: writes a valid override sidecar (path embedded in
# the trigger) and prints markdown to stdout — mirrors the real agy contract.
_MOCK_AGY = textwrap.dedent('''\
    #!__PYTHON__
    import json, re, sys
    from pathlib import Path

    args = sys.argv[1:]
    prompt = ""
    for i, a in enumerate(args):
        if a == "--print" and i + 1 < len(args):
            prompt = args[i + 1]
            break

    m = re.search(r"consultant_override\\.json sidecar to:\\s*(\\S+)", prompt)
    if m:
        p = m.group(1).strip()
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        override = {
            "week_end": "2026-05-15",
            "override_applied": False,
            "delta_weights_engine":     {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
            "delta_weights_consultant": {"s_t": 0.4, "h_t": 0.2, "rho_t": 0.25, "k_hat_t": 0.15},
            "research_findings": [
                {"signal": "s_t",     "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
                {"signal": "h_t",     "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
                {"signal": "rho_t",   "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
                {"signal": "k_hat_t", "stance": "insufficient_evidence", "summary": "mock", "evidence_refs": []},
            ],
            "news_citations": [],
            "override_justification": None,
        }
        Path(p).write_text(json.dumps(override), encoding="utf-8")
    print("### 周期状态观察\\n\\nMock CLAUDE fallback output.\\n\\n**系统结论**：Mock.", end="")
    sys.exit(0)
''')


def _write_exe(path: Path, body: str) -> str:
    path.write_text(body.replace("__PYTHON__", sys.executable), encoding="utf-8")
    path.chmod(0o755)
    return str(path)


# ── Webhook server ─────────────────────────────────────────────────────────────

def _start_webhook(tmp_path: Path) -> tuple[subprocess.Popen, int, Path]:
    count_path = tmp_path / "discord_count.txt"
    server_py = tmp_path / "discord_server.py"
    server_py.write_text(
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "from pathlib import Path\n"
        "import sys\n"
        f"count_path = Path({str(count_path)!r})\n"
        "count_path.write_text('0', encoding='utf-8')\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def do_POST(self):\n"
        "        c = int(count_path.read_text(encoding='utf-8')) + 1\n"
        "        count_path.write_text(str(c), encoding='utf-8')\n"
        "        self.send_response(204); self.end_headers()\n"
        "    def log_message(self, *a):\n"
        "        pass\n"
        "s = HTTPServer(('127.0.0.1', 0), H)\n"
        "print(s.server_port); sys.stdout.flush()\n"
        "while True:\n"
        "    s.handle_request()\n",
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        [sys.executable, str(server_py)], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    assert proc.stdout is not None
    port = int(proc.stdout.readline().strip())
    return proc, port, count_path


# ── Runner ─────────────────────────────────────────────────────────────────────

def _base_env() -> dict:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO}:{existing}" if existing else str(REPO)
    env["PYTHON_BIN"] = sys.executable
    for k in ("AGY_CMD", "CODEX_CMD", "WEEKLY_AI_ENGINE",
              "DISCORD_WEBHOOK_URL", "ALERT_WEBHOOK_URL", "MOCK_CODEX_MODE",
              "WEEKLY_RUN_UPSTREAM"):
        env.pop(k, None)
    # Orchestration wiring tests run against the checkout's Phase 14/15 artifacts,
    # so they opt out of the week_end freshness guard (covered elsewhere).
    env["WEEKLY_ALLOW_STALE_UPSTREAM"] = "1"
    return env


def _run(tmp_path: Path, *, extra_env: dict, dry_run: bool = False) -> subprocess.CompletedProcess:
    env = _base_env()
    env.update(extra_env)
    args = ["bash", str(SCRIPT), "--week-end", WEEK_END, "--output-dir", str(tmp_path)]
    if dry_run:
        args.append("--dry-run")
    return subprocess.run(args, env=env, capture_output=True, text=True,
                          timeout=180, cwd=str(REPO))


def _latest_log() -> str:
    log_dir = REPO / "logs" / "weekly"
    if not log_dir.exists():
        return ""
    logs = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime)
    return logs[-1].read_text() if logs else ""


def _briefing_succeeded(log: str) -> bool:
    return "stage=briefing path=" in log


# ── Tests ──────────────────────────────────────────────────────────────────────

def test_codex_dry_run_builds_orchestrator_trigger(tmp_path):
    """v2 dry-run with the default codex engine writes an orchestrator trigger
    that references the v2 contract and dispatches the Claude research agent."""
    result = _run(tmp_path, extra_env={"WEEKLY_RESEARCH_MODE": "v2"}, dry_run=True)
    assert result.returncode == 0, result.stderr
    log = _latest_log()
    if not _briefing_succeeded(log):
        pytest.skip("briefing fetch unavailable in this environment")
    status = json.loads((tmp_path / WEEK_END / "run_status.json").read_text())
    trigger = (Path(status["run_dir"]) / "agy_trigger.md").read_text()
    assert "ORCHESTRATOR" in trigger
    assert "conductor/weekly_deduction_v2.md" in trigger
    assert "--print --dangerously-skip-permissions" in trigger  # research dispatch
    assert "```json" in trigger                                  # combined-output contract
    assert "engine=codex_orchestrated" in log


def test_codex_happy_path_sends(tmp_path):
    """codex engine: emits markdown + fenced JSON -> split -> audit accepted -> Discord."""
    mock_codex = _write_exe(tmp_path / "mock_codex", _MOCK_CODEX)
    proc, port, count = _start_webhook(tmp_path)
    try:
        result = _run(tmp_path, extra_env={
            "WEEKLY_RESEARCH_MODE": "v2",
            "WEEKLY_AI_ENGINE": "codex_orchestrated",
            "CODEX_CMD": mock_codex,
            "MOCK_CODEX_MODE": "ok",
            "AGY_TIMEOUT_SECONDS": "60",
            "DISCORD_WEBHOOK_URL": f"http://127.0.0.1:{port}/webhook",
        })
        log = _latest_log()
    finally:
        proc.terminate(); proc.wait(timeout=10)

    if not _briefing_succeeded(log):
        pytest.skip("briefing fetch unavailable in this environment")
    assert "engine=codex_orchestrated split=markdown+override" in log, log[-1200:]
    assert "stage=audit status=accepted" in log, log[-1200:]
    assert result.returncode == 0, result.stderr
    assert (tmp_path / WEEK_END / "sent_discord.ok").exists()
    assert count.read_text() == "1"


def test_codex_failure_falls_back_to_claude(tmp_path):
    """codex operational failure -> Claude fallback engine produces + sends."""
    mock_codex = _write_exe(tmp_path / "mock_codex", _MOCK_CODEX)
    mock_agy = _write_exe(tmp_path / "mock_agy", _MOCK_AGY)
    proc, port, count = _start_webhook(tmp_path)
    try:
        result = _run(tmp_path, extra_env={
            "WEEKLY_RESEARCH_MODE": "v2",
            "WEEKLY_AI_ENGINE": "codex_orchestrated",
            "CODEX_CMD": mock_codex,
            "MOCK_CODEX_MODE": "fail",       # codex exec exits non-zero
            "AGY_CMD": mock_agy,             # claude fallback
            "AGY_TIMEOUT_SECONDS": "60",
            "DISCORD_WEBHOOK_URL": f"http://127.0.0.1:{port}/webhook",
        })
        log = _latest_log()
    finally:
        proc.terminate(); proc.wait(timeout=10)

    if not _briefing_succeeded(log):
        pytest.skip("briefing fetch unavailable in this environment")
    assert "falling_back=claude" in log, log[-1200:]
    assert "stage=agy_output path=" in log and "engine=claude" in log, log[-1200:]
    assert result.returncode == 0, result.stderr
    assert (tmp_path / WEEK_END / "sent_discord.ok").exists()


def test_codex_auth_failure_falls_back_to_claude(tmp_path):
    """codex login-status failure (expired subscription) -> Claude fallback."""
    mock_codex = _write_exe(tmp_path / "mock_codex", _MOCK_CODEX)
    mock_agy = _write_exe(tmp_path / "mock_agy", _MOCK_AGY)
    proc, port, count = _start_webhook(tmp_path)
    try:
        result = _run(tmp_path, extra_env={
            "WEEKLY_RESEARCH_MODE": "v2",
            "WEEKLY_AI_ENGINE": "codex_orchestrated",
            "CODEX_CMD": mock_codex,
            "MOCK_CODEX_MODE": "auth_fail",
            "AGY_CMD": mock_agy,
            "AGY_TIMEOUT_SECONDS": "60",
            "DISCORD_WEBHOOK_URL": f"http://127.0.0.1:{port}/webhook",
        })
        log = _latest_log()
    finally:
        proc.terminate(); proc.wait(timeout=10)

    if not _briefing_succeeded(log):
        pytest.skip("briefing fetch unavailable in this environment")
    assert "auth=failed" in log, log[-1200:]
    assert "falling_back=claude" in log, log[-1200:]
    assert result.returncode == 0, result.stderr


def test_codex_no_override_is_graceful(tmp_path):
    """codex emits markdown but no fenced JSON -> audit skipped, v1 engine-only
    render still sends (no Claude retry)."""
    mock_codex = _write_exe(tmp_path / "mock_codex", _MOCK_CODEX)
    proc, port, count = _start_webhook(tmp_path)
    try:
        result = _run(tmp_path, extra_env={
            "WEEKLY_RESEARCH_MODE": "v2",
            "WEEKLY_AI_ENGINE": "codex_orchestrated",
            "CODEX_CMD": mock_codex,
            "MOCK_CODEX_MODE": "no_override",
            "AGY_TIMEOUT_SECONDS": "60",
            "DISCORD_WEBHOOK_URL": f"http://127.0.0.1:{port}/webhook",
        })
        log = _latest_log()
    finally:
        proc.terminate(); proc.wait(timeout=10)

    if not _briefing_succeeded(log):
        pytest.skip("briefing fetch unavailable in this environment")
    assert "split=no_override_block" in log, log[-1200:]
    assert "falling_back=claude" not in log, "missing override must NOT trigger fallback"
    assert "stage=audit status=skipped" in log, log[-1200:]
    assert result.returncode == 0, result.stderr
    assert (tmp_path / WEEK_END / "sent_discord.ok").exists()
