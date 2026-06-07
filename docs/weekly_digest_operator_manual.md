# Weekly Digest Operator Manual

## Purpose

This workflow runs once per week on the local macOS host after Friday U.S. market close. It generates the weekly report, sanitizes it, invokes agy (Antigravity CLI) in agent mode for an AI interpretation, and posts the result to Discord.

The workflow is paper-only. It does not submit broker orders.

## Inputs

- Local repository checkout
- `ALERT_WEBHOOK_URL` in `.env` or the process environment
- `DISCORD_WEBHOOK_URL` is also accepted as a compatibility alias
- `AGY_CMD` in `.env` or the process environment. Must point to the `agy` (Claude) binary — used as the **research web agent** and the **fallback** AI engine.
- Optional `AGY_TIMEOUT_SECONDS`; default is `600` (raise to ~900 for the codex-orchestrated engine, which also runs the nested Claude research call).
- Optional `WEEKLY_AI_ENGINE` — selects the v2 AI engine: `codex_orchestrated` (default) or `claude`. See "AI Engine Selection" below.
- Optional `CODEX_CMD` (default `codex`) and `CODEX_MODEL` (default: codex's configured model).
- Optional `WEEKLY_ORCH_NOW_UTC` or `--now-utc` for deterministic dry-runs
- `conductor/weekly_deduction.md` (v1) / `conductor/weekly_deduction_v2.md` (v2) — the agent instruction files

## Outputs

- `weekly_report.json`
- `weekly_report_sanitized.json`
- `agy_trigger.md`
- `agy_insight.md`
- `run_status.json`
- `sent_discord.ok`
- `notified_error_<stage>.ok`

## Manual Run

Dry-run:

```bash
bash scripts/run_weekly_orchestration.sh --dry-run --work-root /ABSOLUTE/PATH/TO/qiuqiuqiu
```

Pinned fake clock:

```bash
bash scripts/run_weekly_orchestration.sh \
  --dry-run \
  --work-root /ABSOLUTE/PATH/TO/qiuqiuqiu \
  --now-utc 2026-04-24T21:00:00Z
```

The `--week-end` flag is optional. When omitted, the script computes the latest completed Friday in `America/New_York`.

## Runtime Rules

- The sanitizer is mandatory.
- agy receives a short trigger prompt referencing `conductor/weekly_deduction.md` and the sanitized JSON path.
- agy runs in `--print` mode with `--dangerously-skip-permissions` for headless execution.
- The model used is whatever is configured globally in agy `settings.json`.
- `sent_discord.ok` prevents duplicate successful sends.
- `notified_error_<stage>.ok` prevents duplicate error spam.
- `--resend` requires `--resend-reason`.
- `.env` must be `0600` before it is read.
- The webhook loader accepts `ALERT_WEBHOOK_URL` first and `DISCORD_WEBHOOK_URL` as a fallback alias.

## AI Engine Selection (v2 research mode)

When `WEEKLY_RESEARCH_MODE=v2` and the briefing pack is available, the AI step is
selected by `WEEKLY_AI_ENGINE`:

- **`codex_orchestrated`** (default): Bash launches one Codex agent that (1) reads
  the engine signals + briefing, (2) dispatches **Claude** (`AGY_CMD`) as a live
  web-research agent (PIT-clipped to `week_end`), (3) synthesizes both sides, and
  (4) emits its analysis as a final message containing the markdown note plus a
  fenced ```json `consultant_override` block. The orchestrator script splits that
  into `agy_insight.md` + `consultant_override.json`. Codex runs with
  `--dangerously-bypass-approvals-and-sandbox` + `approval_policy=never` and writes
  no files (output captured via `-o`).
- **`claude`**: the legacy v2 path — Claude reads the sanitized report + briefing
  and writes both artifacts itself.

**Fallback chain (operational failure only):** if the Codex engine fails to *run*
(non-zero exit, timeout, empty output, or expired `codex login` auth), the step
falls back to the Claude engine. If Codex runs but its override is *audit-rejected*,
the run degrades to engine-only output (it does **not** retry with Claude). The
9-rule audit gates whichever engine produced the override.

**Auth (no API keys — subscription login):** Codex authenticates via
`~/.codex/auth.json` (`codex login`); Claude via its own login store. The launchd
job must run with the correct `HOME`. Codex auth is pre-flight-checked
(`codex login status`); an expired session falls back to Claude and, if both
engines are unavailable, emits the error webhook. v1 mode always uses the Claude
path regardless of `WEEKLY_AI_ENGINE`.

Rollback: set `WEEKLY_AI_ENGINE=claude`.

## Troubleshooting

- If the report step fails, check `outputs/phase14/cycle_snapshot_latest.json`.
- If the Phase 15 summary is missing, run `python scripts/run_phase15_sandbox.py --week-end YYYY-MM-DD`.
- If Discord delivery fails, inspect the weekly log under `logs/weekly/`.
- If agy interpretation fails after a successful report build, inspect `run_status.json` and `logs/weekly/`. The orchestrator invokes agy via `--print --dangerously-skip-permissions`; persistent failures usually mean authentication issues, network problems, or model-side latency exceeding `AGY_TIMEOUT_SECONDS` (default 600s).
- If the script rejects `.env`, fix the file mode to `0600`.
- To iterate on the AI deduction quality, edit `conductor/weekly_deduction.md` — no orchestration code changes needed.
