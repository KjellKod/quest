# Quest Orchestration

A quest is a structured workflow for completing a non-trivial task using coordinated AI agents with human approval gates.

## Quick Reference

- **Allowlist:** `.ai/allowlist.json` (edit to control permissions)
- **Run state:** `.quest/<quest_id>/` (ephemeral, gitignored)
- **Skill:** `.skills/quest/SKILL.md`

## Usage

Use the `/quest` command in Claude Code:

```
# New quest — describe what you want
/quest "Add a loading skeleton to the candidate list"

# Point to a spec, PRD, or RFC
/quest "implement docs/specs/feature-x.md"

# Continue an existing quest (auto-detects next phase)
/quest feature-x_2026-02-02__1831

# Continue with instruction
/quest feature-x_2026-02-02__1831 "now review the code"

# Utility
/quest status
/quest allowlist
```

Quest IDs default to `<slug>_YYYY-MM-DD__HHMM`. Repositories may opt into date-first IDs (`YYYY-MM-DD_HHMM__<slug>`) with `quest_id_format` in `.ai/allowlist.json`; resume accepts both formats.

The Quest Agent interprets your intent, matches brief references, and routes to the right phase. If unclear, it asks you — reply in plain English.

**Input quality matters.** Your quest input is the spec. A rough idea works (Quest asks clarifying questions), but providing intent, constraints, and acceptance criteria upfront produces tighter plans with fewer iterations. See the README for examples at each level.

## Roles

Role models and per-role `effort` come from `.ai/allowlist.json` at startup and the saved `.quest/<id>/orchestration.json` thereafter. Active Claude/Codex roles require an effort pin; Gemini roles omit it. Old saved quests without the map, or with the retired saved `codex_reasoning_effort` scalar, stop before dispatch: explicitly reconfigure saved settings or start a new quest. The allowlist scalar remains a standalone `/gpt` default only. The canonical dispatch matrix in `.skills/quest/delegation/workflow.md` selects the runtime and transport; role names do not imply a fixed model.

The [model routing guide](../docs/guides/model-routing.md) covers the shipped matrix, model and effort checks, and what runners can verify. Resume uses the saved choices. Rejected pins and observed background pin mismatches block dispatch or continuation until explicitly resolved.

| Role | Instructions | Purpose |
|------|--------------|---------|
| Quest Agent | `.skills/quest/SKILL.md` | Orchestration and gating in the active session |
| Planner | `.skills/quest/agents/planner.md` | Write and refine plan artifacts |
| Plan Reviewer A / B | `.skills/quest/agents/plan-reviewer.md` | Independently review plans |
| Arbiter | `.skills/quest/agents/arbiter.md` | Synthesize reviews, approve or iterate |
| Builder | `.skills/quest/agents/builder.md` | Implement changes |
| Code Reviewer A / B | `.skills/quest/agents/code-reviewer.md` | Independently review code |
| Review Arbiter | `.skills/quest/agents/review-arbiter.md` | Adjudicate code-review findings |
| Fixer | `.skills/quest/agents/fixer.md` | Fix review issues |

## Plan Phase Flow

```
Full    Planner -> Reviewers A and B -> Arbiter -> presentation or revision
Solo    Planner -> Reviewer A                   -> presentation or revision
```

In Full mode the Arbiter filters out minor suggestions and sends the Planner synthesized feedback. In Solo, Reviewer A sends revisions directly to the Planner. Both modes require Build approval after presentation.

Max iterations controlled by `gates.max_plan_iterations` in allowlist.

After plan approval, Quest presents a concise executive summary before build starts. You can ask for a phase-by-phase walkthrough, proceed directly, or sharpen the plan. Sharpening is an adversarial Q&A pass: Quest challenges assumptions and tradeoffs one question at a time, records what is settled, and either proceeds or sends concrete revisions back into planning. This improves the plan and also gives the orchestrator a more exact understanding of what will be built before implementation begins.

### One Build decision for one reviewed plan

Older Solo approvals addressed to the Arbiter still work.

Build checks the approved round's review inputs on every dispatch. The builder addresses outstanding items from the plan backlog and verdict (Solo uses Reviewer A's review). Code reviewers check the dispositions in the builder notes. Older approvals without a binding use identifiable current inputs when available and disclose any gap.

The summary and builder use the same fixed plan copy. Quest records its digest, iteration, answer, source and time. Choosing Build approves that copy once; no second confirmation follows. A bare yes in the first presentation menu selects walkthrough. Finishing walkthrough or Sharpen is not consent. A refusal or unclear reply survives resume and blocks automatic Build until explicit approval.

The state transition and every builder dispatch check the approved copy and live plan. Changed content returns to planning and review, then requires explicit approval. Older runs paused before Build without recorded approval show the summary and ask once. Completed implementation is preserved. Owner-authorized automation applies only when no refusal, unresolved reply or reconfirmation requirement exists.

Use one orchestrator per quest and stop the existing builder before replanning. Dispatch checks verify approval at that moment; they do not serialize a simultaneous refusal or replan against process launch, or cancel a builder already running. Overlapping controllers are unsupported. Resume parked sessions through their existing recovery flow rather than launching another builder.

### Human-requested replanning before Build

Walkthrough changes, Sharpen revisions, Build-gate rejection, and resumed plan-change instructions use one validated contract. With `N` equal to current `state.json.plan_iteration`:

```bash
python3 scripts/quest_plan_iteration.py snapshot --quest-dir .quest/<id> --iteration <N>
python3 scripts/quest_state.py --quest-dir .quest/<id> --record-user-replan-feedback --source <walkthrough|sharpen|build_gate|resume_instruction> --feedback-file <prepared-input-file> --expect-phase <current>
python3 scripts/quest_state.py --quest-dir .quest/<id> --transition plan --status in_progress --expect-phase <current>
```

The transition leaves the counter at `N`. Before routing or preparing Planner, including on resume, read `user_replan.requested_plan_iteration` from the planning request. Only if the counter still equals its source iteration, run `python3 scripts/quest_state.py --quest-dir .quest/<id> --plan-iteration <N+1>` with the recorded target. If already there or later, keep the current iteration.

`<current>` may be `plan`, `plan_reviewed`, `presenting`, `presentation_complete`, or `building` when dispatch is still pending. Use `resume_instruction` for the last case. Completed builder work continues to review and is not reset. The helper records current non-empty feedback before transition, invalidates prior approval, and binds the request to iteration `N+1`. Do not write canonical `user_feedback.md`, hand-edit state, or use `--phase`. The normal review, arbitration in workflow mode, presentation, and human approval gates run again. Solo mode does not require workflow-only Arbiter artifacts.

## Full Flow

```
Intake -> Plan -> [Dual Review + Arbiter Loop] -> [Gate] -> Implement -> Code Review -> [Fix Loop] -> [Gate] -> Done
```

Codex runtime policy for Quest:
- Codex roles run non-interactive (`no questions`, `no needs_human`).
- If a Codex role cannot proceed safely, it returns `blocked` with a concrete reason. Apply the dispatch workflow's Codex failure policy; changing provider, model or effort requires an explicit user choice.
- Human Q&A is used only when the Claude path returns `needs_human`.

Codex-led Quest note:
- In a Codex-orchestrated session, Claude-designated roles run through `scripts/quest_claude_runner.py` as the orchestration entrypoint, with two transports underneath, selected by config + preflight (never by agent prose):

  | Transport | Script | Mechanism | When |
  |---|---|---|---|
  | background-agent (default via `auto`) | `scripts/quest_claude_bg_run.py` | `claude --bg` daemon-hosted session | preflight bg probe succeeded |
  | bridge (explicit) | `scripts/quest_claude_bridge.py` | `claude --print`, potentially API-metered | explicit user/config opt-in, including CI or daemonless contexts |

  Billing depends on the credentials and account used by the CLI. See [Claude authentication](https://code.claude.com/docs/en/authentication).

- `.ai/allowlist.json` `claude_role_transport` (`auto` | `background-agent` | `bridge`) is copied into `.quest/<id>/orchestration.json`; preflight records `claude_transport_resolved` there and keeps `claude_transport_downgraded: false` as a compatibility field. New `auto` runs stop for a user decision when bg fails; bridge is used only when explicitly selected/configured.
- Claude-designated roles use the Quest Claude runner under either orchestrator, with saved model/effort and the existing role persona. Background setup must pass preflight; native tasks are not a fallback.
- The preferred helpers for Codex-led Claude slots are `scripts/quest_claude_probe.py --transport <t>` for transport preflight and `scripts/quest_claude_runner.py --transport <t>` for real role execution; the runner uses `bypassPermissions`, adds explicit repo/quest access via `--add-dir`, polls `handoff.json`, and updates `context_health.log` with the `transport=` field (the quest end summary and celebration report it).
- The workflow probes transport availability once per session, sweeps orphaned `quest-<id>-*` background sessions at start/resume (`scripts/quest_claude_bg_run.py --sweep`), routes Claude-designated slots by selected model/runtime, and logs runner-invoked Claude roles as `runtime=claude`.
- Transport failures are explicit: timeout retries once, CLI/auth/daemon failures block immediately with remediation (see `docs/guides/quest_setup.md`), and malformed output/missing handoff retries once before text fallback or blocking.

## Artifact Preparation and Runtime Fallbacks

### Reviewing work across repositories

Quest records the starting commit and fingerprints of existing edits before changing each Git workspace. Each round uses one patch and one labeled file list for reviewers, arbiter and fixer. This includes committed, staged, unstaged and new files. For workspaces captured before editing, unchanged local edits stay out and overlapping edits are flagged. Recovering only a starting commit on resume cannot identify which local edits were already present. Quest checks those paths before sharing them.

Quest investigates unclear changes first. If it still cannot tell which files belong, it asks once about those paths and waits before sharing them, even with automatic Build approval. Ordinary directories use the plan, notes and source files. Older quests may need help identifying the starting commit.

### Workspace-Local Quest Paths

All Quest-owned artifacts default to `<repo>/.quest/<quest_id>/...`. This keeps artifacts within the workspace root for all runtimes, avoiding sandbox write-boundary issues.

Use `default_quest_dir(workspace_root, quest_id)` from `quest_runtime.artifacts` to resolve the canonical path.

### Artifact Preparation Invariant

Before each role invocation, the orchestrator prepares that role's expected artifact files:
1. Resolve paths via `expected_artifacts_for_role(quest_dir, phase, agent)`
2. Create directories and truncate files via `prepare_artifact_files(paths, quest_dir=quest_dir, role=agent)`
3. Instruct the agent to overwrite the prepared files directly (no shell redirection or heredocs)

Planner preparation verifies the sealed immediate predecessor before truncating canonical plan outputs. Completed iterations are immutable under `.quest/<id>/history/plan/iteration-NNNN/`. Canonical `phase_01_plan/` always remains the current working set, and history is audit-only.

This is runtime-neutral — the same preparation runs whether the orchestrator is Claude or Codex.

Full and fast reviewers follow the findings schema in `.skills/quest/agents/code-reviewer.md`. The orchestrator validates each slot, even when the agent lacks shell access. On a findings-only retry, the same reviewer repairs the JSON using the original written review.

Before the fix limit, Quest defers low and informational findings without starting another fix round. The summary separates minor findings supported by evidence from unconfirmed ones. Material correctness, security and data-loss risks require at least medium severity even when uncertain. Completion checks the current findings and decisions together, including after resume. Older saved decisions stay in effect. If evidence is incomplete or inconsistent, Quest pauses for recovery.

For invalid plan Arbiter findings, `--artifact-subset findings-only` prepares only `review_findings.retry.json.next` and `handoff_arbiter.retry.json`. If validation passes, atomically replace only `review_findings.json.next` with `review_findings.retry.json.next`. Keep the verdict and original `handoff_arbiter.json` byte-identical. The original handoff stays authoritative because it already points to the findings path. Retain `handoff_arbiter.retry.json` as execution evidence. If validation fails, preserve all three original files.

### Fallback Ladder

When a role invocation fails (missing/unparsable handoff), Quest uses a three-tier retry strategy:

- **Tier A — Normal run:** Configured runtime/model, normal permissions, with artifact preparation.
- **Tier B, permission retry.** For runner-invoked Claude `write_boundary` or `permission` failures, add the required artifact directory via `--add-dir` and keep the saved pins. Codex follows its own runtime failure policy.
- **Tier C, role-specific handling.** The [dispatch workflow](../.skills/quest/delegation/workflow.md#runtime-and-entrypoint-selection-run-once-per-session) defines eligible same-runtime retries and explicit blocks. A model rejection or observed background pin mismatch is terminal for the attempt. Any model, effort, runtime, transport or billing change requires an explicit choice.

`danger-full-access` is never set automatically. Escalation is explicit and exceptional.

### Failure Classification

`classify_failure_kind` in `quest_runtime.claude_runner` routes failures:
- `timeout` — process timed out
- `invocation` — CLI/auth/environment error
- `write_boundary` — artifacts missing/empty AND paths are out-of-workspace
- `permission` — stderr contains permission-denied signals
- `model` — reasoning/compliance failure (default)

## Allowlist

The Creator controls quest permissions via `.ai/allowlist.json`:
- `auto_approve_phases` — which phases need human approval
- `models` — default role model map (`planner`, `plan-reviewer-a`, `plan-reviewer-b`, `builder`, `code-reviewer-a`, `code-reviewer-b`, `arbiter`, `fixer`)
- `review_mode` — `auto` (default), `fast`, or `full` for Codex reviews
- `fast_review_thresholds` — file/LOC thresholds for auto fast mode

- `role_permissions` — per-role file and bash access
- `gates` — commit/push/delete always require approval by default

Edit the file directly. Changes take effect on next quest run.

## Setup

See `docs/guides/quest_setup.md` for setup instructions when porting to a new repository.
