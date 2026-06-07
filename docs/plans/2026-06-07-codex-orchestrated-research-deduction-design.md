# Codex-Orchestrated Research-Augmented Weekly Deduction — Design

**Date:** 2026-06-07
**Status:** Approved & **verified end-to-end** (real job posted to Discord for week-end 2026-06-05)
**Scope:** Replace the single Claude (`agy`) AI step in the weekly orchestration with a **role-decomposed multi-CLI pipeline** where Codex orchestrates and Claude serves as the live web-research agent. Target instrument: QQQ.
**Supersedes the AI-step internals of:** `docs/plans/2026-05-22-research-augmented-deduction-design.md` (the briefing fetcher, 9-rule audit, override journal, and Discord renderer from that design are **reused unchanged**).

---

## 1. Motivation

The existing pipeline (`scripts/run_weekly_orchestration.sh`) ends with `agy` (Claude CLI) reading a sanitized engine JSON + a deterministic briefing pack and writing a Discord-bound note + `consultant_override.json`. The request: perform the **AI analysis via Codex**, grounded in what the quant engine ("current model") inferred, augmented by Codex's *own research*, with the two-sided synthesis (engine + research) delivered to Discord.

The verification phase (see §3) overturned the naive "swap Claude → Codex" plan: **Codex `exec` cannot perform live web search.** This forced the final architecture — Codex *orchestrates* and delegates the web-research leg to Claude, which **can** search — playing each CLI to its proven strength.

---

## 2. Locked Decisions

| # | Question | Decision |
|---|---|---|
| 1 | The "two sides" | **Engine SRD signals** (current model) **+ live research** |
| 2 | Research sourcing | **Hybrid**: deterministic `briefing.json` + **live web research via Claude**, PIT-clipped to `week_end` |
| 3 | Output scope | **Full override + audit reuse** — emits `consultant_override.json`, 9-rule audit gates it, journal appends, Discord shows engine→consultant block |
| 4 | Cutover | **Switchable** `WEEKLY_AI_ENGINE`, default the Codex-orchestrated path; Claude-only path retained for fallback/rollback |
| 5 | Fallback trigger | **Operational failure only** (exit≠0 / timeout / empty output). Audit rejection → engine-only, as today |
| 6 | Naming | Keep `agy` as the engine-neutral name for "the AI analysis step" |
| 7 | Roles | **Codex** = orchestrator + analyser + reporter; **Claude (`agy`)** = research web agent |
| 8 | Control flow | **Codex literally orchestrates** — Bash launches one Codex agent that spawns Claude for research, then analyses + reports |

---

## 3. Verified Real-Run Findings (empirical — these override the original assumptions)

All findings below are from real runs on **2026-06-05** (codex-cli 0.137.0, claude 2.1.131, gpt-5.5/xhigh, ChatGPT + Claude subscription auth — **no API keys**).

| # | Assumption | Real-run result |
|---|---|---|
| F1 | `codex exec --search` enables web search | ❌ **`--search` is interactive-only** (rejected by `exec`). |
| F2 | `-c tools.web_search=true` enables it for `exec` | ❌ **Inert** — 0 web-search events across full runs; feature flags show `web_search_request`/`web_search_cached` *deprecated*, `search_tool` *removed*. |
| F3 | Codex can do its own research | ❌ **Codex `exec` cannot live-web-search.** It reads files via shell (`sed`/`cat`) + reasons; with no search it either emits `news_citations: []` (honest) or **fabricates** a citation (the audit's rule 8 only checks the *date*, so a hallucinated cite can pass). |
| F4 | Claude `--print` can web-search non-interactively | ✅ **Confirmed** — returned real URLs and *correctly refused* to assert a publish date it couldn't verify (PIT-aware). |
| F5 | Codex can spawn `claude` as a nested subprocess | ✅ **Confirmed** (37 s) under `--dangerously-bypass-approvals-and-sandbox` + `approval_policy=never`; nested `claude` gets network + subscription auth via inherited env. |
| F6 | `-s workspace-write` + Codex writing the sidecar | ❌ **HANGS** (26 min, 0.07 s CPU = blocked, not computing). Root cause: Codex writing a file under sandbox. |
| F7 | Capturing Codex output | ✅ `-o <file>` captures the **final message verbatim** (no reasoning noise). Codex emits markdown + a fenced ```json block; Bash splits it. **No file writes by Codex.** |
| F8 | Sanitized report has `delta_weights_engine` | ❌ Real schema is `phase14`/`phase15` (no such field). The orchestrator prompt must instruct mapping + conservative derivation. |
| F9 | Downstream is engine-agnostic | ✅ Same two artifacts (`agy_insight.md` + `consultant_override.json`) flow through the **unchanged** 9-rule audit → renderer → `send_insight` → Discord. |
| F10 | End-to-end produces a real, audited, two-sided result | ✅ **Posted to Discord.** Codex→Claude(research)→Codex(analyse+report) yielded `override_applied: true` (`h_t: tension_stronger`) driven by live concentration-risk news (dated ≤ week_end); audit ACCEPTED all 9 rules. |

**Headline:** the working sandbox posture is **full-access + `approval_policy=never` + output via `-o` (Codex writes no files)**. Web search is **Claude's job, not Codex's**.

---

## 4. Architecture

```
1. Engine (src/main.py)        → weekly_report.json → sanitized_report.json   [UNCHANGED]
2. Briefing fetcher            → briefing.json                                 [UNCHANGED]
3. agy step (Codex-orchestrated AI)                                            [CHANGED — internals only]
   Bash launches ONE Codex agent (orchestrator):
     a. Codex reads sanitized.json + briefing.json (read-only shell)
     b. Codex SPAWNS Claude as the research web agent:
          claude --print --dangerously-skip-permissions "<PIT research prompt>"
        → live web search, news dated ≤ week_end, cited (HEADLINE|PUBLISHER|URL|DATE)
     c. Codex ANALYSES: synthesizes engine signals (side 1) + research+briefing (side 2)
     d. Codex REPORTS: final message = markdown (§8.1) + fenced ```json consultant_override (§8.2)
   Bash SPLITS the final message → agy_insight.md + consultant_override.json
4. Override audit (9 rules) → journal → render_consultant → send_insight → Discord   [UNCHANGED]
```

**Invariants (all preserved from the v2 design):** engine artifacts never mutated by AI; PIT applies to research (every citation ≤ `week_end`); override is additive (engine number and consultant number both reach the reader); audit-first (every override, incl. no-op, journaled); rollback = flip `WEEKLY_AI_ENGINE`.

---

## 5. Codex Invocation Contract (orchestrator)

**Verified-working argv:**
```bash
codex exec --ephemeral \
  --dangerously-bypass-approvals-and-sandbox \
  -C "$WORK_ROOT" \
  -c approval_policy=never \
  -o "$AGY_RAW" \
  "$ORCHESTRATOR_PROMPT"   < /dev/null
```
- **`--dangerously-bypass-approvals-and-sandbox`** — required so the nested `claude` gets network. This matches today's Claude posture (`--dangerously-skip-permissions`), so it is **not a regression**. (`-s workspace-write` is *not* usable — F6 hang.)
- **`approval_policy=never`** — non-interactive; Codex never blocks asking to run `claude`.
- **`-o "$AGY_RAW"`** — captures Codex's final message (markdown + fenced JSON). **Codex writes no files** (avoids F6).
- **`< /dev/null`** — never block on stdin.
- **Hard timeout** — wrap in a Python `subprocess.run(timeout=…)` reusing `AGY_TIMEOUT_SECONDS` (default raised to ~900 s: orchestrator + nested Claude + analysis ≈ 5 min observed). The shell's existing timeout shim is generalized for this.
- **Model** — uses the user's Codex default (gpt-5.5/xhigh); overridable via `CODEX_MODEL` → `-m`.

**Orchestrator prompt** (built by the shell, engine-specific) instructs Codex to: read the contract from `conductor/weekly_deduction_v2.md`; read the two inputs; run the Claude research command; synthesize; and emit **final message = markdown then a single fenced ```json `consultant_override` block**. It also carries the **F8** mapping note (phase14/phase15 → engine signals; derive `delta_weights_engine` conservatively if absent).

---

## 6. Claude Research-Agent Contract

```bash
claude --print --dangerously-skip-permissions "<research prompt>"
```
- Research prompt is **PIT-bounded**: "find news published ON OR BEFORE `week_end` … only include items whose date you can confirm ≤ `week_end`; if none, output `NO_PIT_NEWS`." (Verified F4: Claude honors this and refuses unverifiable dates.)
- Output format: up to 4 lines `HEADLINE | PUBLISHER | URL | YYYY-MM-DD`, consumed by Codex and surfaced as `news_citations` (PIT re-checked by audit rules 2 & 8).
- Claude auth: its own subscription login (no API key), inherited via env when Codex spawns it.

---

## 7. Output → Split → Audit (downstream UNCHANGED)

- **Splitter** (~15 lines, new, in the shell): parse `$AGY_RAW`; the last ```json fence → `consultant_override.json`; the markdown before it → `agy_insight.md`. JSON parse failure ⇒ treat as operational failure of the analysis (graceful path).
- **Audit** (`scripts/audit_override.py`) — **unchanged**, all 9 rules gate the output. (Note: it does not read the sanitized report.)
- **Render + send** (`src/output/send_insight.py --mode insight_v2`) — **unchanged**; re-runs the audit internally, injects the override block, posts to Discord.

---

## 8. Selector, Fallback Chain & Auth

**Selector / env (added to the `load_safe_env` allowlist):**

| Var | Default | Purpose |
|---|---|---|
| `WEEKLY_AI_ENGINE` | `codex_orchestrated` | `codex_orchestrated` \| `claude` |
| `CODEX_CMD` | `codex` | Codex binary override |
| `CODEX_MODEL` | *(unset → codex default)* | `-m` value |
| `AGY_CMD` | *(as today)* | **Kept** — Claude binary (research agent **and** fallback engine) |
| `AGY_TIMEOUT_SECONDS` | `900` | shared hard timeout |

**Fallback chain (operational failure only):** `codex_orchestrated` → `claude` (the original v2 Claude-only flow) → engine-only + error webhook. Audit rejection of a produced override → engine-only (today's behavior). The same 9-rule audit gates whichever path produces the override.

**Auth (no API keys — subscription login):** Codex via `~/.codex/auth.json` (ChatGPT), Claude via its own login store. The launchd job must run with the correct `HOME` so both CLIs find credentials. **New pre-flight gate:** `codex login status` (and a Claude auth check) before the run; on expiry → `send_insight --mode fallback_error` with a "subscription auth expired — re-login required" message (subscription tokens lapse; an unattended job can't re-login interactively).

---

## 9. PIT & Security

- **PIT — three layers (unchanged + reinforced):** prompt 自动拒绝规则 (drop news > `week_end`) + Claude's verified date-refusal (F4) + audit rules 2/8. The deterministic briefing remains the source of truth for market figures (`manifest_sha256` replayable); live news is inherently non-replayable (accepted hybrid tradeoff).
- **Hallucination guard:** because Codex *alone* fabricated a citation (F3) and the audit can't verify a URL is real, the design routes **all** news via Claude's real search; the orchestrator prompt forbids Codex from inventing `news_citations` (it may only pass through Claude's findings).
- **Security posture:** identical risk class to today's `agy` (`--dangerously-skip-permissions`). *Optional hardening:* post-run `git status --porcelain` to assert nothing tracked changed outside `.temp/`.

---

## 10. Touch-Points

| File | Change |
|---|---|
| `scripts/run_weekly_orchestration.sh` | Generalize the AI-step shim into an **engine-chain runner**: per-engine argv (Codex-orchestrator vs Claude-only), `-o` capture, **output splitter**, fallback chain, pre-flight auth gate. Extend `load_safe_env` allowlist (`WEEKLY_AI_ENGINE`, `CODEX_CMD`, `CODEX_MODEL`). Engine-specific trigger-prompt builder (orchestrator prompt incl. the Claude research command + F8 mapping note). |
| `scripts/compare_prompts_offline.py` | Engine-aware A/B (codex-orchestrated vs claude). `AGY_CMD` default kept. |
| Tests (`test_orchestration_dry_run.py`, `test_weekly_orchestration_contract.py`, integration) | Add a **Codex mock stub** (emits markdown + fenced JSON via `-o`; optionally a nested-claude mock); fallback-chain cases; splitter unit tests; "missing-override is graceful" case. Existing `AGY_CMD=mock_agy` stubs stay green. |
| Docs (`weekly_digest_operator_manual.md`, `canary_setup.md`, `README`) | Document the multi-CLI flow, selector, fallback, and auth pre-flight. |
| **Unchanged** | `src/main.py`, sanitizer, `fetch_weekly_briefing.py`, `audit_override.py`, `src/audit/*`, `render_consultant.py`, `send_insight.py`, journal, `run_status.json` schema, canary, `conductor/weekly_deduction_v2.md` (engine-neutral; orchestration adds an engine-specific *trigger* wrapper, not edits to the contract file). |

*Optional, backward-compatible:* record `"engine"` + `"research_agent"` in `override_journal.jsonl` / `run_status.json`.

---

## 11. Testing & Rollout

**CI (mock CLIs — no network, no real LLM, no auth):** unit + golden-integration with stubbed Codex/Claude. Real CLIs only in manual smoke + canary.

**Rollout (honors "default Codex" + repo discipline):**
1. Land engine-chain runner + splitter + pre-flight gate + mock stubs + tests (`WEEKLY_AI_ENGINE=codex_orchestrated` default).
2. Manual smoke `--dry-run` against the latest week → human-review `agy_insight.md`, `consultant_override.json`, audit result. *(Done once already for 2026-06-05 — posted to Discord, audit ACCEPTED, override applied from live research.)*
3. First scheduled run posts to Discord; monitor the journal.
4. Rollback anytime: `WEEKLY_AI_ENGINE=claude`.

---

## 12. Open Items / Out of Scope

**Open implementation items:**
- Raise/confirm `AGY_TIMEOUT_SECONDS` budget for the nested Codex+Claude path (observed ≈ 5 min).
- Decide whether the Claude research agent runs via `AGY_CMD` flags exactly (`--add-dir`, `--print-timeout`) or the leaner `--print --dangerously-skip-permissions` used in verification.
- Codex/Claude auth pre-flight exact commands + the fallback alert copy.
- Whether to merge Claude's research into `briefing.json` as a `news` source (deterministic `[briefing:news.*]` refs) vs. pass-through `news_citations` (current verified approach).

**Out of scope (Phase 2+):** paid data feeds; a web-search MCP for Codex (would remove the Claude dependency but needs a keyless server); multi-instrument; override-journal → engine recalibration loop.

---

## 13. As-Built (implemented & verified 2026-06-07)

Implemented in `scripts/run_weekly_orchestration.sh` + `tests/test_codex_orchestration.py`; **134 tests pass** (15 pre-existing e2e golden failures are unrelated — missing `tests/fixtures/weeks/`). Deltas the real runs forced vs. §1–12:

- **`RESEARCH_CMD` (default `claude`) is a *separate* var from `AGY_CMD`.** Real run found `AGY_CMD`/`agy` is the *Antigravity* CLI (rejects `--print-timeout` when pointed at plain `claude`) and Codex's `web_search` is non-functional. The research agent must be `claude` specifically (verified web search). `AGY_CMD` remains the fallback engine binary.
- **Engine selector value is `codex_orchestrated`** (not `codex`), scoped to **v2 mode only**; v1 always uses the Claude path. Default is `codex_orchestrated`.
- **Codex sandbox = `--dangerously-bypass-approvals-and-sandbox` + `approval_policy=never` + `-o` capture** (Codex writes *no* files; Bash splits the final message). Confirmed: `-s workspace-write` + Codex file-write hangs.
- **Added `export PYTHONPATH="$WORK_ROOT…"`** to the script (mirrors `run_canary.sh`) — launchd sets no `PYTHONPATH`, and without it the briefing's `import src` fails → v2 silently degrades to v1 (so Codex never runs). Pre-existing latent gap that gated this feature.
- **Pre-flight `codex login status`** inside `run_codex_orchestrated`; failure (expired subscription) is an operational failure → Claude fallback.
- **Tests:** happy path, codex→claude fallback (operational + auth), graceful no-override, dry-run trigger — all via the real script with mock CLIs + a local webhook server.

**Verified end-to-end (real CLIs, week-end 2026-06-05):** the production script ran `codex_orchestrated` → Codex dispatched Claude → **4 PIT-valid news citations** (all ≤ week-end) → audit ACCEPTED → **posted to Discord** (`run_status.success=true`).

**Remaining (deferred):** raise launchd `AGY_TIMEOUT_SECONDS` to ~900; optional `engine` field in journal/`run_status`; reconcile whether the Claude *fallback* engine (via `run_with_timeout`'s `--print-timeout`) should use claude-compatible flags if `AGY_CMD` is ever pointed at plain `claude`; commit the `tests/fixtures/weeks/` golden fixtures (separate pre-existing debt).
