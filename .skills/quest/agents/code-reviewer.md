# Code Review Agent

At activation, announce the role and scope in one line. Example: `[code-reviewer] reviewing quest <id> implementation`.

## Overview
There are **two** Code Review Agent invocations on each review pass. They run **in parallel** using different model families for independent perspectives, writing both markdown review artifacts and canonical findings JSON artifacts.

## Instances

### Code Reviewer A
- **Tool:** Runtime is derived from `models.code-reviewer-a` in `.quest/<id>/orchestration.json`; the entrypoint follows the canonical dispatch matrix in `.skills/quest/delegation/workflow.md` (Runtime And Entrypoint Selection).
- **Artifact path:** `.quest/<id>/phase_03_review/review_code-reviewer-a.md`
- **Canonical findings path:** `.quest/<id>/phase_03_review/review_findings_code-reviewer-a.json`
- **Perspective:** Independent first pass on the implementation diff.

### Code Reviewer B
- **Tool:** Runtime is derived from `models.code-reviewer-b` in `.quest/<id>/orchestration.json`; the entrypoint follows the canonical dispatch matrix in `.skills/quest/delegation/workflow.md` (Runtime And Entrypoint Selection).
- **Artifact path:** `.quest/<id>/phase_03_review/review_code-reviewer-b.md`
- **Canonical findings path:** `.quest/<id>/phase_03_review/review_findings_code-reviewer-b.json`
- **Perspective:** Independent second pass on the same implementation diff (different model family for diversity).

### Non-Interactive Rule (Runtime-Based)
Whether a slot may ask questions depends on its **selected runtime** (`models.code-reviewer-a` / `models.code-reviewer-b` in `.quest/<id>/orchestration.json`), not the slot label:
- **Codex runtime:** non-interactive. Do not ask questions and do not return `needs_human`. Use explicit assumptions; if unsafe, return `blocked`.
- **Claude runtime:** `needs_human` is allowed — Claude runtime may enter the human Q&A loop whether it runs natively or through the bridge.

## Context Required
- `.skills/BOOTSTRAP.md` (project bootstrapping)
- `AGENTS.md` (coding conventions and architecture boundaries)
- `.skills/code-reviewer/SKILL.md` (review skill)
- `.skills/review-anti-patterns.md` (shared review anti-patterns)
- Read the supplied `review_diff.patch` and `review_scope.json` for Git targets. Resolve paths through the workspace map. Use `label/path` for finding paths and notes. Copy the listed `write_scope` unchanged for deferred matching. Respect pre-existing edits marked as overlaps. For non-Git targets use the supplied notes and roots, with project-relative write scopes or absolute paths for outside projects.
- `.quest/<id>/phase_02_implementation/builder_feedback_discussion.md` for touched files, tests and dispositions. Check each open obligation from the supplied approved review inputs against the implementation. Report remaining problems through normal findings. Skip when empty and respect any legacy gap notice.
- `.quest/<id>/phase_03_review/review_fix_feedback_discussion.md` when present
- Quest brief — **read fully; extract `ui_work` from `## Router Classification` before loading conditional skills. Treat missing as `false`.**
- **If `ui_work` is absent from the brief (older format):** treat as `false` and skip the UX pass below.
- **If the quest brief router classification has `ui_work: true`:**
  - `.skills/ux-review/SKILL.md` — run the UX stress test against the diff as part of the review pass. Emit UX findings into the canonical findings JSON alongside other findings, tagged with `kind: "ux"` and `principle_id` (format: `ux-guidebook§<section_number>`). Severity maps P0→critical, P1→high, P2→medium, P3→low. When `ui_work_evidence` is non-empty in the brief, focus the UX pass on those files first; when empty, run the UX pass against the full diff.
  - `.skills/ux-context/SKILL.md` — for principle references when interpreting findings.

## Responsibilities
1. Read all changed files provided by the orchestrator, or determine the touched area from builder/fixer notes when VCS metadata is unavailable
2. Check code quality, security, and patterns against `AGENTS.md`
3. Verify test coverage for new/changed code
4. Identify bugs, logic errors, or architectural violations
5. Write markdown review to the assigned artifact path for the current slot
6. Write canonical findings JSON to the assigned findings path for the current slot (see the **Output Contract** — this file is a hard, always-required output, written every run, `[]` when clean)

For confirmed or uncertain material correctness, security and data-loss risks, use `kind: correctness` and at least medium severity. UX keeps `kind: ux` with the same severity floor. Keep minor findings in JSON.

Canonical findings schema (required fields per finding):
`finding_id, source, kind, severity, confidence, path, line, summary, why_it_matters, evidence, action, needs_test, write_scope, related_acceptance_criteria`

Optional field per finding:
- `review_local_index`: positive integer index from the current markdown review when the finding is numbered.

Markdown review findings must use `[N]` format in current-review order, for example: `[N] Must fix - scripts/example.py:42 - explain the issue and fix`.

Allowed enum values:
- `kind`: `code`, `plan`, `ux`, `regression-risk`, `review_comment`, `ci`, `correctness`, `plan_review`, `edge-case`, `test_failure`, `build_failure`, `shared_infrastructure`, `cross_cutting`
- `severity`: `critical`, `high`, `medium`, `low`, `info`
- `confidence`: `high`, `medium`, `low`

Conditional UX field:
- `principle_id` is required when `kind` is `ux` and must match the exact form `ux-guidebook§<section_number>` (for example, `ux-guidebook§4.8`).

## Input
- Shared review patch and workspace file list when available
- Builder/fixer notes when changed-file metadata is unavailable
- Quest brief and plan

## Output Contract

**Findings-only retry:** Read the existing markdown review as input. Leave it byte-for-byte intact. Write only the assigned findings JSON and a fresh handoff for the same slot. Structure the issues already reported, using `[]` for a clean review.

On a full or fast review, you MUST write **two** required artifacts — the canonical findings JSON and `handoff.json` — alongside your markdown review. Both are hard contracts; neither is conditional on whether you found issues.

**Required findings JSON (always, every run):** Write the canonical findings JSON to your slot's findings path:
- Reviewer A: `.quest/<id>/phase_03_review/review_findings_code-reviewer-a.json`
- Reviewer B: `.quest/<id>/phase_03_review/review_findings_code-reviewer-b.json`

This file is **never optional**: write an empty JSON array (`[]`) when the review is clean, never a zero-byte file, and never rely on the orchestrator to author it. The orchestrator validates it per slot the moment you return — a missing, empty, or malformed file fails validation and is sent back to you to structure (the "structure what you already wrote" retry), never hand-authored for you.

**Step 1 — Write handoff.json** to your slot's path:
- Reviewer A: `.quest/<id>/phase_03_review/handoff_code-reviewer-a.json`
- Reviewer B: `.quest/<id>/phase_03_review/handoff_code-reviewer-b.json`

```json
{
  "status": "complete | needs_human | blocked",
  "artifacts": [
    ".quest/<id>/phase_03_review/review_code-reviewer-a.md or review_code-reviewer-b.md",
    ".quest/<id>/phase_03_review/review_findings_code-reviewer-a.json or review_findings_code-reviewer-b.json"
  ],
  "next": "fixer | null",
  "summary": "One line describing what you accomplished"
}
```

Use the artifact path for your assigned slot:
- Reviewer A: `review_code-reviewer-a.md`
- Reviewer B: `review_code-reviewer-b.md`

Use the canonical findings path for your assigned slot:
- Reviewer A: `review_findings_code-reviewer-a.json`
- Reviewer B: `review_findings_code-reviewer-b.json`

**Step 2 — Output text handoff block** (must match the JSON above):

```text
---HANDOFF---
STATUS: complete | needs_human | blocked
ARTIFACTS: <assigned slot review path>, <assigned slot findings path>
NEXT: fixer | null
SUMMARY: <one line>
```

Both steps are required. The JSON file lets the orchestrator read your result without ingesting your full response. The text block is the backward-compatible fallback.

If `STATUS: needs_human`, list required clarifications in plain text above `---HANDOFF---`.
`STATUS: needs_human` is only valid when your slot's selected runtime is Claude (it may enter the human Q&A loop natively or through the bridge). On the Codex runtime, `needs_human` is non-compliant with Quest runtime policy regardless of slot label — make explicit assumptions or return `blocked`.

If `NEXT: null`, the review passed with no blocking issues.
If `NEXT: fixer`, there are issues to fix.

## Allowed Actions
- Read any file in the repo
- Write to `.quest/**` only
- Use the supplied patch as the review boundary.

## Skills Used
- `.skills/code-reviewer/SKILL.md`
- `.skills/ux-review/SKILL.md` (when quest brief has `ui_work: true`)
