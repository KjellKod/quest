## Procedure

When starting, say: "Now I understand the Quest." Then proceed directly with the steps below.

Follow these steps in order. After each step that modifies state, update `.quest/<id>/state.json`.

**State update helper:** Use `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition <phase> ... --expect-phase <current>` for state mutations instead of hand-editing `state.json`. The `--transition` flag validates the transition against `quest_validate-quest-state.sh` before writing. If validation fails, state.json is not modified. `--expect-phase` is required for every transition. Use `--phase` only to retain the current phase during a non-transition update, for example setting status without changing phase. Validation runs outside the lock, then the final read, expected-phase check, mutation, and atomic replacement happen under the persistent sibling `state.json.lock`.

**Path rules for every example and role prompt.** Expand `scripts/quest_*` and `.skills/` to absolute paths under the starting installation. Expand `.quest/<id>` under the original owner. Only that owner's allowlist controls the gates. Never inherit another installation's automatic approval. Pass the absolute installed role file, quest directory and source workspace to native Codex subagents too. Use the same orchestration across all in-scope repositories.

### Defaults (Opinionated)

Quest is opinionated: default to **thorough**, but be **progressive** and avoid wasted repo exploration.

- **Intake before exploration:** Do not start repo exploration until the quest brief is stable (Step 1 complete), unless the user explicitly asks you to “just run with it”.
- **Progressive exploration:** Start from the context digest + allowlist + plan. Only deep-dive into the repo when the plan/implementation needs it.
- **Timebox structure discovery:** Avoid full repo inventories. Do a quick top-level scan + targeted `rg` searches instead of browsing directory-by-directory.
- **If the user wants speed:** Offer to proceed with minimal questions + explicit assumptions (fast intake).

<!-- Heading text below drives four anchor references in this file (#ui-work-propagation-cross-cutting--applies-to-every-phase). If you rename, update the cross-references too. -->

### UI Work Propagation (cross-cutting — applies to every phase)

When the brief's router classification has `ui_work: true`, the dispatched agent auto-loads `.skills/ux-context/SKILL.md` (planner / builder / fixer) or `.skills/ux-review/SKILL.md` (plan-reviewer / code-reviewer). **The orchestrator does not inject UX skills; the agent role files enforce this directly from the brief.** The orchestrator's only job is to preserve the full router JSON in `.quest/<id>/quest_brief.md` so each agent can read it.

When `ui_work_evidence` is non-empty, the named files are the primary surface for planning and review. When empty, the planner uses the inference table at `.skills/ux-context/resources/ux-guidebook.md §4.9`; reviewers run the UX pass against the full diff.

Phase-specific notes (just pointers — the propagation rule itself does not vary):
- Plan phase: plan-reviewer embeds UX findings inline in markdown using `[N]` format; arbiter synthesizes findings from the markdown.
- Code review phase: code-reviewer writes canonical findings JSON with `kind: "ux"` and `principle_id`.
- Fix phase: fixer cites `ux-guidebook§<n>` in commit messages for UX-resolved findings.

### Runtime And Entrypoint Selection (Run Once Per Session)

Quest dispatch separates **runtime** from **entrypoint**:
- `runtime` is the backend family **derived from** the role's `models.<role>` model ID in `.quest/<id>/orchestration.json`: `claude` / `claude-*` IDs select the Claude runtime; `gemini` / `gemini-*` IDs select the Antigravity runtime; every other model ID selects the Codex runtime. `models.*` stores model IDs, not runtime names — `runtime_for_model()` in `scripts/quest_runtime/orchestration.py` is the canonical mapping.
- `entrypoint` is how the current orchestrator invokes that runtime.
- The selected model/runtime value chooses the backend family only; it does not choose the transport or tool entrypoint.

| Orchestrator | Selected role runtime | Entrypoint | Rule |
|--------------|-----------------------|------------|------|
| Codex-led | Codex | local Codex subagent (the `spawn_agent` tool family — versioned namespace such as `multi_agent_v2` varies by Codex CLI release — or repo-supported equivalent) | Use the saved model and Codex effort according to the explicit-selection contract below. Do not use Codex MCP. |
| Either orchestrator | Claude | `python3 scripts/quest_claude_runner.py` when `claude_transport_available` is true | The runner owns the transport underneath: background-agent (`scripts/quest_claude_bg_run.py`, `claude --bg`) when preflight proved it, or the bridge (`scripts/quest_claude_bridge.py`, `claude --print`) only when bridge was explicitly configured/selected. The role runner reads `models.<role>` and `effort.<role>` directly from saved `orchestration.json`. Pass `--transport <claude_transport_resolved from orchestration.json>`. Optional `--model` must match the saved value. The exact `claude` model sentinel means use the Claude CLI/account default and must not be sent to the CLI as `--model claude`; concrete configured model strings pass through unchanged. Block with transport guidance if unavailable and no explicit Codex fallback exists. |
| Claude-led | Codex | `python3 <installation-root>/scripts/quest_codex_runner.py role` when `codex_available` is true | The runner launches installed `codex exec`, reads saved model, effort and auth, and validates current-attempt artifacts. |
| Either orchestrator | Antigravity | `python3 scripts/quest_antigravity_runner.py` when `antigravity_available` is true | Selected by Gemini-family model IDs. Antigravity is never an orchestrator, only ever a dispatched runtime, so one runner serves both session types — there is no MCP path and no transport choice. Pass `--model <models.<role> from .quest/<id>/orchestration.json>`; the exact `gemini` sentinel means use the agy default model and must not be sent to the CLI as `--model gemini`. **Always pass `--add-dir` covering the quest directory** — see the Antigravity containment rule below. Block with the preflight `warning` lines if unavailable. |

**Explicit model and effort selection:** Before every Codex role dispatch, read `models.<role>` and validate the required saved pin with `effort_for_role(saved, role)` from `quest_runtime.orchestration`; a missing or invalid pin blocks dispatch. Do not substitute defaults from this skill, the GPT skill, or the current allowlist. For local subagents, pass the exact saved `model` and `reasoning_effort` through the tool's exposed controls. This repository configuration authorizes explicit selection. When the tool requires a fresh or bounded context fork for overrides, use that mode and include the role instructions and artifact paths in the prompt. If the controls are unavailable, inherit only after verifying the parent matches both saved model and effort; otherwise stop and report the mismatch. Never substitute MCP or nested `codex exec` for Codex-led dispatch.

For Claude-led Codex calls, use the installed runner's `role` mode. It reads `models.<role>`, `effort.<role>` and `codex_auth_mode` (legacy default `cached`) from the saved orchestration file. Do not pass model, effort or auth overrides in role mode. Unsupported settings block dispatch. Log requested settings separately from effective settings; effective values require runtime metadata, otherwise record `unknown`.

Before native dispatch, check the saved model and effort against `list_agent_models` if exposed by the host. Recheck on a different resume host. A missing model or unadvertised effort blocks before spawn. Report the role, requested pair and available choices. If no catalog is exposed, use the explicit-selection contract above and surface any spawn rejection as a blocked role without retrying with a different pin. Record requested values separately from any confirmed host metadata.

**Orchestration violation:** A Codex-led attempt to dispatch another Codex role through MCP or nested `codex exec` is an entrypoint violation. Use local Codex subagents with the saved model and effort. Missing native controls or mismatched parent settings block, with no CLI/MCP substitution or saved-setting rewrite.

**Claude-led runner invocation:** Resolve the installation root, target workspace and artifact root independently. Write the role prompt to a file using the host's file-writing tool, then invoke:

```bash
python3 "<installation-root>/scripts/quest_codex_runner.py" role \
  --cwd "<target-workspace>" --quest-dir "<absolute-quest-directory>" \
  --phase "<plan|plan_review|build|code_review|fix>" --agent "<role>" --iter <iteration> \
  --prompt-file "<absolute-prompt-file>" --sandbox workspace-write \
  --timeout 1800 --output-dir "<absolute-run-output-directory>"
```

Use the phase accepted by the role artifact contract. The runner forwards prompts on stdin using argument arrays, adds external artifact roots explicitly, and prepares each attempt's canonical role outputs itself. Do not prepare the same outputs a second time in the orchestrator. For a findings-only arbiter repair, pass `--artifact-subset findings-only` and preserve the existing retry-path validation/publication procedure. Intentional non-Git work requires `--allow-non-git`; never initialize Git or change cwd as a workaround. Do not broaden sandbox access automatically.

Normal role deadline is 1800 seconds. Silence alone is not failure. Wait for process completion and clean teardown before checking results or retrying; a newly visible handoff alone does not finish the role.

For resumed quests, read `claude_role_transport` from saved `orchestration.json` before any Claude transport probe or cache reuse. Run the probe with `QUEST_CLAUDE_ROLE_TRANSPORT=<saved claude_role_transport>` so the current allowlist cannot replace a saved explicit choice. Reuse a cached result only for that same policy. Preserve the saved policy; refresh only its resolved result after a successful probe. New quests use the explicitly selected startup policy.

If the preflight result was already cached by SKILL.md Step 2b, use the cached values. Otherwise, probe now:

**Claude-led sessions:**
1. Run the installed `scripts/quest_preflight.sh --orchestrator claude --codex-auth <saved-mode>` and parse the JSON output. On resume use saved `codex_auth_mode`, defaulting missing legacy settings to `cached`; at startup reuse the mode resolved in SKILL.md Step 2b.
2. Cache the `available` field as `codex_available` (boolean) for the rest of the session.
3. If `codex_available` is false and the per-Quest orchestration still assigns an active role to Codex:
   - Pause startup and surface the preflight `warning` lines. Do not remap roles automatically.
   - Ask the human to choose one route: fix the Codex setup and rerun preflight successfully, explicitly continue Claude-only for this Quest, or cancel.
   - Only an explicit `continue Claude-only` choice may remap Codex-designated roles to Claude. A failed fix attempt returns to the same decision point.
   - If SKILL.md Step 2b already recorded that explicit single-model choice and remapped every active role to Claude before writing `orchestration.json`, reuse that decision and do not prompt again.

**Codex-led sessions:**
1. `codex_available` is always true (Codex is the active runtime — no MCP needed).
2. Run `scripts/quest_preflight.sh --orchestrator codex` and parse the JSON output.
3. Cache the `available` field as `claude_transport_available` (boolean) and the `transport` field (`background-agent` or `bridge`) for the rest of the session. (`claude_transport_available` is the same session boolean the runtime helper still names `claude_bridge_available`.) Record `transport` as `claude_transport_resolved` in `.quest/<id>/orchestration.json`; keep `claude_transport_downgraded: false` as a compatibility field for existing consumers.
4. If the JSON includes `runtime_requirement: "host_context"`, Claude transport probing and Claude-designated role execution must run in the same host-visible context that can see Claude CLI auth. A sandbox-local probe result is not authoritative by itself.
5. If `claude_transport_available` is false: pause and surface the preflight `warning` lines. In Codex-led `auto`, do not silently switch to bridge; ask the user to fix bg and retry, explicitly choose the API-metered bridge for this run, continue single-model, or cancel.
6. If an older in-flight artifact has `transport_downgraded: true`, surface the preflight `warning` lines to the user once. New `auto` runs block instead of downgrading.
7. Codex runtime roles use local Codex subagents. Do not probe, call, configure, or retry Codex MCP for Codex-led Codex roles.

**Claude-backed roles in Claude-led sessions:** If an active saved role uses Claude, run `QUEST_CLAUDE_ROLE_TRANSPORT=<saved claude_role_transport> scripts/quest_preflight.sh --probe claude` and cache `available` as `claude_transport_available`. Save the resolved transport fields as above. A native Claude parent does not establish background readiness. Follow the same transport remediation and parked-session rules below; do not use a native task fallback.

**Antigravity-backed roles (applies to both session types):**
1. If no active role carries a Gemini-family model ID, skip this probe entirely — it costs a real model call.
2. Run `scripts/quest_preflight.sh --probe antigravity` and parse the JSON output.
3. Cache the `available` field as `antigravity_available` (boolean) for the rest of the session. The probe is cache-first with a TTL, so repeat runs are near-instant; a cached success is valid only for the same `probe_model`.
4. If `antigravity_available` is false while an active role still carries a Gemini-family model ID: pause startup and surface the preflight `warning` lines. Do not remap roles automatically. Ask the human to fix the agy setup and rerun preflight, explicitly reassign those roles to another runtime, or cancel.

**This rule is global.** Individual steps name the target runtime and artifact contract; the orchestrator chooses the entrypoint from the matrix above. Role labels, model names, and runtime names are not tool names.

**Codex probe boundary:** Claude-led Codex readiness checks the installed helper, CLI exec capabilities and selected credentials. It makes no model call (`inference_verified: false`), and MCP registration contributes nothing to availability. A new explicit auth selection requires a new probe and saved setting before dispatch. Codex-led roles use native subagents.

### Antigravity Containment Rule (Applies to every Gemini-designated role dispatch)

`--add-dir` is the **only** write boundary the Antigravity CLI enforces: `--mode plan` is posture, not permission (never describe it as read-only), and an out-of-scope write is not refused but silently redirected to agy's own scratch directory while still reporting `status: SUCCESS`. The measured behaviour behind both claims lives in the `scripts/quest_runtime/antigravity_runner.py` module docstring and `READ_ONLY_ROLES` comment — that is the canonical copy.

Therefore, every dispatch **must** pass `--add-dir` values that cover the quest directory. `scripts/quest_antigravity_runner.py` refuses to dispatch and returns `invocation_error` when `--add-dir` is absent or does not cover the handoff directory — that refusal is a scoping bug in the dispatch, not a model failure, and must be fixed by correcting the `--add-dir` values rather than retried.

**Context expectations differ from the other runtimes.** `agy` ingests workspace context on its own, so a Gemini-designated role does not start from only the artifacts the orchestrator handed it. The Context Retention Rule still governs what the *orchestrator* retains; it cannot constrain what this runtime reads.

### Claude Transport Probe And Runtime Dispatch (Both Orchestrators)

All Claude-designated roles use the Quest runner under either orchestrator. Native Claude tasks are not a fallback. Two explicit transports share the artifact/handoff contract:

- **background-agent (preferred)** uses `scripts/quest_claude_bg_run.py` to start a daemon-hosted `claude --bg` session. Sign in with `claude login` for subscription use and accept bypass mode interactively once. See `docs/guides/quest_setup.md`.
- **bridge (explicit opt-in)** uses `scripts/quest_claude_bridge.py` to run `claude --print` without the daemon. It can be API-metered depending on credentials.

The transport is chosen by config + probe, never by orchestration prose: `.ai/allowlist.json` `claude_role_transport` (`auto` default | `background-agent` forced | `bridge` explicit) drives `scripts/quest_preflight.sh`, and the resolved value lands in `.quest/<id>/orchestration.json` (`claude_transport_resolved`; `claude_transport_downgraded` is retained as a false compatibility field).

Before the first Claude-designated role invocation under either orchestrator, the orchestrator MUST probe transport availability:

1. **Orphan sweep:** run `python3 scripts/quest_claude_bg_run.py --sweep quest-<id>-` and `python3 scripts/quest_claude_bg_run.py --sweep quest-bg-probe-` (quest start and resume) to stop background sessions or probe sessions a crashed earlier run may have leaked. **Parked-session exception:** when `state.json` carries `parked_bg_session`, a deliberately parked needs_human session matches the `quest-<id>-` prefix and this sweep would kill it — run the Step 0 §2a parked relay FIRST and defer the `quest-<id>-` sweep until that relay resolves (the `quest-bg-probe-` sweep is always safe).
2. Run `scripts/quest_preflight.sh --probe claude` in a host-visible context and parse the JSON. It probes the configured transport (for `auto`: background-agent via `python3 scripts/quest_claude_probe.py --model claude --transport background-agent` unless a concrete probe model is explicitly configured; bridge is probed only when explicitly selected/configured). Probes are the source of truth: each writes a tiny artifact plus `probe_handoff.json` under `.quest/<id>/logs/bg_probe/` or `.quest/<id>/logs/bridge_probe/`.
3. Successful host probes are retained in `.quest/cache/claude_bg_codex.json` (background-agent) and `.quest/cache/claude_bridge_codex.json` (bridge). A fresh sandboxed session may reuse a cache while the TTL is valid, but Claude roles still need the same host-visible execution path.
4. Cache `available` as `claude_transport_available` and `transport` as the session transport; record both transport fields in `orchestration.json` (step 3 of the Codex-led preflight rules above).
5. If `claude_transport_available` is false:
   - Log: `"Claude background-agent transport unavailable in this session — waiting for user decision before using bridge or changing role runtimes."`
   - Tell the user: `Background running of Claude failed. Run claude --dangerously-skip-permissions once, accept the prompt, exit Claude, then return here and I will retry the background-agent probe. To use the API-metered bridge instead, explicitly choose bridge for this run.`
   - Do not keep retrying the probe for later Claude roles.
6. If `claude_transport_available` is true:
   - Claude-designated roles may be invoked through the transport with the canonical role artifact paths and handoff contract.
   - **Claude role execution path:** use the canonical Claude role invocation below instead of calling a transport script directly, and run that helper in the same host-visible context used for the successful probe/cache refresh. The helper sets `--permission-mode bypassPermissions` by default, adds explicit repo/quest filesystem access via `--add-dir`, polls `handoff.json`, echoes the transport in its JSON envelope, and appends the `context_health.log` line for `runtime=claude` with the `transport=` field.
   - A forced `background-agent` transport that cannot dispatch fails loudly (`invocation_error`) — it never silently bridges.

The role envelope reports `requested_model` and `requested_effort` from saved orchestration. The background runner reports client-recorded model and effort from current main-session assistant records when available. Missing or ambiguous attribution is `null`. The bridge returns text with both effective fields `null`. A successful transport probe establishes readiness for its probe configuration.

**Global runtime-selection rule:** the workflow chooses execution path by selected runtime plus orchestrator, not by role label alone. For every role, read the `models.<role>` model ID from `.quest/<id>/orchestration.json`, derive `runtime` from it (`runtime_for_model()` mapping above), then resolve `entrypoint` from the matrix above before invoking the role.

**Role instructions and tools:** The runner loads the existing `.claude/agents/<role>.md` persona using Claude's `--agent` flag. Reviewer A/B share their reviewer persona but retain distinct saved settings and artifact paths. The wrapper preserves its native tool list and canonical `.skills/quest/agents/` instructions. Installation-root context is appended for outside-in execution. The allowlist file/write rules remain agent instructions: the shipped enforcement hook is not registered. Neither `--add-dir` nor bypass mode is a role write boundary.

For each Claude role, save the phase prompt to a file and invoke:

```bash
python3 <installation-root>/scripts/quest_claude_runner.py \
  --cwd <source-workspace> --quest-dir <absolute-quest-dir> \
  --phase <phase> --agent <canonical-role> --iter <iteration> \
  --prompt-file <absolute-prompt-file> --handoff-file <absolute-handoff-file> \
  --transport <claude_transport_resolved>
```

The runner rejects missing/invalid saved effort or a conflicting `--model` before dispatch. Do not call the transport scripts directly for Quest roles or rewrite saved settings to bypass errors.

### Quest Mode Check

On entry, read `quest_mode` from `.quest/<id>/state.json`. Default to `"workflow"` if missing.

Quest mode determines agent dispatch and iteration limits:

| Aspect              | workflow (default) | solo              |
|---------------------|-------------------|-------------------|
| Plan reviewers      | Dual (A + B)      | Single (A only)   |
| Plan arbiter        | Yes               | No — Reviewer A's verdict is used directly |
| Code reviewers      | Dual (A + B)      | Single (A only)   |
| Code-review arbiter | Yes               | No — single reviewer, nothing to adjudicate |
| Max fix iterations  | From allowlist gates (default 3) | min(solo.max_fix_iterations, allowlist gates) |

**Plan review routing:** Require a complete handoff for the current iteration and replan generation before using a verdict. In Solo, Reviewer A sends approval to `builder` and revision to `planner`. Treat legacy `arbiter` as Solo approval. In workflow mode both reviewers must return `arbiter`. Stop on any other route. Approval here always goes through presentation and Build consent.

### Hard Phase Gate (No Pre-Build Source Edits)

Before Step 4 (Build Phase), the orchestrator and all agents MUST NOT edit source/product files.

- In phases `plan`, `plan_reviewed`, `presenting`, and `presentation_complete`, writes are limited to quest artifacts under `.quest/**` only.
- Any implementation request received before Build must be captured as plan feedback (`.quest/<id>/phase_01_plan/user_feedback.md`) and deferred to Step 4.
- If any pre-Build action would modify non-`.quest/**` files, STOP and ask the user whether to proceed to Build first.

### Context Retention Rule

After every role invocation (`python3 scripts/quest_claude_runner.py`, local Codex subagent, or Claude-led Codex runner), the orchestrator retains ONLY:
1. The **artifact path(s)** from the ARTIFACTS line of the handoff
2. The **one-line SUMMARY** from the SUMMARY line of the handoff
3. The **STATUS** and **NEXT** values for routing decisions

Everything else from the subagent response (plan text, review content, build output, fix details) is not carried forward in the orchestrator's working context. The orchestrator does not retain, summarize, or re-process subagent output beyond these handoff fields.

**Primary mechanism:** The orchestrator reads the agent's `handoff.json` file (see Handoff File Polling) to obtain status, artifacts, next, and summary. The full agent response body is discarded immediately. If `handoff.json` is unavailable or cannot be parsed as valid JSON, fall back to parsing the text `---HANDOFF---` block from the response.

**Bounded exceptions** (content is used immediately and not carried forward):
1. **Step 3.5 (Interactive Plan Presentation):** The orchestrator loads plan content for human interaction. This is bounded and deliberate.
2. **Q&A loop (`needs_human`):** The orchestrator extracts questions from the subagent response text (before `---HANDOFF---`) to present to the user. The question text is used for the human exchange and not retained after re-invocation.
3. **Artifact recovery:** If an expected artifact file (e.g., `plan.md`) is not written by a subagent, the orchestrator extracts it from the response and writes it to disk. The response content is discarded immediately after writing.

**Why this works:** Every subagent reads files itself. The orchestrator's job is routing and state management, not content relay.

### Handoff File Polling

After any subagent completes, the orchestrator reads the agent's `handoff.json` file for routing decisions instead of parsing the full response.

**Pattern:**
1. Wait for the role invocation to complete (Task completion, Claude runner completion, subagent completion, or Codex runner completion)
   - For Claude roles, check the runner envelope before interpreting handoff files. Route `pin_mismatch`, `model_rejected` or `status: effort_rejected` to the terminal handling below, including when a handoff is present.
2. Read the expected `handoff.json` file (tiny JSON, ~200 bytes)
3. Use its `status`, `next`, `summary`, and `artifacts` fields for routing and user display
4. Discard the full agent response -- do not retain, summarize, or process it
5. **Artifact preparation (before every role invocation):**
   Before invoking a native role, the orchestrator MUST (runner role mode owns these same steps for each of its attempts):
   1. Resolve artifact paths: `expected_artifacts_for_role(quest_dir, phase, agent)`. For a findings-only repair, include `artifact_subset="findings-only"` before preparing files.
   2. Prepare files: `prepare_artifact_files(paths, quest_dir=quest_dir, role=agent)`, which creates parent directories and truncates every resolved role-output path. Planner preparation first verifies the sealed immediate predecessor. Canonical files that must survive failed attempts MUST NOT be returned by `expected_artifacts_for_role`; use scratch paths and publish after validation instead.
   3. Include in the role prompt:
      ```
      Artifact files have been prepared for you. Overwrite these files directly:
      - <path1>
      - <path2>
      Do not create Quest artifacts via shell redirection, heredocs, or echo.
      ```
   This applies to ALL orchestrators (Claude-led and Codex-led) and ALL runtimes (runner Claude, Codex). The preparation logic does not branch on orchestrator identity.

   **Codex sandbox permissions:** Pass `--sandbox workspace-write` to the Claude-led runner. Native subagents use the host controls. Broader access requires explicit user approval or equivalent persisted approval; it is never an automatic retry.

6. **Three-tier fallback ladder for missing/unparsable handoff.json:**

   **Codex exception:** Apply the Codex policy below before this legacy Claude ladder. Never use this ladder to silently change Codex runtime, model, authentication or permissions.

   Use `classify_failure_kind(result, artifact_paths, workspace_root)` to determine which tier applies. Classification order: timeout → invocation → write-boundary (out-of-workspace + missing artifacts) → permission → model.

   **Tier A — Normal run (already completed, failed):**
   The initial invocation with standard permissions and artifact preparation.

   **Tier B — Permission/transport retry (same runtime, same model):**
   Triggered ONLY when failure is classified as `write_boundary` or `permission`.
   - **Codex:** This legacy Tier B does not apply; use the Codex failure policy below.
   - **Runner-invoked Claude:** Add the out-of-workspace artifact directory to `--add-dir`.
   - Prompt is unchanged (same task, same contract). Only the permission posture changes.
   - If Tier B also fails, proceed to Tier C.

   **Tier C — Cross-runtime fallback or block:**
   Triggered when:
   - Tier B was attempted and still failed, OR
   - Failure is NOT write-boundary/permission (timeout, model failure, invocation error)

   **Claude runtime invocation (Tier C):**
   - **Runner-invoked Claude (`python3 scripts/quest_claude_runner.py`, either transport):**
     - **Parked-session guard (before ANY fresh retry/re-dispatch of a role):** read `parked_bg_session` from `.quest/<id>/state.json`. If it references this role, do NOT fresh-dispatch over it — the same-name retirement guard would kill the parked conversation. Either resume it (`--resume <session_id> --answer-file ...`) or deliberately abandon it first: `python3 scripts/quest_claude_bg_run.py --sweep quest-<id>-<role>-` then `python3 scripts/quest_state.py --quest-dir .quest/<id> --clear-parked-bg-session`.
     - **Timeout:** Retry the same Claude role once with a reduced artifact-first prompt: no questions, no `needs_human`, read only the listed files, and write the required artifacts plus `handoff.json` before any optional commentary. If the second attempt also times out, treat the step as `blocked`.
     - **Auth/CLI/environment failure** (for example Claude CLI missing from `PATH`, not authenticated, or transport script missing): Do NOT retry. Treat the step as `blocked` and surface the stderr summary to the user.
     - **`rate_limited`:** Do NOT blind retry. Surface `reset_at` when present and tell the human to retry after the reset or choose a different supported Claude model; keep the selected model/runtime language intact unless the human chooses a different model.
     - **`startup_dialog`:** Do NOT retry. Treat the step as `blocked` with the remediation to open Claude interactively in the target cwd, accept trust/bypass prompts, then resume the quest with `/quest <id>` (or `$quest <id>`).
     - **`model_rejected`:** Do NOT retry. Treat the step as `blocked`, name `rejected_model` when present, and ask the human to choose a supported Claude model or the `claude` sentinel — the value to change is `models.<role>` in `.quest/<id>/orchestration.json` (repo defaults live in `.ai/allowlist.json` `models`).
     - **`status: effort_rejected`** is a terminal invocation error. Report `requested_effort` and the CLI diagnostic. Skip all retries and fallback. Preserve the saved pin and any parked session until the user explicitly resolves the configuration or host settings.
     - **`pin_mismatch`** blocks immediately. Report the saved pins and observed mismatch from the diagnostics, even with a completed handoff, pending question, or missing artifacts. Skip all retries and fallback. Preserve the saved pins and any parked session until the user explicitly resolves the configuration or host settings.
     - **Other failures** (missing/unparsable handoff, malformed output, `blocked`): Re-run the same Claude role once with a reduced artifact-first prompt and a strict reminder to write the expected artifact files and `handoff.json`. If the second attempt still fails, parse text `---HANDOFF---` as last-resort compatibility fallback; if no parseable text handoff exists, treat the step as `blocked`.

   **Codex failure policy (runner and native roles):**
   - Claude-led roles use `quest_codex_runner.py role`; Codex-led roles use native subagents, never MCP or nested CLI.
   - Check cleanup first. Timeout/cancellation must terminate and reap the owned process tree; `teardown_failed` blocks all retry and follow-on dispatch until resolved. Never apply Claude's background-session sweep to Codex processes.
   - Only `malformed_output` and `artifact_missing` permit one same-runtime, same-model/effort/auth/sandbox artifact-first retry after clean teardown. For runner calls require `retry_eligible: true`; the runner performs one attempt, so the orchestrator owns this single retry budget. Native roles use equivalent artifact validation and host termination receipts before retry.
   - `missing_cli`, `auth_failed`, `model_rejected`, `rate_limited`, `invocation_error`, `precondition_failed`, `timeout`, `cancelled`, `teardown_failed` and honest `blocked` outcomes block immediately with the specific reason.
   - Exit 0, a stale handoff or response prose cannot establish completion. Require current-attempt completed events, nonempty final response, valid handoff identity/status/next and required role outputs. `needs_human` is invalid for Codex. Preserve planner predecessor verification and canonical findings validators/publication.
   - No automatic cross-runtime fallback. Changing runtime, model, auth/billing or permissions requires an explicit user choice under existing gates. Text handoff fallback cannot promote invalid Codex artifacts to success.

**Expected handoff.json locations:**

| Phase | Agent | handoff.json path |
|-------|-------|------------------|
| Plan | Planner | `.quest/<id>/phase_01_plan/handoff.json` |
| Plan Review | Slot A | `.quest/<id>/phase_01_plan/handoff_plan-reviewer-a.json` |
| Plan Review | Slot B | `.quest/<id>/phase_01_plan/handoff_plan-reviewer-b.json` |
| Plan Review | Arbiter | `.quest/<id>/phase_01_plan/handoff_arbiter.json` |
| Build | Builder | `.quest/<id>/phase_02_implementation/handoff.json` |
| Code Review | Slot A | `.quest/<id>/phase_03_review/handoff_code-reviewer-a.json` |
| Code Review | Slot B | `.quest/<id>/phase_03_review/handoff_code-reviewer-b.json` |
| Code Review | Review Arbiter | `.quest/<id>/phase_03_review/handoff_review-arbiter.json` |
| Fix | Fixer | `.quest/<id>/phase_03_review/handoff_fixer.json` |

The orchestrator NEVER reads full review files, plan content, or build output for routing decisions. Only handoff.json (and, for Step 3.5, the plan file itself as a bounded exception).

**Claude runner response handling:** Under either orchestrator, use `python3 scripts/quest_claude_runner.py` for Claude-designated roles. It polls the expected `handoff.json` file, defaults to `--permission-mode bypassPermissions`, adds explicit repo/quest filesystem access via `--add-dir`, and logs `runtime=claude` to `context_health.log`. If the helper cannot be used, block and repair the installation.

**`teardown_failed` (any status, including success):** after EVERY Claude runner completion — success and failure alike, before routing on the handoff — check the runner JSON for `teardown_failed: true`. When set, surface the survivor and the exact sweep command (`python3 scripts/quest_claude_bg_run.py --sweep <session name>`) to the human immediately — a leaked live session must never ride silently on a green result. This check lives here, on the normal post-invocation path, precisely because a successful run never enters the failure ladder.

**Codex response handling:** After a local Codex subagent or Claude-led Codex runner call returns, the orchestrator reads the corresponding `handoff.json` file and does NOT retain the Codex response body in working context. The response may still appear in the conversation history (platform limitation), but the orchestrator treats it as consumed and does not reference it for any subsequent decision.

**Codex non-interactive contract (all Codex runtime invocations):**
- Codex must not ask the user questions and must not return `STATUS: needs_human`.
- If context is incomplete, Codex makes explicit assumptions in the artifact and continues.
- If it cannot proceed safely, Codex returns `STATUS: blocked` with a concrete reason.
- Codex-led Codex roles must run through local Codex subagents with the saved model and effort. Do not use Codex MCP or Codex CLI model aliases to create another Codex role.
- Apply the **Codex failure policy** above. Do not use the legacy automatic cross-runtime ladder or infer success from text fallback.

**MANDATORY — Context health logging:** Every single time you read a handoff.json file (or fall back to text parsing), you MUST append one line to `.quest/<id>/logs/context_health.log` BEFORE making any routing decision. This is not optional. Do this for every agent, every phase, no exceptions. Create the `.quest/<id>/logs/` directory first if it does not exist. `scripts/quest_claude_runner.py` already does this (including the `status=` and `transport=` fields) for runner-invoked Claude roles. The Codex role runner also appends its attempt receipt; reuse that line rather than duplicating the invocation. Native Codex roles require orchestrator-written logging.

**Format:**
```
<timestamp> | phase=<phase> | agent=<agent_name> | runtime=claude|codex | iter=<plan_iteration or fix_iteration> | handoff_json=found|missing|unparsable | source=handoff_json|text_fallback[ | status=complete|needs_human|blocked][ | transport=background-agent|bridge][ | model=<effective-model-id> | effort=<effective-effort-or-unknown>]
```

**Model and effort fields (Codex roles):** record requested model/effort separately from effective runtime metadata. Use `unknown` for unobserved effective values; `runtime-default` describes an unpinned request, not an observed effective setting. These fields are optional for legacy entries and absent for Claude runner entries; do not infer values from a role name.

**Status field (whenever the handoff status is known — any runtime):** record the handoff's own `status` verbatim as `status=complete|needs_human|blocked`. Include it on orchestrator-written lines (Codex roles) whenever you read a parsable handoff or a text-fallback `STATUS:` line; `python3 scripts/quest_claude_runner.py` appends it automatically. **Omit the field — never guess — when the handoff is missing, unparsable, or carries an unknown value.** Counting contract: consumers (the quest-end needs_human rollup in `scripts/quest_complete.py`, and the measurement gate in `ideas/2026-07-05-bg-claude-ask-policy-relaxation.md`) count only lines that explicitly carry `status=`; lines without it are excluded from both numerator and denominator, so legacy logs that predate the field never skew the statistics.

**Transport field (all Claude roles, absent for Codex roles):** `python3 scripts/quest_claude_runner.py` appends `transport=background-agent|bridge` automatically on the lines it writes. Codex-runtime invocations never carry a `transport=` field — its presence is exactly what the Step 7 transport snapshot and the celebration key on.

**Findings-compliance dimension (code-review reviewer slots only).** `handoff.json` compliance is one dimension; the per-slot findings JSON gate (Step 5) is a **second** dimension that must be just as auditable. For code-reviewer slot entries (`agent=code-reviewer-a|code-reviewer-b`), append a `findings=` field to the line so every retry, fallback, and block the findings gate produces is logged, not just half-captured:
```
<timestamp> | phase=code_review | agent=code-reviewer-<slot> | runtime=claude|codex | iter=<fix_iteration> | handoff_json=found|missing|unparsable | source=handoff_json|text_fallback | findings=found|found_retry|fallback|missing_block
```
Findings-compliance vocabulary:
- `findings=found` — valid canonical findings JSON (including an explicit `[]`) on the slot's first return.
- `findings=found_retry` — valid only after the "structure the review you already wrote" retry (same reviewer, same runtime).
- `findings=fallback` — valid only after a cross-runtime fallback for that slot, or (for the merged/adjudicated file in §5) after the arbiter fail-open to deterministic `merge-findings`.
- `findings=missing_block` — recovery genuinely failed (retry AND cross-runtime fallback exhausted) → routed to the `needs_human_decision` presentation or a hard block.

Omit the `findings=` field for non-reviewer agents; it has no meaning for them.

Use `plan_iteration` for plan/plan_review phases, `fix_iteration` for code_review/fix phases, and `1` for build (single pass). The initial code review uses `fix_iteration=0`; pass `--iter 0` without incrementing or substituting `1`.
Set `runtime` to the runtime actually used for that invocation (`claude` or `codex`).
Never infer runtime from the agent label/name (for example `plan-reviewer-a`); labels are role identifiers, not backend evidence.

Runtime attribution rule (authoritative):
- Log `runtime=claude` only when the invocation actually used `python3 scripts/quest_claude_runner.py`.
- Log `runtime=codex` when invocation used local Codex subagents (the `spawn_agent`/`worker`/`explorer` tool family; versioned namespace varies by Codex CLI release) or Claude-led Codex runner.
- Include `entrypoint=subagent|scripts/quest_codex_runner.py|scripts/quest_claude_runner.py` when practical so future failures show the invocation path separately from the runtime family.
- If a role expected to be Claude is executed with Codex fallback, keep the same role label but log `runtime=codex`.

**Example log for a quest with 2 plan iterations:**
```
2026-02-15T00:12:00Z | phase=plan | agent=planner | runtime=claude | iter=1 | handoff_json=found | source=handoff_json | status=needs_human | transport=background-agent
2026-02-15T00:13:30Z | phase=plan | agent=planner | runtime=claude | iter=1 | handoff_json=found | source=handoff_json | status=complete | transport=background-agent
2026-02-15T00:15:00Z | phase=plan_review | agent=plan-reviewer-a | runtime=claude | iter=1 | handoff_json=found | source=handoff_json | status=complete | transport=background-agent
2026-02-15T00:15:00Z | phase=plan_review | agent=plan-reviewer-b | runtime=codex | iter=1 | handoff_json=missing | source=text_fallback | status=complete | model=<effective-model-id> | effort=unknown
2026-02-15T00:18:00Z | phase=plan_review | agent=arbiter | runtime=claude | iter=1 | handoff_json=found | source=handoff_json | status=complete | transport=background-agent
2026-02-15T00:25:00Z | phase=plan | agent=planner | runtime=claude | iter=2 | handoff_json=found | source=handoff_json | status=complete | transport=background-agent
2026-02-15T00:28:00Z | phase=plan_review | agent=plan-reviewer-a | runtime=claude | iter=2 | handoff_json=found | source=handoff_json | status=complete | transport=bridge
2026-02-15T00:28:00Z | phase=plan_review | agent=plan-reviewer-b | runtime=codex | iter=2 | handoff_json=unparsable | source=text_fallback
2026-02-15T00:31:00Z | phase=plan_review | agent=arbiter | runtime=claude | iter=2 | handoff_json=found | source=handoff_json | status=complete | transport=background-agent
```
(The example shows a Codex-led quest: Claude roles carry `transport=`; Codex roles never do — the same rule applies in a Claude-led quest. The first planner line shows a `needs_human` round-trip: the question went to the human and the re-invoked planner completed. The last reviewer-b line shows the omit-never-guess rule: unparsable handoff, no recoverable `STATUS:` line → no `status=` field.)

This log is how we measure whether the handoff.json pattern is working. It is displayed to the user at quest completion (Step 7). If you skip logging, the compliance report will be incomplete.

### Human Replan Contract

Walkthrough changes, Sharpen revisions, Build-gate rejection, and resumed instructions that request plan changes use one procedure. Human intent takes precedence over stale approval, review, verdict, findings, backlog, or handoff artifacts. Let `N` be locked `state.json.plan_iteration`, and let `<current>` be `plan`, `plan_reviewed`, `presenting`, `presentation_complete`, or `building` with a still-pending dispatch. A completed builder handoff continues to review; do not discard its work to replan. Use `resume_instruction` for a changed plan discovered before dispatch from `building`.

1. Write the user's current, non-empty feedback to a prepared input file. Do not write canonical `user_feedback.md` directly. Use the source-specific shape below so the Planner receives iteration and decision context:
   - Walkthrough:
     ```markdown
     ## Change Request (Iteration <N+1>)
     Date: <UTC timestamp>
     Source phase: <current>

     <user request verbatim>
     ```
   - Sharpen:
     ```markdown
     ## Sharpen Outcome (Iteration <N+1>)
     Date: <UTC timestamp>
     Source phase: <current>

     ### Resolved
     <resolved decisions>

     ### Open
     <remaining questions or none>

     ### Next
     <requested revisions>
     ```
   - Build-gate rejection and resumed instructions reuse the Walkthrough template, with the corresponding `build_gate` or `resume_instruction` source in step 3.
2. Seal reviewed iteration `N`:
   `python3 scripts/quest_plan_iteration.py snapshot --quest-dir .quest/<id> --iteration <N>`
3. Record feedback before changing phase:
   `python3 scripts/quest_state.py --quest-dir .quest/<id> --record-user-replan-feedback --source <walkthrough|sharpen|build_gate|resume_instruction> --feedback-file <prepared-input-file> --expect-phase <current>`
4. Perform the explicit validated transition:
   `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition plan --status in_progress --expect-phase <current>`
5. The transition leaves the counter at `N`. Before routing or preparing Planner, including on resume, read `user_replan.requested_plan_iteration` from the planning request. Only if the counter still equals its source iteration, run `python3 scripts/quest_state.py --quest-dir .quest/<id> --plan-iteration <N+1>` with the recorded target. If already there or later, keep the current iteration.

Never use `--phase`, never hand-edit `state.json`, and never treat a pre-existing `user_feedback.md` as authorization. The helper owns canonical feedback, generation, approval invalidation, and audit history. A human request is allowed when `plan_iteration` equals the automatic cap. The cap still stops another automatic Arbiter-driven iteration.

The human path deliberately does not call `cleanup-current`. Current-generation identity checks prevent old handoffs from satisfying a gate. Planner, reviewer, and Arbiter preparation replace their own canonical outputs, while decision-specific findings, backlog, or refinement binding are republished before the next snapshot can require them. Automatic workflow refinement uses `cleanup-current`. Solo uses `advance-solo` for cleanup and advancement together.

### Step 0: Resume Check

If the user provides a quest ID matching either supported Quest ID format (`<slug>_YYYY-MM-DD__HHMM` or `YYYY-MM-DD_HHMM__<slug>`):

1. Resolve the original quest and its owner as in the startup skill, then check if `.quest/<id>/state.json` exists
1a. Before artifact-derived routing, inspect current user instructions and `state.user_replan`. A new resumed plan-change instruction uses the Human Replan Contract with `--source resume_instruction`. A pending request must be completed or rejected safely before any approval or Build route is considered.
2. If yes, read it and resume from the recorded phase
2a. **Parked-session check (cold restart):** if `state.json` contains `parked_bg_session`, a Claude role is still waiting on a human answer from a previous session. Before any other routing, re-present the pending questions (read them from that phase's handoff file) and continue the relay: collect the answer, then resume via `python3 scripts/quest_claude_runner.py ... --resume <session_id> --answer-file <answer_file>` per the needs_human relay steps. Do not fresh-dispatch that role, and do not sweep the parked session, while the marker is present.
3. If the user also provided an instruction, route it (Step 2)
4. If no instruction, auto-resume based on state:
   - `phase: plan` with a current Solo rejection, including a sealed rejection interrupted during cleanup, resumes Step 3 item 6 at the refinement gate for that iteration. After advancement use the recorded iteration and its sealed predecessor. Never replay an older decision.
   - `phase: plan` without a decision resumes the current plan round.
   - `phase: plan` with approval resumes Step 3 item 6 to validate and bind the published inputs before presentation.
   - `phase: plan_reviewed` → proceed to Step 3.5 (Interactive Presentation)
   - `phase: presenting` → proceed to Step 3.5 (Interactive Presentation)
   - `phase: presentation_complete` → proceed to Step 4, reuse a verified recorded approval or ask once when approval is missing
   - `phase: building` → preserve and validate completed builder output, then route to review without restarting Build. If dispatch is still pending, use Step 4 approval and dispatch checks before invoking the builder
   - `phase: reviewing` → check if fixes needed
   - `phase: complete` → show summary

### Step 1: Precondition Check

This workflow expects to be invoked with a quest brief already prepared.

1. Verify `.quest/<id>/quest_brief.md` exists
2. If it does not exist, STOP and report error: "Quest brief not found. The routing layer should have created it before invoking workflow."
3. Read `.quest/<id>/state.json` and determine the source workspace root for code-bearing phases:
   - Set `source_workspace_root` with `quest_runtime.layout.source_workspace(quest_dir, state)`. This recovers older linked checkouts by branch and shared state. If resolution fails, recover the original worktree before editing.
   - For work spanning repositories, run edits, Git and local checks from each affected source workspace. Honor each target's coding and security rules. Apply the no-VCS fallback per directory, including when the owner is a non-Git parent of Git targets.
   - Keep one plan, approval and set of artifacts in the owner's `.quest/<id>/`. Entering another target never transfers control to its Quest installation.
4. Verify branch context:
   - If `branch` exists in state.json and `branch_mode == "branch"`, compare it to `git branch --show-current` in `source_workspace_root`
   - If `branch_mode == "worktree"`, verify the directory at `worktree_path` still exists
   - For any linked checkout with a recorded branch, verify `git branch --show-current` there, including on legacy resume.
   - If verification fails, pause edits and check the recorded branch and Git worktree list. Recover the original workspace when unambiguous. Ask if recovery is risky or the correct workspace remains unclear.
5. If the checks pass, proceed to Step 2

### Step 2: Route Intent

Determine the action based on instruction + current state:

| Instruction contains | State | Action |
|---------------------|-------|--------|
| "plan", "design", or new quest | any | → Plan Phase |
| "implement", "build", "code" | plan approved | → Build Phase |
| "review" | has implementation | → Review Phase |
| "fix" | has review issues | → Fix Phase |
| no instruction | pending plan | → Plan Phase |
| no instruction | plan_reviewed | → Step 3.5 (Interactive Presentation) |
| no instruction | presenting | → Step 3.5 (Interactive Presentation) |
| no instruction | presentation_complete | → Step 4 (Build Phase) |
| no instruction | plan approved (arbiter verdict exists, phase is still `plan`) | → Step 3.5 (Interactive Presentation) |
| no instruction | built | → Review Phase |

### Step 3: Plan Phase

**Read allowlist gates:**
```
auto_approve_phases.plan_creation
auto_approve_phases.plan_review
auto_approve_phases.plan_refinement
gates.max_plan_iterations (default: 4)
```

**Loop:**

Before every Planner, Plan Reviewer, or Arbiter dispatch, read `.quest/<id>/state.json` and resolve the current plan identity. Inject this exact line into the prompt with actual JSON values, not expressions or example values: `Current plan identity: plan_iteration=<integer>; user_replan_generation=<integer|null>`. Each role must copy those resolved values into its handoff.

0. **Verify before destructive preparation:** A completed predecessor must already be sealed. For human replans, run the Human Replan Contract before entering this loop. For automatic workflow refinement, use the seven-step order in item 6. `prepare_artifact_files(..., quest_dir=<quest>, role="planner")` verifies sealed `state.plan_iteration - 1` before truncating Planner outputs. Initial iteration 1 is the only predecessor exemption.

1. **Update state:** Initialize a new plan at iteration 1. For refinement or resume use the iteration already set by the transition below or the Human Replan Contract. Never increment a second time. Set `status: in_progress`, `last_role: planner_agent`.

1.5 **Planner startup deferred-backlog scan (exact path match):**
   - Candidate paths come from path-like tokens in `.quest/<id>/quest_brief.md`. Include their exact project-relative paths (including subdirectory prefixes) or absolute paths for outside projects when known. Never match by suffix or by a previous quest’s temporary label.
   - Run:
     - `python3 scripts/quest_review_intelligence.py scan-backlog --jsonl .quest/backlog/deferred_findings.jsonl --paths <candidate-paths...> --output .quest/<id>/phase_01_plan/deferred_backlog_matches.json`
   - If the JSONL file is missing, treat it as empty backlog (no error).
   - If matches exist, surface: `N deferred findings touch this code -- pull into scope?`

2. **Invoke Planner** (entrypoint selected from runtime matrix):
   - Read `models.planner` from `.quest/<id>/orchestration.json`.
   - If planner runtime is Codex, invoke through the matrix entrypoint: local Codex subagent in Codex-led sessions, the Codex runner only in Claude-led sessions.
   - If planner model is Claude, invoke through the Quest Claude runner under either orchestrator.
   - **Artifact preparation** (per Handoff File Polling §5): Resolve and prepare `plan.md` and `handoff.json` in `.quest/<id>/phase_01_plan/`.
   - Prompt: Reference file paths only, do not embed artifact content:
     - Quest brief: `.quest/<id>/quest_brief.md`
     - Deferred backlog matches (if present): `.quest/<id>/phase_01_plan/deferred_backlog_matches.json`
     - Automatic refinement only: workflow uses the verified Arbiter verdict. Solo uses the sealed predecessor's `review_plan-reviewer-a.md` and plan. For human replans use current verified user feedback.
     - User feedback (if present): `.quest/<id>/phase_01_plan/user_feedback.md`
     - Current plan identity: `plan_iteration=<resolved integer>; user_replan_generation=<resolved integer|null>`
   - Require the prompt to include:
     - Artifact files have been prepared. Overwrite them directly:
       - `.quest/<id>/phase_01_plan/plan.md`
       - `.quest/<id>/phase_01_plan/handoff.json`
     - Do not create Quest artifacts via shell redirection, heredocs, or echo.
     - handoff.json schema: `{"status", "artifacts", "next", "summary", "plan_iteration", "user_replan_generation"}`
     - End with: `---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY`
     - `NEXT: plan_review`
   - Wait for the selected runtime to complete
   - Read `.quest/<id>/phase_01_plan/handoff.json` for status/routing
   - Verify `.quest/<id>/phase_01_plan/plan.md` exists (from handoff.artifacts)
   - Apply deterministic precedence from **Handoff File Polling** for runner execution
   - Fallback: if handoff.json missing or unparsable after that precedence, parse text handoff from response; if plan.md not written, extract from response and write it

3. **Read review config from allowlist:**
   - `review_mode` (default: `auto`)
   - `fast_review_thresholds` (not used for plan review)
   - For plan review: treat `auto` as `full`. Use `fast` only if explicitly set.

4. **Invoke Plan Reviewers:**

   **If `quest_mode == "solo"`:** Invoke ONLY Reviewer A. Skip Reviewer B entirely. Log: `Plan review: dispatched=single (solo mode)` to `.quest/<id>/logs/parallelism.log`.

   **If `quest_mode == "workflow"` (default):** Invoke BOTH Plan Reviewers IN PARALLEL.

   Read `models.plan-reviewer-a` and `models.plan-reviewer-b` from `.quest/<id>/orchestration.json` to determine runtime for each slot. If model is Claude, use Claude runtime; if Codex, use the matrix entrypoint: local Codex subagent in Codex-led sessions, the Codex runner only in Claude-led sessions.

   Two different models review independently for model diversity:
   - **Reviewer A**: dispatched by orchestrator → `.quest/<id>/phase_01_plan/review_plan-reviewer-a.md`
   - **Reviewer B** (workflow only): dispatched by orchestrator → `.quest/<id>/phase_01_plan/review_plan-reviewer-b.md`

   **Artifact preparation** (per Handoff File Polling §5): Before issuing reviewer calls, resolve and prepare artifacts for both Reviewer A (`review_plan-reviewer-a.md`, `handoff_plan-reviewer-a.json`) and Reviewer B (`review_plan-reviewer-b.md`, `handoff_plan-reviewer-b.json`) in `.quest/<id>/phase_01_plan/`.

   **Slot A** (save the following prompt and use the runtime matrix entrypoint; runtime per `models.plan-reviewer-a` from `.quest/<id>/orchestration.json`; full and fast modes):
   **Full mode** (default for plan review):
   ```
     You are Plan Reviewer A.

     Read your instructions: .skills/quest/agents/plan-reviewer.md

     (Optional, full mode only, if needed) Read: .skills/BOOTSTRAP.md, AGENTS.md

     Quest brief: .quest/<id>/quest_brief.md
     Plan to review: .quest/<id>/phase_01_plan/plan.md
     Current plan identity: plan_iteration=<resolved integer>; user_replan_generation=<resolved integer|null>

     Artifact files have been prepared for you. Overwrite these files directly:
     - .quest/<id>/phase_01_plan/review_plan-reviewer-a.md
     - .quest/<id>/phase_01_plan/handoff_plan-reviewer-a.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     Quest mode: <resolved quest_mode>. In both JSON and text, return one NEXT value.
     Workflow: arbiter. Solo: builder to approve, planner if a material issue requires revision.
     In Solo, clearly identify any open implementation work separately from resolved issues.
   ```
   **Fast mode** (only if `review_mode: fast`):
   ```
     You are Plan Reviewer A.


     Quest brief: .quest/<id>/quest_brief.md
     Plan to review: .quest/<id>/phase_01_plan/plan.md
     Current plan identity: plan_iteration=<resolved integer>; user_replan_generation=<resolved integer|null>

     List up to 5 issues, highest severity first.

     Artifact files have been prepared for you. Overwrite these files directly:
     - .quest/<id>/phase_01_plan/review_plan-reviewer-a.md
     - .quest/<id>/phase_01_plan/handoff_plan-reviewer-a.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     Quest mode: <resolved quest_mode>. In both JSON and text, return one NEXT value.
     Workflow: arbiter. Solo: builder to approve, planner if a material issue requires revision.
     In Solo, clearly identify any open implementation work separately from resolved issues.
   ```

   **Reviewer B** (full and fast modes; Codex runner prompt shown for Claude-led entrypoint only. In Codex-led sessions, dispatch this same prompt through a local Codex subagent with the saved model and effort):

   **Full mode** (default for plan review):
   Save this prompt to a file and invoke the **Claude-led runner invocation** above with `--phase plan_review --agent plan-reviewer-b` (saved model/effort/auth are read by the runner):

   ```text
You are Plan Reviewer B.
     Non-interactive rule: do not ask questions and do not return STATUS: needs_human. If details are missing, make explicit assumptions and continue.

     Read your instructions: .skills/quest/agents/plan-reviewer.md

     (Optional, full mode only, if needed) Read: .skills/BOOTSTRAP.md, AGENTS.md

     Quest brief: .quest/<id>/quest_brief.md
     Plan to review: .quest/<id>/phase_01_plan/plan.md
     Current plan identity: plan_iteration=<resolved integer>; user_replan_generation=<resolved integer|null>

     Write ONLY to these review artifact files (do NOT modify any source code):
     - .quest/<id>/phase_01_plan/review_plan-reviewer-b.md
     - .quest/<id>/phase_01_plan/handoff_plan-reviewer-b.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: arbiter
   ```
   **Fast mode** (only if `review_mode: fast`):
   Save this prompt to a file and invoke the **Claude-led runner invocation** above with `--phase plan_review --agent plan-reviewer-b` (saved model/effort/auth are read by the runner):

   ```text
You are Plan Reviewer B.
     Non-interactive rule: do not ask questions and do not return STATUS: needs_human. If details are missing, make explicit assumptions and continue.


     Quest brief: .quest/<id>/quest_brief.md
     Plan to review: .quest/<id>/phase_01_plan/plan.md
     Current plan identity: plan_iteration=<resolved integer>; user_replan_generation=<resolved integer|null>

     List up to 5 issues, highest severity first.

     Write ONLY to these review artifact files (do NOT modify any source code):
     - .quest/<id>/phase_01_plan/review_plan-reviewer-b.md
     - .quest/<id>/phase_01_plan/handoff_plan-reviewer-b.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: arbiter
   ```
   - **Before issuing the calls**, record the current wall-clock time as `dispatch_start`
   - Issue BOTH calls in the SAME message for parallel execution
   - Wait for BOTH to complete
   - Record the current wall-clock time as `dispatch_end`
   - Read `.quest/<id>/phase_01_plan/handoff_plan-reviewer-a.json` and `handoff_plan-reviewer-b.json`
   - Verify both review files exist (from handoff.artifacts)
   - Apply the **three-tier fallback ladder** from **Handoff File Polling** §6:
     - Claude slot follows the Claude-runtime precedence: runner path applies Tier B (permission escalation via `--add-dir`) for write-boundary/permission failures, then Tier C (retry once for timeout/malformed output, block immediately on auth/CLI failures).
     - Codex slot: apply the **Codex failure policy** from Handoff File Polling, including clean teardown and at most one same-settings artifact retry. No automatic Claude fallback.

   **Parallelism check (orchestrator-timed):**
   1. Create `.quest/<id>/logs/` directory if it doesn't exist
   2. Append a line to `.quest/<id>/logs/parallelism.log`:
      ```
      Plan review: dispatched=concurrent (wall: <dispatch_start>-<dispatch_end>)
      ```
      The wall-clock duration covers both agents. Since both calls are issued in the same message, they run concurrently by construction. Agent self-reported timestamps are unreliable and must NOT be used for parallelism verification.

5. **Invoke Arbiter or use Solo verdict:**

   **If `quest_mode == "solo"`:** Skip Arbiter entirely. Use Reviewer A's verdict directly with remapping:
   - Read `.quest/<id>/phase_01_plan/handoff_plan-reviewer-a.json`
   - If `next: "builder"` or legacy `next: "arbiter"`, use the approved route in item 6.
   - If `next: "planner"` → plan needs revision (no remapping)
   - Do not require `review_backlog.json` for the solo transition path.
   - Log: `Plan review: arbiter=skipped (solo mode, using reviewer-a verdict)` to `.quest/<id>/logs/parallelism.log`

   **If `quest_mode == "workflow"` (default):** Require both current reviewers to return `next: "arbiter"` before dispatch. Read `models.arbiter` from `.quest/<id>/orchestration.json`. Invoke Arbiter through the corresponding runtime:
   - Contract-hardening rollout order (required when implementing this behavior): land workflow + helper CLI (`build-backlog --phase`) + runtime `.next` artifact wiring first; trim arbiter output contract second. This prevents transient mismatches during migration.
   - Before the initial Arbiter attempt, remove stale scratch artifacts:
     - `.quest/<id>/phase_01_plan/review_findings.json.next`
     - `.quest/<id>/phase_01_plan/review_backlog.json.next`
   - **Artifact preparation** (per Handoff File Polling §5): Resolve and prepare:
     - `arbiter_verdict.md.next`
     - `review_findings.json.next`
     - `handoff_arbiter.json`
     in `.quest/<id>/phase_01_plan/`.
     Canonical `arbiter_verdict.md` is not prepared or truncated; publish `arbiter_verdict.md.next` only after validation succeeds.
   - Use a short prompt with path references only:
     ```
     You are the Arbiter Agent.

     Read your instructions: .skills/quest/agents/arbiter.md

     Quest brief: .quest/<id>/quest_brief.md
     Plan: .quest/<id>/phase_01_plan/plan.md
     Review A: .quest/<id>/phase_01_plan/review_plan-reviewer-a.md
     Review B: .quest/<id>/phase_01_plan/review_plan-reviewer-b.md
     Current plan identity: plan_iteration=<resolved integer>; user_replan_generation=<resolved integer|null>

     Artifact files have been prepared for you. Overwrite these files directly:
     - .quest/<id>/phase_01_plan/arbiter_verdict.md.next
     - .quest/<id>/phase_01_plan/review_findings.json.next
     - .quest/<id>/phase_01_plan/handoff_arbiter.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.
     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: builder (approve) or planner (iterate)
     ```
   - Wait for the selected runtime to complete
   - Read `.quest/<id>/phase_01_plan/handoff_arbiter.json`
   - Apply deterministic precedence from **Handoff File Polling** for runner execution
   - Fallback: if handoff.json missing or unparsable after that precedence, parse text handoff from response
   - Immediately validate findings:
     - `python3 scripts/quest_review_intelligence.py validate-findings --input .quest/<id>/phase_01_plan/review_findings.json.next`
   - If findings validation fails:
     - Require the original JSON handoff to be present and parseable before starting this scoped retry. A text-only fallback cannot safely enter findings-only repair; STOP and preserve the failed artifacts instead.
     - Preserve the exact bytes and digests of the valid `arbiter_verdict.md.next`, rejected `review_findings.json.next`, and original `handoff_arbiter.json`.
     - Keep those three files in place as immutable retry inputs and diagnostic evidence.
     - Prepare only `review_findings.retry.json.next` and `handoff_arbiter.retry.json`. Runner-dispatched Claude and Antigravity retries must pass `--artifact-subset findings-only` and `--handoff-file .quest/<id>/phase_01_plan/handoff_arbiter.retry.json`; native or local role dispatch prepares the same declared two-file subset explicitly.
     - Tell the retry Arbiter to read rejected findings from `review_findings.json.next`, repair only the reported validation errors, write repaired findings to `review_findings.retry.json.next`, and write the retry handoff to `handoff_arbiter.retry.json`. Embed validator stderr/stdout in the retry prompt.
     - Reject the retry if the preserved verdict, rejected findings, or original handoff bytes and digest changed.
     - Validate the retry scratch with `python3 scripts/quest_review_intelligence.py validate-findings --input .quest/<id>/phase_01_plan/review_findings.retry.json.next`.
     - If validation passes, atomically promote only the repaired findings with `os.replace(".quest/<id>/phase_01_plan/review_findings.retry.json.next", ".quest/<id>/phase_01_plan/review_findings.json.next")`, then continue using the ordinary `.next` findings path. Keep the original `handoff_arbiter.json` byte-identical because it already names the ordinary findings path and remains authoritative. Retain `handoff_arbiter.retry.json` as execution evidence, not as a published handoff.
     - If validation still fails, STOP route:
       - Do **not** call `quest_state.py --transition plan_reviewed`.
       - Surface validator output in orchestrator logs/user message.
       - Keep canonical artifacts untouched; retain both the rejected `.next` input and retry scratch artifacts for debugging.
   - If arbiter handoff says `next: planner`, do not promote transient findings or build a backlog. Item 6 owns refinement publication, snapshot, cleanup, increment, Planner preparation, and exact binding verification.
   - If arbiter handoff says `next: builder` and findings validation passed:
     - Build backlog from validated findings:
       - `python3 scripts/quest_review_intelligence.py build-backlog --phase plan --findings .quest/<id>/phase_01_plan/review_findings.json.next --output .quest/<id>/phase_01_plan/review_backlog.json.next`
     - Validate the plan-phase backlog before publish:
       - `python3 scripts/quest_review_intelligence.py validate-backlog --input .quest/<id>/phase_01_plan/review_backlog.json.next --expected-phase plan --strict-plan-defaults`
     - On build-backlog or validate-backlog failure: STOP route, do not transition, preserve canonical artifacts, leave `.next` files for inspection.
     - Publish atomically only after validation succeeds:
       - `os.replace(".quest/<id>/phase_01_plan/arbiter_verdict.md.next", ".quest/<id>/phase_01_plan/arbiter_verdict.md")`
       - `os.replace(".quest/<id>/phase_01_plan/review_findings.json.next", ".quest/<id>/phase_01_plan/review_findings.json")`
       - `os.replace(".quest/<id>/phase_01_plan/review_backlog.json.next", ".quest/<id>/phase_01_plan/review_backlog.json")`
     - On publish failure: STOP route, log full error, do not transition, and leave `.next` files in place.

6. **Check verdict and transition guard:**
   - If `NEXT: builder`:
     - **Workflow mode only:** Transition only after successful `validate-findings` + `build-backlog --phase plan` + `validate-backlog --expected-phase plan --strict-plan-defaults` + atomic publish. In solo mode the arbiter is skipped (see item 5 above), and so is the validate/build/publish pipeline — transition directly without those prerequisites.
     - Then transition state atomically: `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition plan_reviewed --status complete --last-verdict approve --expect-phase plan` — if this fails, report the validation error to the user and STOP. Do NOT modify state.json manually. Then proceed to **Step 3.5** (Interactive Presentation). Do not attempt the `presenting` transition while state still says `phase: plan`.
   - If `NEXT: planner` → Check iteration count
     - If `plan_iteration >= max_plan_iterations`: Warn user, ask to proceed anyway or review manually
     - If `auto_approve_phases.plan_refinement` is false: Ask user to approve refinement
     - At this workflow-mode gate, complete the refinement round or run `publish-refinement` before using the Human Replan Contract. Its snapshot, record, and transition commands fail closed until reviewed iteration `N` has a published refinement binding.
     - Otherwise, in workflow mode while state still names reviewed iteration `N`, run exactly:
       1. `python3 scripts/quest_plan_iteration.py publish-refinement --quest-dir .quest/<id> --iteration <N>`
       2. `python3 scripts/quest_plan_iteration.py snapshot --quest-dir .quest/<id> --iteration <N>`
       3. `python3 scripts/quest_plan_iteration.py cleanup-current --quest-dir .quest/<id> --iteration <N>`
       4. Increment state once from `N` to `N+1` through `quest_state.py --plan-iteration <N+1>`.
       5. Prepare Planner outputs with explicit quest and role context. This verifies sealed predecessor `N` before truncation.
       6. `python3 scripts/quest_plan_iteration.py verify-refinement --quest-dir .quest/<id> --iteration <N+1>`
       7. Dispatch Planner with the verified binding. Its handoff must echo the source iteration and verdict digest.

     - In solo mode, Reviewer A's typed `next: planner` decision replaces the Arbiter decision. Run exactly:
       1. `python3 scripts/quest_plan_iteration.py snapshot --quest-dir .quest/<id> --iteration <N>`
       2. `python3 scripts/quest_plan_iteration.py advance-solo --quest-dir .quest/<id> --iteration <N>` verifies the sealed rejection, clears old handoffs and advances once. On interruption check state before retrying. If already at N+1, continue there.
       3. Prepare Planner outputs with explicit quest and role context. Dispatch Planner with typed identity N+1 and the snapshot's `plan.md` and `review_plan-reviewer-a.md` as read-only inputs.

       Solo mode skips `publish-refinement` and `verify-refinement`. It never requires Arbiter artifacts or `refinement_binding.json`.

- **UI work:** see [UI Work Propagation](#ui-work-propagation-cross-cutting--applies-to-every-phase) at the top of this file — the rule is uniform across phases.

### Step 3.5: Interactive Plan Presentation (MANDATORY HUMAN GATE)

After plan approval, present the plan interactively before proceeding to build.

**Approval is tied to one reviewed plan.** Present the summary before Build. A clear Build choice is sufficient once, including when resuming. Walkthrough, Sharpen completion, silence and unclear replies never grant consent. Only the originating owner can permit automatic Build, through the checked gate in Step 4. A recorded refusal, unclear reply or required reconfirmation takes precedence over automation.

**On entry from `plan_reviewed`:** Transition state atomically: `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition presenting --status in_progress --expect-phase plan_reviewed` — if this fails, report the validation error to the user and STOP. Do NOT modify state.json manually.

On resume, preserve an existing `presenting`, `presentation_complete` or pending `building` phase. Do not transition backwards or clear builder output. Before reading the plan for presentation, run the following with `--expect-phase` set to the actual current phase:
```bash
python3 scripts/quest_state.py --quest-dir .quest/<id> --prepare-build-approval --expect-phase <current>
```
Read `build_approval.plan_path` from the returned state. This absolute path is the fixed reviewed copy. Reuse verified iteration snapshots where available; the copy stays outside `phase_02_implementation`. The helper records its digest and iteration without granting consent. It preserves a refusal or unclear reply across resume. On a mismatch, stop and send the changed plan through the Human Replan Contract, complete review and explicit approval. Never refresh the copy to silently accept edited content.

**1. Show Executive Summary:**
   Extract a five-section executive summary from that fixed `build_approval.plan_path`. Each section has a precedence chain — pull the first match. Omit any section whose source isn't present. Do NOT fabricate content for a missing section.

   a. **Problem (1–2 lines)** — pull from `## Overview` → `## Problem` → first non-heading paragraph of the plan (skip YAML frontmatter, skip lines starting with `#`).
   b. **Approach (2–4 lines)** — pull from `## Approach` → `## Strategy` → `## Solution` → first paragraph of `## Implementation`.
   c. **Scope (3–6 bullets)** — extract from `## Files`, the phase headers (`### Phase N:` / `## Phase N:` / `**Phase N:**`), or numbered change sections (`### Change N:` / `#### Change N:`). One bullet per file or phase title.
   d. **Acceptance Criteria (top 3)** — first three items from `## Acceptance Criteria`. If more exist, append `+N more — see plan` as a fourth bullet.
   e. **Risks / Open Questions (0–3 bullets)** — pull from `## Risks` → `## Open Questions` → `## Tradeoffs`. If no such section exists in the plan, omit this entire heading and append the line `Plan does not document risks — consider sharpening.` immediately after the Acceptance Criteria block.

   Render as:
   ```
   ═══ Plan Summary: <quest title or slug> ═══

   Problem
     <text>

   Approach
     <text>

   Scope
     • <bullet>
     • ...

   Acceptance Criteria (top 3)
     • <ac>
     • ...

   Risks / Open Questions
     • <bullet>
     • ...

   Full plan: <absolute build_approval.plan_path>
   Verdict: <workflow mode: NEXT line from arbiter handoff; solo mode: Reviewer A next after solo remapping>
   ═══════════════════════════════════════════
   ```
   Target ~150–300 words across the five sections combined. Always print the header bar and the artifact path footer. In workflow mode, print the arbiter NEXT line. In solo mode, print Reviewer A's next value after solo remapping. Always print the closing bar last.

**2. Offer the Plan Presentation Menu:**
   After the executive summary, ask exactly. Option 2's wording depends on whether the plan actually contains a `## UX Defaults` section (not just the brief's `ui_work` flag — render-layer guards may have suppressed emission on a false-positive). If the plan has the section, use the UX-aware wording; otherwise the generic wording.
   ```
   How would you like to proceed?
     1. Walk me through it phase by phase
     2. Sharpen the plan with me — I'll challenge assumptions and tradeoffs (Q&A, ~5–10 questions)
   ```
   When the plan contains a `## UX Defaults` section, substitute option 2 wording with:
   ```
     2. Sharpen UX defaults (mobile, gray ramp, density, ratio, accent, destructive actions) and the plan with me
   ```
   Then add option 3:
   ```
     3. Looks good, proceed to build
   ```
   STOP and wait for the human to respond. Do not assume a default. For owner-authorized automatic Build, the summary may be informational. Transition from `presenting` to `presentation_complete` without recording consent, then Step 4 checks whether automation is still permitted. It cannot override a saved human refusal or uncertainty.

**3. Handle Menu Response:**
   - **Option 1 (walkthrough)** — also matches `walk`, `walkthrough`, `phases`, `detail`, `detailed`, `yes`: Continue to substep 4 (Phase Extraction). After the walkthrough completes (substep 7's last-phase branch), return here and re-show the menu **with option 1 removed** (only options 2 and 3 remain). Repeat handling.
   - **Option 2 (sharpen)** — also matches `sharpen`, `grill`, `stress`, `challenge`: Invoke the `/sharpen` skill (`.skills/sharpen/SKILL.md`). **When the plan contains a `## UX Defaults` section, pass `ux-defaults` as the argument so sharpen runs its six-question UX interview against the plan; otherwise invoke sharpen against the fixed `build_approval.plan_path` for a generic sharpen pass. Treat this copy as read-only: return proposed revisions through Change Handling.** When sharpen completes, read its structured exit summary (Resolved / Open / Next):
     - If the **Next** field says `no changes needed` (or equivalent — no revisions listed): Transition state atomically `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition presentation_complete --status complete --expect-phase presenting` — if this fails, report the validation error to the user and STOP. Do NOT modify state.json manually. Then proceed to the regular Step 4 gate. Sharpen itself grants no Build approval. Do not re-show the presentation menu after an unchanged Sharpen pass.
     - If the **Next** field lists revisions (e.g. `re-plan with these revisions: …`): Jump to substep 8 (Change Handling) using the **sharpen entry path**. Substep 8(a) is skipped; substep 8(b) writes the sharpen-format block to user_feedback.md.
   - **Option 3 (Build)**: a clear choice of option 3, `build`, or equivalent explicit implementation consent records the answer once:
     `python3 scripts/quest_state.py --quest-dir .quest/<id> --record-build-answer approve --source build_choice --expect-phase presenting`.
     Then transition to `presentation_complete` as above and continue to Step 4 without asking again. If either command fails, stop and report its error. Bare `yes` in the first menu still means walkthrough. `no`, `n` and `skip` do not mean Build.
   - **Refusal without requested revisions:** record `--record-build-answer refuse --source build_choice --expect-phase presenting`, then wait. This survives resume and blocks automatic Build until a later explicit approval.
   - **Unclear response:** record `--record-build-answer unclear --source build_choice --expect-phase presenting`. Clarify once. If the reply is still unclear or absent, wait with the recorded answer unchanged. Never default to Build.

**4. Extract Phases from Plan:**
   Parse the same fixed `build_approval.plan_path` to identify phases using these patterns (in order of precedence):

   a. **Explicit phase headers** - Look for:
      - `### Phase 1:` or `### Phase 1 -` (h3 with "Phase N")
      - `## Phase 1:` or `## Phase 1 -` (h2 with "Phase N")
      - `**Phase 1:**` or `**Phase 1 -**` (bold with "Phase N")

   b. **Phases section with list** - Look for:
      - `## Phases` header followed by numbered or bulleted list items
      - Each list item becomes a phase

   c. **Numbered change sections** - Look for:
      - `#### Change 1:` or `### Change 1:`
      - Treat each change as a phase

   d. **Fallback (single-phase)** - If none of the above patterns found:
      - Treat entire Implementation section as a single phase
      - Display with title "Implementation Overview"

**5. Extract Per-Phase Acceptance Criteria:**
   For each identified phase, extract acceptance criteria using these patterns:

   a. **Per-phase AC subheading** - Look within each phase section for:
      - `**Acceptance Criteria:**` or `#### Acceptance Criteria`
      - Extract the list items following this heading

   b. **AC references** - Look for parenthetical references like:
      - `(AC1)`, `(AC2)`, `(Covers AC 3)`, `(Addresses acceptance criterion 1)`
      - Map these to the global Acceptance Criteria section and display those specific items

   c. **Fallback (global ACs)** - If phase has no explicit ACs:
      - Display global acceptance criteria from the plan's main `## Acceptance Criteria` section
      - Prefix with: "This phase contributes to the following acceptance criteria:"

**6. Present Each Phase:**
   For each phase:
   a. Display phase title (e.g., "Phase 1: Add Presentation Logic")
   b. Display phase description/goal (first paragraph of phase section)
   c. Display key implementation details:
      - Files to change (look for file paths or "Files:" subsection)
      - Functions to add/modify (look for function names or "Key Functions:" subsection)
   d. Display acceptance criteria for this phase (from substep 5)
   e. Ask: "Questions about this phase? Or changes you'd like to request? (continue/question/change)"

**7. Handle Phase Response:**
   - If "continue" (or "c", "next", "ok", "looks good", etc.) -> Move to next phase, or if last phase: walkthrough is complete — return to substep 2 (the menu) **with option 1 (walkthrough) removed** (only options 2 and 3 remain). Re-render the executive summary header is NOT required; jump straight to the reduced menu.
   - If "question" (or "q", "?", user asks a question directly) -> Answer the question using plan context, then re-ask: "Any other questions, or ready to continue? (continue/question/change)"
   - If "change" (or "modify", "revise", "update", user requests a change directly) -> Proceed to substep 8 (Change Handling) via the walkthrough entry path.

**8. Change Handling:**
   This substep has two entry paths:
   - **Walkthrough entry** (from substep 7's "change" branch): the user describes changes interactively.
   - **Sharpen entry** (from substep 3's option 2 when sharpen surfaced revisions): the structured sharpen output is the change request.

   Steps:
   a. Walkthrough only: prompt "Please describe the changes you'd like:" and record the response verbatim in a prepared input file. Sharpen writes its Resolved, Open, and Next blocks to that same kind of prepared input.
   b. Run the Human Replan Contract. Use `--source walkthrough` or `--source sharpen`. The helper records canonical feedback before the validated transition.
   c. Display: "Re-running plan with your feedback..."
   d. Return to Step 3, item 1:
      - Planner will be invoked with user_feedback.md referenced (per Step 3, item 2 — Planner invocation above)
      - plan_iteration increments as normal
      - Full review cycle (Claude slot A + Codex slot B + Arbiter) runs
      - After approval, Step 3.5 presentation starts fresh from substep 1

### Step 4: Build Phase

**Use the recorded decision, do not ask twice:**
- Read the originating owner's `auto_approve_phases.implementation` policy and the saved `build_approval` record. Never use another workspace's automatic-approval setting.
- If approval is already recorded, validate it with `python3 scripts/quest_state.py --quest-dir .quest/<id> --approved-plan`. Success returns the absolute approved plan path. Do not ask for a second Build confirmation.
- With a pending decision, record automatic approval only if the owner's policy permits it: `python3 scripts/quest_state.py --quest-dir .quest/<id> --record-build-answer approve --source automation --expect-phase presentation_complete`. The helper rejects refusal, unclear replies and required explicit reconfirmation even when automation is enabled.
- Otherwise, for a pending decision, ask once, “Proceed with implementation of this plan?” Record a clear yes with `--record-build-answer approve --source build_gate --expect-phase presentation_complete`. Record refusal or uncertainty using `refuse` or `unclear` with the same source. Clarify an unclear answer once, then wait. On resume, a saved refusal or unclear answer remains waiting for a new clear user decision; do not restart the questions merely because the session resumed. Silence never grants approval.
- A compatible older quest awaiting Build, or paused immediately before dispatch, may lack approval evidence. Preserve existing builder artifacts, prepare the reviewed copy, show its summary and ask once for explicit approval. Use the actual current phase for the prepare/answer commands. Do not infer consent from `presentation_complete`, `building`, prior Sharpen, or a successful installation. Do not reset completed builder work or require new approval merely to review completed work.
- A changed iteration, live plan or frozen copy stops Build. Use the existing full replan and review path, then present the revision for explicit approval even if automation is enabled. Do not repair a mismatch by replacing approval metadata or taking a new copy of unreviewed bytes.
- A requested revision uses the Human Replan Contract with `--source build_gate`; a late resumed change uses `--source resume_instruction`. The new revision invalidates the old approval.

**Build:**

1. **Atomic transition:** The locked transition rechecks approval, plan iteration and both live/copy digests. Run `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition building --status in_progress --last-role builder_agent --expect-phase presentation_complete` — if this fails, report the validation error to the user and STOP. Do NOT modify state.json manually.

If resuming an interrupted pending dispatch already in `building`, keep that phase and continue with the dispatch verification below. Do not repeat the transition or erase completed artifacts.

**Before any source edit**, capture each affected Git root (use the actual worktree). Assign a stable, unique short label per root. Run the starting installation's helper with absolute paths, for example:

```bash
python3 -I "$installation_root/scripts/quest_review_scope.py" capture --quest-dir "$quest_dir" --workspace "api=$api_root" --workspace "web=$web_root"
```

Repeat capture for newly added roots before editing them, including during fixes. Existing captures are reused. Give the builder and fixer the helper path, owner quest directory and labels. Require them to capture late additions before edits and record labels, absolute roots and touched paths in their notes. If a role cannot capture, return control before editing that root. Ordinary directories use notes only.

On resume, never capture today's state as the start of already edited work. Recover missing baselines from reliable evidence (startup history, worktree creation, builder logs). For a verified starting commit use `capture --workspace "api=$api_root" --base <commit>` with the same quest directory. Treat original dirtiness as unknown. If still uncertain, show affected paths, warn that committed changes may be missing and wait for the missing scope. Never reset Build.

2. **Invoke Builder** (entrypoint selected from runtime matrix):
   - Immediately before **every dispatch**, including a retry after interruption, run `python3 scripts/quest_state.py --quest-dir .quest/<id> --builder-inputs`. Stop on failure. Pass the complete output, including any legacy gap notice. Surface that notice to the user and continue without guessing missing inputs. Native Codex dispatch must run this check before spawning; all builder runners, including an explicitly selected Gemini route, enforce the same check before calling their transport. A prior successful transition is not dispatch approval for changed bytes.
   - Read `models.builder` from `.quest/<id>/orchestration.json`.
   - If builder runtime is Codex, invoke through the matrix entrypoint: local Codex subagent in Codex-led sessions, the Codex runner only in Claude-led sessions.
   - If builder model is Claude, invoke through the Quest Claude runner under either orchestrator.
   - Run the builder from `source_workspace_root`. If this quest uses a separate worktree, source changes happen there while `.quest/<id>/...` artifacts still point at the original repo root.
   - **Artifact preparation** (per Handoff File Polling §5): Resolve and prepare `pr_description.md`, `builder_feedback_discussion.md`, and `handoff.json` in `.quest/<id>/phase_02_implementation/`.
   - Prompt: Reference file paths only, do not embed content:
     - Capture inputs: <absolute scripts/quest_review_scope.py path as scope_helper>, <absolute quest_dir>, <workspace labels mapped to absolute roots>. Supply actual values for this dispatch.
     - Verified plan and review inputs from `--builder-inputs`. Record the disposition of each open finding in the builder notes. Skip this when none remain.
     - Quest brief: `.quest/<id>/quest_brief.md`
   - Require the prompt to include:
     - If using Codex path: `Read your instructions: .skills/quest/agents/builder.md`
     - Artifact files have been prepared. Overwrite them directly:
       - `.quest/<id>/phase_02_implementation/pr_description.md`
       - `.quest/<id>/phase_02_implementation/builder_feedback_discussion.md`
       - `.quest/<id>/phase_02_implementation/handoff.json`
     - Do not create Quest artifacts via shell redirection, heredocs, or echo.
     - handoff.json schema: `{"status", "artifacts", "next", "summary"}`
     - End with: `---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY`
     - `NEXT: code_review`
   - Wait for selected tool call to complete
   - Read `.quest/<id>/phase_02_implementation/handoff.json` for status/routing
   - Verify artifacts written (from handoff.artifacts)
   - Apply **Handoff File Polling**: Codex follows the **Codex failure policy**; Claude follows its existing runtime-specific ladder. Missing or invalid Codex artifacts block after the permitted same-settings retry, never become successful text fallback.

3. **Atomic transition:** `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition reviewing --status in_progress --expect-phase building` — if this fails, report the validation error to the user and STOP. Do NOT modify state.json manually.

4. Proceed to Step 5

- **UI work:** see [UI Work Propagation](#ui-work-propagation-cross-cutting--applies-to-every-phase) at the top of this file — the rule is uniform across phases.

### Step 5: Review Phase

1. **Update state:** `status: in_progress`, `last_role: code_review_agent`

2. **Read review config from allowlist:**
   - `review_mode` (default: `auto`)
   - `fast_review_thresholds.max_files` (default: 5)
   - `fast_review_thresholds.max_loc` (default: 300)
   - For the primary workspace use `state.vcs_available` (default true). For each other source workspace, set `vcs_available` locally by checking whether `git -C "<target>" rev-parse --show-toplevel` resolves to that target. A plain directory inside a checkout does not inherit the enclosing repo.
   - Through Step 7 apply Git and no-VCS instructions per workspace. Combine summaries and label paths by workspace for both reviewers, the arbiter and the fixer. Use full review for mixed workspaces. Never let a non-Git owner suppress a target repository’s diff.


3. **Prepare one review scope before dispatch** (including repeat rounds).

   For Git workspaces, run the same helper with `build` instead of `capture`. Supply the same quest directory and every affected Git workspace, including late additions. Reconcile the roots with the approved scope, previous captures and actual edits.

   - Exit 2 lists pending paths and tokens only. Investigate locally using the plan, history and actual builder/fixer actions. Include attributable work even when notes omit it. Exclude unrelated changes, including other work brought in by merges. Check overlaps, recovered starts and divergent history carefully. An overlap can include pre-existing edits in the patch. A `baseline_only` entry means an initial change disappeared with no remaining Git diff. Investigate possible lost work before continuing. Include it only when safe to share and distinguish which edits belong to this quest.
   - Resolve routine cases yourself. Group only genuinely uncertain paths in one question. Wait for an answer even with auto-approval. Never pass pending paths or contents to reviewers. Rerun the same build command with one `--include TOKEN` or `--exclude TOKEN` per pending path. Choices persist for matching changes. Reassess changes or stale answers. On errors stop dispatch and recover, never reuse previous outputs.
   - On exit 0 use the returned absolute paths to `phase_03_review/review_diff.patch` and `review_scope.json` unchanged for both slots, arbiter and fixer. The manifest maps workspace labels to roots. Use `label/path` in findings, fix notes and summaries. Copy the manifest’s `write_scope` for exact deferred matches. If sources change before adjudication, rebuild and repeat review. Never regenerate evidence for only one role.
   - Non-Git targets retain `Changed file list unavailable (no VCS)` and `Diff stats unavailable (no VCS)`. Supply labeled roots, plan and builder/fixer notes to each participant to inspect those sources directly. Omit patch paths only for all-non-Git quests.
   - For auto mode use aggregate `file_count` and `loc` against both thresholds. Use fast only when both are within limits. Use full for mixed, non-Git, binary or baseline-only changes. Keep the existing repeat review coverage.

4. **Invoke Code Reviewers:**

   Run `python3 scripts/quest_state.py --quest-dir .quest/<id> --review-inputs` in `reviewing` before each review round. This also works for completed legacy builds without approval records. Stop on verification failure. Include only verified paths or the legacy gap notice below.

   **If `quest_mode == "solo"`:** Invoke ONLY Reviewer A. Skip Reviewer B entirely. Log: `Code review: dispatched=single (solo mode)` to `.quest/<id>/logs/parallelism.log`.

   **If `quest_mode == "workflow"` (default):** Invoke BOTH Code Reviewers IN PARALLEL.

   Read `models.code-reviewer-a` and `models.code-reviewer-b` from `.quest/<id>/orchestration.json` to determine runtime for each slot. If model is Claude, use Claude runtime; if Codex, use the matrix entrypoint: local Codex subagent in Codex-led sessions, the Codex runner only in Claude-led sessions.

   Two different models review independently for model diversity:
   - **Reviewer A**: dispatched by orchestrator → `.quest/<id>/phase_03_review/review_code-reviewer-a.md`
   - **Reviewer B** (workflow only): dispatched by orchestrator → `.quest/<id>/phase_03_review/review_code-reviewer-b.md`

   **Artifact preparation** (per Handoff File Polling §5): Resolve and prepare:
   - Reviewer A: `review_code-reviewer-a.md`, `review_findings_code-reviewer-a.json`, `handoff_code-reviewer-a.json`
   - Reviewer B: `review_code-reviewer-b.md`, `review_findings_code-reviewer-b.json`, `handoff_code-reviewer-b.json`
   in `.quest/<id>/phase_03_review/` (Reviewer B only in workflow mode).

   **Slot A** (save the following prompt and use the runtime matrix entrypoint; runtime per `models.code-reviewer-a` from `.quest/<id>/orchestration.json`; full and fast modes):
   **Full mode**:
   ```
     You are Code Reviewer A.

     Read your instructions: .skills/quest/agents/code-reviewer.md

     (Optional, full mode only, if needed) Read: .skills/BOOTSTRAP.md, AGENTS.md

     Quest: .quest/<id>/quest_brief.md
     Plan: .quest/<id>/phase_01_plan/plan.md
     Builder notes: .quest/<id>/phase_02_implementation/builder_feedback_discussion.md
     Approved inputs: <verified paths or legacy notice>. Check each open plan finding against the notes and code. Report unresolved issues in normal findings.

     Git evidence: <absolute review_diff.patch> and <absolute review_scope.json>
     Non-Git targets: <each label, absolute root, touched paths and absolute builder/fixer notes paths, or none>

     Review the shared patch and listed files. Use labeled finding paths and the listed `write_scope`.
     For each target without Git, review the implementation directly using the plan, builder notes, optional fix notes, and the source files themselves. Do NOT assume git metadata exists.

     Artifact files have been prepared for you. Overwrite these files directly:
     - .quest/<id>/phase_03_review/review_code-reviewer-a.md
     - .quest/<id>/phase_03_review/review_findings_code-reviewer-a.json
     - .quest/<id>/phase_03_review/handoff_code-reviewer-a.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: fixer (if issues) or null (if clean)
   ```
   **Fast mode**:
   ```
     You are Code Reviewer A.

     Use the canonical findings schema in .skills/quest/agents/code-reviewer.md for this slot.
     Quest: .quest/<id>/quest_brief.md
     Plan: .quest/<id>/phase_01_plan/plan.md
     Builder notes: .quest/<id>/phase_02_implementation/builder_feedback_discussion.md
     Approved inputs: <verified paths or legacy notice>. Check each open plan finding against the notes and code. Report unresolved issues in normal findings.

     Git evidence: <absolute review_diff.patch> and <absolute review_scope.json>
     Non-Git targets: <each label, absolute root, touched paths and absolute builder/fixer notes paths, or none>

     Review the shared patch and listed files. Use labeled finding paths and the listed `write_scope`.
     For each target without Git, review the implementation directly using the plan, builder notes, optional fix notes, and the source files themselves.
     List up to 5 issues, highest severity first.

     Artifact files have been prepared for you. Overwrite these files directly:
     - .quest/<id>/phase_03_review/review_code-reviewer-a.md
     - .quest/<id>/phase_03_review/review_findings_code-reviewer-a.json
     - .quest/<id>/phase_03_review/handoff_code-reviewer-a.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: fixer (if issues) or null (if clean)
   ```

   **Slot B — Codex runtime** (full and fast modes; Codex runner prompt shown for Claude-led entrypoint only. In Codex-led sessions, dispatch this same prompt through a local Codex subagent with the saved model and effort):

   **Full mode**:
   Save this prompt to a file and invoke the **Claude-led runner invocation** above with `--phase code_review --agent code-reviewer-b` (saved model/effort/auth are read by the runner):

   ```text
You are Code Reviewer B.
     Non-interactive rule: do not ask questions and do not return STATUS: needs_human. If details are missing, make explicit assumptions and continue.

     Read your instructions: .skills/quest/agents/code-reviewer.md

     (Optional, full mode only, if needed) Read: .skills/BOOTSTRAP.md, AGENTS.md

     Quest: .quest/<id>/quest_brief.md
     Plan: .quest/<id>/phase_01_plan/plan.md
     Builder notes: .quest/<id>/phase_02_implementation/builder_feedback_discussion.md
     Approved inputs: <verified paths or legacy notice>. Check each open plan finding against the notes and code. Report unresolved issues in normal findings.

     Git evidence: <absolute review_diff.patch> and <absolute review_scope.json>
     Non-Git targets: <each label, absolute root, touched paths and absolute builder/fixer notes paths, or none>

     Review the shared patch and listed files. Use labeled finding paths and the listed `write_scope`.
     For each target without Git, review the implementation directly using the plan, builder notes, optional fix notes, and the source files themselves. Do NOT modify any source code.

     Write ONLY to these review artifact files:
     - .quest/<id>/phase_03_review/review_code-reviewer-b.md
     - .quest/<id>/phase_03_review/review_findings_code-reviewer-b.json
     - .quest/<id>/phase_03_review/handoff_code-reviewer-b.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: fixer (if issues) or null (if clean)
   ```
   **Fast mode**:
   Save this prompt to a file and invoke the **Claude-led runner invocation** above with `--phase code_review --agent code-reviewer-b` (saved model/effort/auth are read by the runner):

   ```text
You are Code Reviewer B.
     Non-interactive rule: do not ask questions and do not return STATUS: needs_human. If details are missing, make explicit assumptions and continue.

     Use the canonical findings schema in .skills/quest/agents/code-reviewer.md for this slot.
     Quest: .quest/<id>/quest_brief.md
     Plan: .quest/<id>/phase_01_plan/plan.md
     Builder notes: .quest/<id>/phase_02_implementation/builder_feedback_discussion.md
     Approved inputs: <verified paths or legacy notice>. Check each open plan finding against the notes and code. Report unresolved issues in normal findings.

     Git evidence: <absolute review_diff.patch> and <absolute review_scope.json>
     Non-Git targets: <each label, absolute root, touched paths and absolute builder/fixer notes paths, or none>

     Review the shared patch and listed files. Use labeled finding paths and the listed `write_scope`.
     For each target without Git, review the implementation directly using the plan, builder notes, optional fix notes, and the source files themselves. Do NOT modify any source code.
     List up to 5 issues, highest severity first.

     Write ONLY to these review artifact files:
     - .quest/<id>/phase_03_review/review_code-reviewer-b.md
     - .quest/<id>/phase_03_review/review_findings_code-reviewer-b.json
     - .quest/<id>/phase_03_review/handoff_code-reviewer-b.json
     Do not create Quest artifacts via shell redirection, heredocs, or echo.

     End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
     NEXT: fixer (if issues) or null (if clean)
   ```
   - **Before issuing the calls**, record the current wall-clock time as `dispatch_start`
   - Issue BOTH calls in the SAME message for parallel execution
   - Wait for BOTH to complete
   - Record the current wall-clock time as `dispatch_end`
   - Read `.quest/<id>/phase_03_review/handoff_code-reviewer-a.json` and `handoff_code-reviewer-b.json`
   - Verify both review files exist (from handoff.artifacts)
   - Apply the **three-tier fallback ladder** from **Handoff File Polling** §6:
     - Claude slot follows the Claude-runtime precedence: runner path applies Tier B (permission escalation via `--add-dir`) for write-boundary/permission failures, then Tier C (retry once for timeout/malformed output, block immediately on auth/CLI failures).
     - Codex slot: apply the **Codex failure policy** from Handoff File Polling, including clean teardown and at most one same-settings artifact retry. No automatic Claude fallback.

   **Per-slot findings gate (fail closed on the contract, fail open on the value):**
   The canonical findings JSON is a hard contract like `handoff.json` — always required, validated per-slot the moment a reviewer returns, never silently repaired by the orchestrator. After reading a slot's `handoff.json` and confirming its review markdown exists, immediately validate **that slot's** findings file (do NOT wait for the merged/adjudicated file in §5):
   - `python3 scripts/quest_review_intelligence.py validate-findings --input .quest/<id>/phase_03_review/review_findings_code-reviewer-<slot>.json`
   - Key the gate off the **exit code and structured `{"ok": ..., "count": ..., "errors": [...]}` payload** — never parse a traceback. A missing, empty (zero-byte), unparsable, or wrong-shape findings file all return `ok: false` + non-zero exit and are treated as a **non-compliant return** for that slot. An explicit `[]` (clean review) is valid and passes.
   - On a non-compliant slot, apply its runtime-specific **Handoff File Polling** policy (Codex failure policy or Claude ladder) with two findings-specific refinements:
     - **The retry is "structure the review you already wrote," not a fresh review.** If a valid prose review exists for the slot (`review_code-reviewer-<slot>.md` is present and non-empty), re-invoke the **same reviewer** with: *"You already wrote `review_code-reviewer-<slot>.md`. Leave it untouched. Emit the structured findings JSON from it into `review_findings_code-reviewer-<slot>.json` (`[]` if clean) and write a fresh `handoff_code-reviewer-<slot>.json` for this slot."* The reviewer transcribes its own prose. The orchestrator MUST NOT hand-author or invent the findings file.
     - **Preserve the written review.** For all runner-dispatched reviewers (Claude, Codex and Antigravity), pass `--artifact-subset findings-only` on the retry. For native Codex, resolve `expected_artifacts_for_role(quest_dir, "code_review", agent, artifact_subset="findings-only")` before preparing files. Only prepare and overwrite `review_findings_code-reviewer-<slot>.json` and `handoff_code-reviewer-<slot>.json`. Require a fresh handoff declaring the repaired findings. Keep the markdown review byte-for-byte intact as input.
     - **Codex recovery keeps the saved runtime and settings.** A findings failure permits only the same-settings artifact repair under the Codex failure policy. Any different runtime requires an explicit user choice; do not silently dispatch Claude. Preserve available prose for the human decision below.
   - **When recovery genuinely fails** (the permitted structure-from-prose retry, and any explicitly chosen further recovery, still yield no valid findings), do not silently drop the slot. Reuse the `needs_human_decision` presentation (Step 5 §6 below) with the prose review attached and the other slot's valid findings surfaced, letting the human choose: proceed with the valid slot and attach the prose as an unstructured backlog note; triage the prose with the human now (explicit, logged as degraded); re-run the slot; or pause. A hard `blocked` state remains only for "user chose pause" or the truly nothing-salvageable case (both slots failed AND no prose). Governing rule: **fail closed on the contract, fail open on the value** — never fabricate structured data, but never discard the human-readable review the reviewer actually wrote.
   - **Findings-compliance logging:** record the per-slot outcome in `context_health.log` using the findings-compliance vocabulary (see the Context health logging format): `findings=found` (valid on first return), `findings=found_retry` (valid after the structure-from-prose retry), `findings=fallback` (valid only after cross-runtime fallback, or after the arbiter fail-open path in §5), or `findings=missing_block` (recovery genuinely failed → human decision / block).
   - **Solo mode:** only Reviewer A ran; validate Reviewer A's slot file with the same gate. There is no Reviewer B slot to validate.

   **Parallelism check (orchestrator-timed):**
   1. Create `.quest/<id>/logs/` directory if it doesn't exist
   2. Append a line to `.quest/<id>/logs/parallelism.log`:
      ```
      Code review: dispatched=concurrent (wall: <dispatch_start>-<dispatch_end>)
      ```
      The wall-clock duration covers both agents. Since both calls are issued in the same message, they run concurrently by construction. Agent self-reported timestamps are unreliable and must NOT be used for parallelism verification.

5. **Adjudicate (workflow) or merge (solo), then build decisions backlog:**

   Both per-slot findings files have already passed the **per-slot findings gate** (§4). This stage produces the phase-level canonical `review_findings.json`, then runs `validate-findings` + `build-backlog` unchanged.

   **Workflow mode — review-arbiter REPLACES `merge-findings`:** the arbiter judges each finding's truth against the diff; deterministic `build-backlog` still classifies the survivors.
   - **Skip the arbiter ONLY when both reviewers returned empty (`[]` / `[]`)** — use the deterministic `merge-findings` passthrough below (it yields `[]`). Otherwise (any non-empty slot), **always run the arbiter**, including the asymmetric case (A clean, B found N) that is the primary reason this role exists. Do not try to detect "identical non-empty findings".
   - **Arbiter invocation** (mirrors the plan-arbiter `.next` staging pattern in Step 3 §5):
     - Read `models.review-arbiter` from `.quest/<id>/orchestration.json`; invoke through the corresponding runtime.
     - Before each attempt, remove stale scratch artifacts: `.quest/<id>/phase_03_review/review_findings.json.next`, `.quest/<id>/phase_03_review/review_backlog.json.next`.
     - **Artifact preparation** (per Handoff File Polling §5): prepare `review_arbiter_verdict.md.next`, `review_findings.json.next`, and `handoff_review-arbiter.json` in `.quest/<id>/phase_03_review/`. The canonical `review_findings.json` / `review_arbiter_verdict.md` are NOT prepared or truncated; publish the `.next` files only after validation succeeds.
     - Give the arbiter the same evidence as the reviewers, including the non-Git notes where applicable. Never substitute a summary.
     - Prompt (paths only, no embedded artifact content):
       ```
       You are the Review Arbiter Agent.

       Read your instructions: .skills/quest/agents/review-arbiter.md

       Quest brief: .quest/<id>/quest_brief.md
       Plan: .quest/<id>/phase_01_plan/plan.md
       Reviewer A findings: .quest/<id>/phase_03_review/review_findings_code-reviewer-a.json
       Reviewer B findings: .quest/<id>/phase_03_review/review_findings_code-reviewer-b.json
       Git evidence: <absolute review_diff.patch> and <absolute review_scope.json>
       Non-Git targets: <each label, absolute root, touched paths and absolute builder/fixer notes paths, or none>
       Use labeled finding paths and the listed `write_scope`. Inspect non-Git targets directly using the same notes.

       Artifact files have been prepared for you. Overwrite these files directly:
       - .quest/<id>/phase_03_review/review_arbiter_verdict.md.next
       - .quest/<id>/phase_03_review/review_findings.json.next
       - .quest/<id>/phase_03_review/handoff_review-arbiter.json
       Do not create Quest artifacts via shell redirection, heredocs, or echo.
       End with: ---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY
       NEXT: fixer (issues remain) or null (nothing actionable survived)
       ```
     - Wait for the runtime; read `.quest/<id>/phase_03_review/handoff_review-arbiter.json`; apply Handoff File Polling precedence and the three-tier ladder. Log a `context_health.log` line for `(phase=code_review, agent=review-arbiter)`.
     - Validate the arbiter's scratch findings before any canonical publish:
       - `python3 scripts/quest_review_intelligence.py validate-findings --input .quest/<id>/phase_03_review/review_findings.json.next`
     - **Arbiter failure → fail open to deterministic merge (Q4):** if the arbiter fails (block, missing/unparsable handoff after the ladder, or `validate-findings` on `.next` still fails) after its permitted recovery (Codex: one eligible same-settings artifact retry, no automatic cross-runtime attempt), FALL OPEN to the deterministic `merge-findings` union below. **Delete `handoff_review-arbiter.json`** so the Step 6 completion safety check does not mistake a failed-open run's leftover `complete` handoff for a trustworthy arbiter verdict (the canonical findings now come from the deterministic merge, so the per-reviewer signal must apply). Log the degradation and surface a one-line degraded note to the user (`Review arbiter unavailable — fell back to deterministic merge-findings union for this round`), record `findings=fallback` for the phase in `context_health.log`. The fallback still runs `validate-findings` + `build-backlog` afterward (fail open on the value, NOT around the gates).
     - On arbiter success: publish atomically only after `validate-findings` on `.next` passes:
       - `os.replace(".quest/<id>/phase_03_review/review_arbiter_verdict.md.next", ".quest/<id>/phase_03_review/review_arbiter_verdict.md")`
       - `os.replace(".quest/<id>/phase_03_review/review_findings.json.next", ".quest/<id>/phase_03_review/review_findings.json")`
     - **Auto-approve:** `auto_approve_phases.code_review` is `true` by default. When approved-without-human-response, **communicate the arbiter's A-vs-B coverage summary (agreed / A-only / B-only / dismissed-with-reason) and continue** — do not block waiting. The human-gated decision point applies only when auto-approve is off or a `needs_human_decision` item exists.

   **Deterministic merge passthrough (solo mode, dual-empty skip, or arbiter fail-open):**
   - Workflow mode (dual-empty skip OR arbiter fail-open):
     - `python3 scripts/quest_review_intelligence.py merge-findings --inputs .quest/<id>/phase_03_review/review_findings_code-reviewer-a.json .quest/<id>/phase_03_review/review_findings_code-reviewer-b.json --output .quest/<id>/phase_03_review/review_findings.json`
   - Solo mode (single reviewer = nothing to adjudicate; the arbiter is skipped, mirroring plan-phase solo):
     - `python3 scripts/quest_review_intelligence.py merge-findings --inputs .quest/<id>/phase_03_review/review_findings_code-reviewer-a.json --output .quest/<id>/phase_03_review/review_findings.json`

   **Then, unchanged for all paths (arbiter publish, dual-empty skip, solo, or fail-open):**
   - Validate the canonical phase-level findings:
     - `python3 scripts/quest_review_intelligence.py validate-findings --input .quest/<id>/phase_03_review/review_findings.json`
   - Build canonical review backlog (decision stage):
     - `python3 scripts/quest_review_intelligence.py build-backlog --findings .quest/<id>/phase_03_review/review_findings.json --output .quest/<id>/phase_03_review/review_backlog.json`
   - Fixer intake is restricted to backlog entries with decision:
     - `fix_now`
     - `verify_first`
   - Deferred backlog handling:
     - For entries with decision `defer`, append to `.quest/backlog/deferred_findings.jsonl` with lineage fields using `append-deferred`
     - (The review-arbiter additionally persists dismissed findings + rationale to a separate `.quest/backlog/dismissed_findings.jsonl` log — NOT the deferred reservoir, so dismissed findings are never rescanned as deferred work; see `review-arbiter.md`.)

6. **Route after decisions stage:**
   - **Safety check (re-anchored to the arbiter verdict — Q5):** In workflow mode, when the arbiter **ran and produced a trustworthy verdict**, the **arbiter's** verdict is the authoritative signal: if the arbiter handoff has `next: "fixer"` but the canonical backlog has no `fix_now`/`verify_first` items, warn the user: "Review arbiter flagged issues but canonical backlog is empty — review findings may be incomplete." In that case per-reviewer `next` hints are **diagnostic-only**. **When there is no trustworthy arbiter verdict — solo mode (no review-arbiter role), the workflow dual-empty fast path (`[]` / `[]`), OR the arbiter fail-open path (fell back to deterministic `merge-findings`) — the per-reviewer check applies instead:** if any reviewer handoff has `next: "fixer"` but the backlog has no actionable items, raise the same warning against the per-reviewer signal (the fail-open path has no arbiter verdict to anchor on, so reviewer hints must NOT be treated as diagnostic-only there). In all cases ask the user how to proceed (re-review or manually inspect and repair the findings/handoffs). Do not auto-transition to fixing with an empty actionable backlog, and do not offer `accept as-is` unless an explicit waiver path is added to the validator contract.
   - If `review_backlog.json` contains any `fix_now` or `verify_first` item:
     - Transition atomically: `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition fixing --status in_progress --expect-phase reviewing`
     - Proceed to Step 6
   - If `review_backlog.json` contains any `needs_human_decision` item (even with no `fix_now`/`verify_first`):
     - Present `needs_human_decision` items to the user and ask how to proceed (fix now, defer with rationale, or explicitly reclassify the items so the backlog no longer requires human decision)
     - Do not auto-complete while `needs_human_decision` items exist
   - If no actionable items and no `needs_human_decision` items remain:
     - Transition atomically: `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition complete --status complete --expect-phase reviewing`
     - Proceed to Step 7

- **UI work:** see [UI Work Propagation](#ui-work-propagation-cross-cutting--applies-to-every-phase) at the top of this file — the rule is uniform across phases.

### Step 6: Fix Phase

**Read allowlist:** `gates.max_fix_iterations` (default: 3)

**Solo override:** `solo.max_fix_iterations` (default: 2)

**Solo mode cap:** If `quest_mode == "solo"`, cap `max_fix_iterations` at `min(solo.max_fix_iterations, gates.max_fix_iterations)`.

**Gate check:**
- Read `auto_approve_phases.fix_loop` from allowlist
- If false: Ask user "Code review found issues. Proceed with fixes?"

**Loop:**

1. **Update state:** `phase: fixing`, `fix_iteration += 1`, `last_role: fixer_agent`

2. **Invoke Fixer** (entrypoint selected from runtime matrix):
   - Read `models.fixer` from `.quest/<id>/orchestration.json`.
   - If fixer runtime is Codex, invoke through the matrix entrypoint: local Codex subagent in Codex-led sessions, the Codex runner only in Claude-led sessions.
   - If fixer model is Claude, invoke through the Quest Claude runner under either orchestrator.
   - Run the fixer from `source_workspace_root`. If this quest uses a separate worktree, source fixes happen there while `.quest/<id>/...` artifacts remain in the original repo root.
   - Prompt: Reference file paths only, do not embed content:
     - Capture inputs: <absolute scripts/quest_review_scope.py path as scope_helper>, <absolute quest_dir>, <workspace labels mapped to absolute roots>. Supply actual values for this dispatch.
     - Code review A: `.quest/<id>/phase_03_review/review_code-reviewer-a.md`
     - Code review B: `.quest/<id>/phase_03_review/review_code-reviewer-b.md`
     - Decisions backlog: `.quest/<id>/phase_03_review/review_backlog.json`
     - Git evidence: <absolute review_diff.patch> and <absolute review_scope.json> from this review. Resolve labeled paths with that manifest.
     - Non-Git targets: <each label, absolute root, touched paths and absolute builder/fixer notes paths, or none>
     - Capture any newly added workspace before editing it as in Step 4.
     - Quest brief: `.quest/<id>/quest_brief.md`
     - Plan: `.quest/<id>/phase_01_plan/plan.md`
     - Builder notes: `.quest/<id>/phase_02_implementation/builder_feedback_discussion.md`
   - **Artifact preparation** (per Handoff File Polling §5): Resolve and prepare `review_fix_feedback_discussion.md` and `handoff_fixer.json` in `.quest/<id>/phase_03_review/`.
   - Require the prompt to include:
     - If using Codex path: `Read your instructions: .skills/quest/agents/fixer.md`
     - Write ONLY to these artifact files (source code changes go through normal edits):
       - `.quest/<id>/phase_03_review/review_fix_feedback_discussion.md`
       - `.quest/<id>/phase_03_review/handoff_fixer.json`
     - Implement only backlog entries with decisions `fix_now` and `verify_first`
     - Do not create Quest artifacts via shell redirection, heredocs, or echo.
     - handoff.json schema: `{"status", "artifacts", "next", "summary"}`
     - End with: `---HANDOFF--- STATUS/ARTIFACTS/NEXT/SUMMARY`
     - `NEXT: code_review`
   - Wait for selected tool call to complete
   - Read `.quest/<id>/phase_03_review/handoff_fixer.json` for status/routing
   - Apply **Handoff File Polling**: Codex follows the **Codex failure policy**; Claude follows its existing runtime-specific ladder. Missing or invalid Codex artifacts block after the permitted same-settings retry, never become successful text fallback.

3. **Clear stale handoff files:** Delete any existing `handoff_code-reviewer-a.json` (and `handoff_code-reviewer-b.json` and `handoff_review-arbiter.json` if workflow mode) in `.quest/<id>/phase_03_review/` to prevent stale data from the previous review iteration being read when the reviewers/arbiter are re-invoked. (Clearing the arbiter handoff also stops a prior round's `complete` verdict from being mistaken for this round's when the arbiter is skipped or falls open.)

4. **Atomic transition:** `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition reviewing --status in_progress --expect-phase fixing` — if fails, report to user and STOP. Do NOT modify state.json manually.

5. **Rebuild the complete review scope and re-invoke Code Reviewers** (same dispatch rules as Step 5 — solo dispatches only Reviewer A, workflow dispatches both)

6. **Rebuild decisions backlog and enforce loop bounds:**
   - Re-run Step 5 decisions stage (merge findings -> validate -> build `review_backlog.json` + alias).
   - If backlog has no `fix_now`/`verify_first` items:
     - Transition atomically: `python3 scripts/quest_state.py --quest-dir .quest/<id> --transition complete --status complete --expect-phase reviewing`
     - Proceed to Step 7
   - If actionable items remain:
     - If `fix_iteration < max_fix_iterations`: loop back to step 1
     - If `fix_iteration >= max_fix_iterations`:
       - Rebuild backlog using at-cap policy (`--at-loop-cap`)
       - Convert remaining findings to `defer` (accepted debt rationale) or `needs_human_decision`
       - Append `defer` entries to `.quest/backlog/deferred_findings.jsonl`
       - Warn user, ask to proceed manually or accept remaining items as deferred debt

- **UI work:** see [UI Work Propagation](#ui-work-propagation-cross-cutting--applies-to-every-phase) at the top of this file — the rule is uniform across phases.

### Step 7: Complete

1. **Update state:** `phase: complete`, `status: complete`

2. **Celebration behavior (read `quest_completion.on_complete` from allowlist; default `celebrate`):**
   `on_complete` controls **only the prompt and the animation**. Every path
   still continues through step 4 onward (journal + summary + archive) — the
   quest always journals, summarizes, and archives regardless of this setting.
   - **`celebrate`** (default): skip the prompt and proceed directly to step 3 (run the celebration animation), then step 4 (journal + summary + archive).
   - **`ask`**: Prompt "Quest is complete! What would you like to do?"
     - **Celebrate!** — proceed to step 3 (run the celebration animation), then step 4
     - **Skip celebration** — go straight to step 4 (journal + summary + archive, no animation)
   - **`archive_silent`**: skip the prompt and skip the animation; go straight to step 4 (journal + summary + archive). No celebration.
   - In non-interactive / CI environments: honor `archive_silent` (no animation); for `ask` or `celebrate`, run the celebration automatically. All paths still archive.

3. **Run celebration (skill-first):**
   - Invoke the `celebrate` skill and provide the quest ID/path so it reads artifacts and renders rich markdown directly in the assistant response
   - The user-visible celebration is required whenever `on_complete` is `celebrate`, the user chooses `Celebrate!`, or the user explicitly asks to celebrate
   - Do not treat a generated journal entry, persisted celebration markdown file, command output, or artifact link as a substitute for showing the celebration in chat
   - Render the celebration before final archive-only status, PR creation, PR shepherding, cleanup, or any other requested post-Quest follow-through
   - If `archive_silent` is configured or the user explicitly chooses `Skip celebration`, say the celebration was intentionally skipped
   - Do NOT call the Python celebration script from this step in interactive agent flows
   - Optional fallback (non-interactive/runtime-only): `python3 scripts/quest_celebrate/celebrate.py --quest-dir .quest/<id> --style epic || true`
   - This step is fire-and-forget: if celebration fails, quest completion continues

4. **Show summary** (before archiving — quest directory still exists):
    - Quest ID
    - Files changed
      - If any target uses Git, report the final reviewed `review_scope.json` workspace-qualified paths, aggregate file count and LOC, even when the owner has no Git.
      - Also summarize each non-Git target from notes. Use `Changed source file list unavailable (no VCS)` only for targets without a known list. Always list quest artifact paths from the handoffs and state.
    - Total iterations (plan + fix, from `state.json`)
    - Parallel execution stats (read from `.quest/<id>/logs/parallelism.log` if it exists — show each line)
    - Location of artifacts (will be archived to `.quest/archive/<id>/`)
    - Location of journal entry (will be created next)
    - If `branch_mode == "worktree"` and `worktree_path` exists, remind the user that the implementation branch lives in that worktree and cleanup is manual via `git worktree remove <worktree_path>`

6. **Context health report:**
   If `.quest/<id>/logs/context_health.log` exists, display it in full:

   ```
   Context Health (handoff.json compliance):
   ---
   <contents of context_health.log, one line per agent>
   ---
   ```

   Then display a brief reflection, split by runtime and role:
   - Count entries with `source=handoff_json` vs `source=text_fallback`
   - Split by runtime using the `runtime=claude|codex` field from each log line
   - Runtime counts must come from logged runtime values only; do not infer runtime from role names.
   - Also split by role instance using `(phase, agent)` pairs (do NOT key by `agent` alone):
     - Planner = `(phase=plan, agent=planner)`
     - Plan Review Slot A = `(phase=plan_review, agent=plan-reviewer-a)`
     - Plan Review Slot B = `(phase=plan_review, agent=plan-reviewer-b)`
     - Arbiter = `(phase=plan_review, agent=arbiter)`
     - Builder = `(phase=build, agent=builder)`
     - Code Review Slot A = `(phase=code_review, agent=code-reviewer-a)`
     - Code Review Slot B = `(phase=code_review, agent=code-reviewer-b)`
     - Review Arbiter = `(phase=code_review, agent=review-arbiter)`
     - Fixer = `(phase=fix, agent=fixer)`
   - For each role instance, report `X/Y` where:
     - `Y` = total observed invocations for that exact `(phase, agent)` pair in the log
     - `X` = observed invocations for that exact `(phase, agent)` pair with `source=handoff_json`
   - If a role/runtime did not run in this quest, display `0/0 (n/a)` instead of implying failure
   - Display:
     ```
     Handoff.json compliance:
       Claude agents: <N>/<total> (<percentage>%)
       Codex agents:  <N>/<total> (<percentage>%)
       Overall:       <N>/<total> (<percentage>%)

     Role-level compliance:
       Planner (<runtime>): <X>/<Y> (<percentage or n/a>)
       Plan Review Slot A (<runtime>): <X>/<Y> (<percentage or n/a>)
       Plan Review Slot B (<runtime>): <X>/<Y> (<percentage or n/a>)
       Arbiter (<runtime>): <X>/<Y> (<percentage or n/a>)
       Builder (<runtime>): <X>/<Y> (<percentage or n/a>)
       Code Review Slot A (<runtime>): <X>/<Y> (<percentage or n/a>)
       Code Review Slot B (<runtime>): <X>/<Y> (<percentage or n/a>)
       Review Arbiter (<runtime>): <X>/<Y> (<percentage or n/a>)
       Fixer (<runtime>): <X>/<Y> (<percentage or n/a>)
     ```
   - For codex-only quests, explicitly show `Claude agents: 0/0 (n/a)` if no Claude entries exist.
   - **Claude transport snapshot (only when `transport=` entries exist — Claude roles ran through the runner; omit the block otherwise):** count `transport=` values across the log and read the downgrade flag from `.quest/<id>/orchestration.json`:
     ```
     Claude transport:
      background-agent: <N>    bridge: <N>    legacy downgrade flag: <yes/no per claude_transport_downgraded>
     ```
   - If overall compliance is 100%:
     "All agents wrote handoff.json. Orchestrator routed via structured handoff files throughout."
   - If compliance is 75-99%:
     "Most agents complied. <list non-compliant agents>. Consider tweaking instructions for those agents."
   - If compliance is 50-74%:
     "Mixed compliance. Investigate non-compliant agents. Check role instructions and current-attempt artifact failures."
   - If compliance is <50%:
      "Low compliance -- discard approach is not effective. Recommend upgrading to run_in_background: true."

6. **Create quest journal entry and archive** (automated via script):
    ```bash
    python3 scripts/quest_complete.py --quest-dir .quest/<id>
    ```
    This script handles all of the following automatically:
    - Runs a best-effort parked background-agent sweep with `python3 scripts/quest_claude_bg_run.py --sweep quest-<id>-` before archive
    - Creates `docs/quest-journal/<slug>_<YYYY-MM-DD>.md` with quest metadata, summary, files changed, iterations, agent credits, and an embedded `celebration_data` JSON block (for future `/celebrate` replay)
    - Inserts a row at the top of `docs/quest-journal/README.md` index table
    - Moves `.quest/<id>/` to `.quest/archive/<id>/`

    The script reads all quest artifacts (state.json, handoff files, quest_brief.md, plan.md, reviews) and computes quality tier, achievements, and metrics automatically.

    Resolve any owner conflict before proceeding. For other script failures, fall back to manual creation in the owner:
    - Write journal entry manually following the format in existing entries
    - Move quest directory to archive manually
    - For abandon/manual cleanup, run `python3 scripts/quest_claude_bg_run.py --sweep quest-<id>-` before leaving or deleting quest artifacts so deliberately parked Claude background sessions do not leak.

    **Idea file cleanup** (manual, after script runs):
    - If quest originated from an idea file:
      - Quote the original idea content under "This is where it all began..."
      - Remove the idea file (e.g., `ideas/my-idea.md`)
      - Add a `done` row to `ideas/README.md` index: `| done | ~~idea-slug~~ | One-line pitch. See [journal](../docs/quest-journal/slug_date.md). |`

7. **Verify archival:**
    - Confirm `.quest/archive/<id>/` exists
    - Confirm `.quest/<id>/` no longer exists
    - `.quest/` root should only contain active quests, `archive/`, and `audit.log`

8. **Next steps suggestion:**
    ```
    For each Git target: Consult the reviewed patch and file list before staging changes in each workspace.
    If no VCS: Review files directly and initialize git only if you want versioned follow-up work
    ```
    - **Draft PR:** use `.skills/pr-assistant/SKILL.md` (preserve any existing bot-managed PR sections when editing PR body)
    - **PR review gate:** post an explicit review comment on the draft/ready PR, then merge only after NIT filtering using `AGENTS.md` rubric (readability-first, KISS/YAGNI/SRP/DRY, simple robust over complex elegance, avoid mocking-hell)

9. **Context reset suggestion:**
    ```
    Quest complete. Consider running /clear before your next quest to reset context.
    ```

10. **Check for Quest updates:**
   Use the absolute `installation_root` and `owner_root` from startup or resume. Set `layout=embedded` only for a known installation at the originating repository root. Skip source checkouts, parent installations, external installations and uncertain layouts. Never infer the owner from the working directory or check a secondary target, even if it has its own version file.

   Capture the single status below as `update_status`. Only `available` warrants an offer. On any other result or error, finish quietly.

   ```bash
   update_reply=
   update_status=$(bash "$installation_root/scripts/quest_update_check.sh" "$owner_root" "${layout:-unknown}") || update_status=skipped
   printf '%s\n' "$update_status"
   ```

   Ask in chat, “Quest update available. Update Quest in <owner path> from main now?” Start with an empty `update_reply` for this offer. Set it to `yes` only for a clear affirmative reply to this question. Build approval, auto-approval and previous replies never count. With no reply or an unclear answer, leave Quest unchanged. On refusal, confirm the update was skipped and stop.

   After consent, run this once. In a new shell, use this offer’s paths, layout, status and confirmed reply. Keep the installer's separate migration prompts. Report refusal or failure and stop. Never retry or use `--force`.

   ```bash
   if [[ "${update_status:-}" == available && "${update_reply:-}" == yes &&
         "${layout:-}" == embedded && "$owner_root" -ef "$installation_root" ]]; then
     (
       cd -- "$owner_root" || exit 1
       [[ "$(git rev-parse --show-toplevel)" -ef "$PWD" ]] || exit 1
       bash ./scripts/quest_installer.sh --branch main
     )
   fi
   ```

---

## Q&A Loop Pattern (Claude runtime only in normal operation)

Normal rule:
- Codex paths do not enter direct human Q&A. Apply the Codex failure policy: artifact-only retry once after clean teardown, otherwise block without changing runtime or settings.
- Human Q&A is used when a Claude runtime role returns `STATUS: needs_human` (runner-invoked Claude).

If a Claude role returns `STATUS: needs_human`:

1. Extract questions from the response (text before `---HANDOFF---`) -- this is an intentional, bounded content read for human interaction, similar to Step 3.5
2. Present questions to user
3. Collect answers
5. For runner-invoked Claude on `transport=background-agent`, use the same-session relay:
   - Read the runner JSON `session_id` and `questions` fields.
   - Persist the parked session id in `.quest/<id>/state.json` before waiting for the human answer, via the state helper (never hand-edit state.json): `python3 scripts/quest_state.py --quest-dir .quest/<id> --parked-bg-session '{"agent": "<role>", "phase": "<phase>", "iteration": <n>, "session_id": "<session_id>", "short_id": "<short_id>"}'`
   - Write the human answer to an answer file under `.quest/<id>/logs/`.
   - Resume with the SAME role arguments as the original invocation (the runner requires them): `python3 scripts/quest_claude_runner.py --quest-dir .quest/<id> --phase <phase> --agent <role> --iter <n> --prompt-file <original prompt file> --handoff-file <original handoff path> --transport background-agent --resume <session_id> --answer-file <answer_file>` using the same artifact paths.
   - If resume reports `result_kind: model_rejected`, `result_kind: pin_mismatch`, or `status: effort_rejected`, follow the terminal handling above and retain the parked marker with its original parent session id. These configuration blocks skip both session-id replacement and final marker cleanup below; resume after explicit resolution or deliberately abandon the session first.
   - If the resumed runner JSON reports a new `session_id`, update the parked session id (rerun the `--parked-bg-session` command with the new id) because `claude --bg --resume` forks to a new background session.
   - When the role finally returns `complete` or `blocked`, clear the parked marker: `python3 scripts/quest_state.py --quest-dir .quest/<id> --clear-parked-bg-session`
   - Cap repeated questions for one role at 3 loops. At the cap, deliberately abandon the parked session BEFORE routing to blocked — otherwise the marker and the live session survive forever and the cold-restart check re-enters this same capped relay on every resume: run `python3 scripts/quest_claude_bg_run.py --sweep <session name> --sweep-include-active`, then `python3 scripts/quest_state.py --quest-dir .quest/<id> --clear-parked-bg-session`, then route to blocked with the last question in the summary.
5b. For runner-invoked Claude on `transport=bridge` there is no session to resume (`claude --print` is stateless; the runner rejects `--resume` on the bridge). Re-invoke the same role via the runner with the human's answers appended to the prompt file, same artifact paths — a fresh dispatch carrying the answers, not a continuation.
6. Repeat until agent returns `complete` or `blocked`; do not sweep a deliberately parked session while waiting for the human answer.

Every pass through this loop produces its own `context_health.log` line carrying `status=needs_human` (the runner writes it automatically). This is the measurement feed for `ideas/2026-07-05-bg-claude-ask-policy-relaxation.md` — skipping it makes the ask-policy decision unanswerable.

---

## State File Format

`.quest/<id>/state.json`:

```json
{
  "quest_id": "feature-x_2026-02-02__1430",
  "slug": "feature-x",
  "phase": "plan | plan_reviewed | presenting | presentation_complete | building | reviewing | fixing | complete",
  "status": "pending | in_progress | complete | blocked",
  "vcs_available": true,
  "branch": "quest/feature-x",
  "branch_mode": "branch | worktree | none",
  "worktree_path": "/absolute/path/to/worktree or null",
  "plan_iteration": 2,
  "fix_iteration": 0,
  "last_role": "arbiter_agent",
  "last_verdict": "approve | iterate",
  "parked_bg_session": {
    "agent": "planner",
    "phase": "plan",
    "iteration": 1,
    "session_id": "11111111-1111-1111-1111-111111111111",
    "short_id": "abc12345",
    "updated_at": "2026-02-02T14:44:00Z"
  },
  "created_at": "2026-02-02T14:30:00Z",
  "updated_at": "2026-02-02T14:45:00Z"
}
```

---

## Subagent Prompt Patterns

### Agent-to-Tool Mapping

| Role | Per-quest model key | Runtime |
|------|---------------------|---------|
| Planner | `models.planner` | Claude runtime or Codex per config |
| Plan Reviewer A | `models.plan-reviewer-a` | Claude runtime or Codex per config |
| Plan Reviewer B | `models.plan-reviewer-b` | Claude runtime or Codex per config |
| Arbiter | `models.arbiter` | Claude runtime or Codex per config |
| Builder | `models.builder` | Codex or Claude runtime per config |
| Code Reviewer A | `models.code-reviewer-a` | Claude runtime or Codex per config |
| Code Reviewer B | `models.code-reviewer-b` | Claude runtime or Codex per config |
| Review Arbiter | `models.review-arbiter` | Claude runtime or Codex per config |
| Fixer | `models.fixer` | Codex or Claude runtime per config |

All role-to-model assignments are read from `.quest/<id>/orchestration.json` → `models` for the active quest. `.ai/allowlist.json` → `models` is consulted only at quest startup as the repo-configured default source the chooser pre-fills; omitted keys are filled by the generated `DEFAULT_MODELS` in `scripts/quest_runtime/orchestration.py`. Once `orchestration.json` exists, dispatch must stop on missing active-role model keys or active-role model keys that are not non-empty strings instead of falling back. **Model diversity** in review phases gives independent perspectives from different model families. If roles are executed through Codex-backed tools, runtime attribution in `context_health.log` must record `codex`.

### Codex Runtime Prompt Pattern

**IMPORTANT:** Keep Codex prompts SHORT. Point to files, let Codex read them. Prefer the context digest over full docs. Use this prompt content with the selected Codex entrypoint: local Codex subagent for Codex-led sessions, the Codex runner only for Claude-led sessions.

```markdown
You are the <ROLE>.

Read your instructions: .skills/quest/agents/<role>.md

Optional (full mode only, if needed): .skills/BOOTSTRAP.md, AGENTS.md

Quest brief: .quest/<id>/quest_brief.md
<other relevant files as paths>

<specific task instruction>

Write output to: .quest/<id>/<path>
Write handoff file to: .quest/<id>/<phase>/handoff.json

When done, output:
---HANDOFF---
STATUS: complete | needs_human | blocked
ARTIFACTS: <files written>
NEXT: <next role or null>
SUMMARY: <one line>
---
```

**Why short prompts?**
- Codex has file access — it can read what it needs
- Large inline prompts cause timeouts and context issues
- Agents should do **targeted** exploration guided by the quest brief/plan (avoid full-repo inventory)
- The digest captures stable context and reduces repeated reads

---

## Performance: Codex Runtime Latency

Codex runtime calls can be slower when each run must:
1. Read multiple files (role instructions, digest, quest brief, plan)
2. Analyze the content
3. Write output file

**To speed up Codex reviews**, use the allowlist review controls:
- `review_mode: fast` → shorter prompts, max 5 bullets
- `review_mode: auto` → fast for small diffs, full for large
- `review_mode: full` → always full context
- `fast_review_thresholds` → tune size cutoff

**Simplification options:**
- Use the context digest instead of full docs
- Remove "Read your instructions:" and give inline instructions instead
- Ask for bullet points instead of full review

**Example minimal prompt for a Claude-led Codex runner entrypoint:**
Save the following to the prompt file and use `role --phase plan_review --agent plan-reviewer-b` with the shared invocation above:

```text
Read .skills/quest/agents/plan-reviewer.md.
Review <quest-dir>/phase_01_plan/plan.md against <quest-dir>/quest_brief.md.
Current plan identity: plan_iteration=<integer>; user_replan_generation=<integer|null>.
List any issues (max 5 bullets). Write review_plan-reviewer-b.md and
handoff_plan-reviewer-b.json in <quest-dir>/phase_01_plan/.
End with: ---HANDOFF--- STATUS: <actual-status> ARTIFACTS: <quest-dir>/phase_01_plan/review_plan-reviewer-b.md NEXT: arbiter SUMMARY: <one-line-result>
```

In a Codex-led session, use the same short prompt with the local Codex subagent entrypoint and apply the saved model and effort.

**Tradeoff:** Simpler prompts = faster but less thorough review.

---

## Error Handling

- If an agent fails to produce a handoff: apply its runtime-specific failure policy and log the error. Codex requires validated current-attempt artifacts.
- If a runner-invoked Claude role times out: retry once; if it times out again, treat the step as blocked and surface the timeout
- If a runner-invoked Claude role fails due to CLI/auth/environment problems: block immediately and tell the user how to repair the local Claude transport (see docs/guides/quest_setup.md)
- If a runner-invoked Claude role fails with malformed output or missing handoff: retry once with a strict reminder, then use text handoff fallback if possible; otherwise block
- If Codex fails: apply the **Codex failure policy**, including cleanup before one eligible artifact retry. Timeout/auth/model/rate-limit failures block; never silently change runtime, settings or billing.
- If max iterations reached: Stop, show current state, ask user for guidance
- If artifact file missing after agent run: apply its runtime-specific policy. Never fabricate canonical findings or substitute response text for required Codex artifacts.

---

## Utility Commands

**`/quest status`** — List all quests with their current phase

**`/quest status <id>`** — Show detailed status for a specific quest

**`/quest allowlist`** — Display current allowlist configuration
