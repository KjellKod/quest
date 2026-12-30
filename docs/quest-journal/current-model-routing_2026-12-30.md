# Quest Journal: Current model selection and routing

- Quest ID: `current-model-routing_2026-12-30__1155`
- Completed locally: 2026-12-30
- Branch: `quest/current-model-routing`, based on main `435c09f`
- This records local Quest completion before PR preparation.
- Plan rounds: 2. Code review rounds: 3. Fix iterations: 2.
- Completion quality tier: Silver.

## Result

New quests use Astra 6.3 for planning and Codex independent review, Sol 6.2 for building and fixing, and Opus 5.6 for Claude review and adjudication. Authoritative configuration, generated defaults, validation, transports, attribution, tests and documentation were updated. Existing saved settings and explicit overrides remain intact. Known incompatible saved pins stop for explicit resolution.

Two Codex-only code findings were kept by the Claude arbiter and fixed: explicit effort rejection could trigger a fresh background dispatch or a bridge permission retry. Both final independent reviews are clean. No findings were dismissed or deferred.

[Model policy and dated sources](../guides/model-routing.md). Detailed execution evidence is retained in the local Quest archive.

## Verification

- Full Python suite: 1530 passed in 472.94 seconds.
- All five shell suites and seven required validators passed.
- Optional mypy: 22 baseline diagnostics, 20 current, no added diagnostics. It is not a clean mypy result.
- Native Astra high/medium probes completed. Effective native metadata was not supplied.
- Claude background Opus 5.6 medium/high dispatches completed with matching client-recorded settings. Provider enforcement and managed caps remain unverified.
- CLI inference and live bridge inference/billing were not tested. No paid API fallback was enabled.
- Saved orchestration, roadmap and both suggestion files match baseline hashes. Backup copies and the preservation stash remain.

## Requested settings used for this saved run

This run retained its original configuration while future defaults changed. These model tags describe requests, not inferred effective settings.

| Role | Requested model | Requested effort |
| --- | --- | --- |
| Planner | `gpt-6.2-sol` | high |
| Plan reviewer A | `claude-opus-5-6` | medium |
| Plan reviewer B | `gpt-6.2-sol` | medium |
| Plan arbiter | `claude-opus-5-6` | high |
| Builder | `gpt-6.2-sol` | medium |
| Code reviewer A | `claude-opus-5-6` | medium |
| Code reviewer B | `gpt-6.2-sol` | medium |
| Review arbiter | `claude-opus-5-6` | high |
| Fixer | `gpt-6.2-sol` | medium |

## Implementation files

- `.ai/allowlist.json`
- `.ai/quest.md`
- `.quest-manifest`
- `.skills/quest/SKILL.md`
- `.skills/quest/delegation/workflow.md`
- `README.md`
- `docs/guides/quest_presentation.md`
- `docs/guides/quest_setup.md`
- `scripts/README.md`
- `scripts/quest_claude_bg_run.py`
- `scripts/quest_claude_bridge.py`
- `scripts/quest_claude_runner.py`
- `scripts/quest_preflight.sh`
- `scripts/quest_runtime/claude_runner.py`
- `scripts/quest_runtime/orchestration.py`
- `tests/integration/test_quest_effort_install.py`
- `tests/test-quest-orchestration.sh`
- `tests/unit/test_codex_runner.py`
- `tests/unit/test_quest_brief_template_router_section.py`
- `tests/unit/test_quest_claude_bg_run.py`
- `tests/unit/test_quest_claude_bridge.py`
- `tests/unit/test_quest_effort.py`
- `tests/unit/test_quest_runtime.py`
- `docs/guides/model-routing.md`

## Roadmap and audit

The original `docs/implementation/quest-fixes-1-7.md`, `claude-suggestions.md` and `codex-suggestions.md` remain unchanged and outside this change. Main already contains PRs #191, #194 and #195. Roadmap steps 3-7 remain separate work. Local backup copies and the preservation stash remain available.

Nineteen canonical role invocations supplied structured handoffs: nine Claude and ten Codex. Five native planning/build log entries were recorded late from preserved artifacts, so the log is not proof of contemporaneous logging. The initial Claude code review was labeled iteration 1 while state was at 0; the original receipt is retained. Full audit records are in the local archive.

## Carry-Over Findings

No carry-over findings this round; nothing was inherited from earlier quests and nothing needs to be saved for the next one.

## Celebration

[Local completion record](celebrations/current-model-routing_2026-12-30.md). Replay: `/celebrate docs/quest-journal/current-model-routing_2026-12-30.md`.

## Celebration Data

<!-- celebration-data-start -->
```json
{
  "quest_mode": "workflow",
  "agents": [
    {
      "name": "planner",
      "model": "gpt-6.2-sol",
      "role": "Planner",
      "configured_effort": "high"
    },
    {
      "name": "plan-reviewer-a",
      "model": "claude-opus-5-6",
      "role": "Plan reviewer A",
      "configured_effort": "medium",
      "transport": "background-agent"
    },
    {
      "name": "plan-reviewer-b",
      "model": "gpt-6.2-sol",
      "role": "Plan reviewer B",
      "configured_effort": "medium"
    },
    {
      "name": "arbiter",
      "model": "claude-opus-5-6",
      "role": "Plan arbiter",
      "configured_effort": "high",
      "transport": "background-agent"
    },
    {
      "name": "builder",
      "model": "gpt-6.2-sol",
      "role": "Builder",
      "configured_effort": "medium"
    },
    {
      "name": "code-reviewer-a",
      "model": "claude-opus-5-6",
      "role": "Code reviewer A",
      "configured_effort": "medium",
      "transport": "background-agent"
    },
    {
      "name": "code-reviewer-b",
      "model": "gpt-6.2-sol",
      "role": "Code reviewer B",
      "configured_effort": "medium"
    },
    {
      "name": "review-arbiter",
      "model": "claude-opus-5-6",
      "role": "Review arbiter",
      "configured_effort": "high",
      "transport": "background-agent"
    },
    {
      "name": "fixer",
      "model": "gpt-6.2-sol",
      "role": "Fixer",
      "configured_effort": "medium"
    }
  ],
  "claude_transport_counts": {
    "background-agent": 9
  },
  "achievements": [
    {
      "icon": "🔒",
      "title": "Rejected effort stops retries",
      "desc": "Two reproduced retry defects fixed in background and bridge transports."
    },
    {
      "icon": "📌",
      "title": "Saved settings preserved",
      "desc": "Existing orchestration and original roadmap files match baseline hashes."
    },
    {
      "icon": "🧪",
      "title": "Final verification passed",
      "desc": "1530 Python tests, five shell suites, seven required validators and two clean final reviews."
    }
  ],
  "metrics": [
    {
      "icon": "📊",
      "label": "Plan review rounds: 2"
    },
    {
      "icon": "🔧",
      "label": "Fix iterations: 2"
    },
    {
      "icon": "📝",
      "label": "Code review rounds: 3"
    },
    {
      "icon": "🚌",
      "label": "Claude transport: background-agent x9, bridge x0"
    }
  ],
  "quality": {
    "tier": "Silver",
    "grade": "C"
  },
  "inherited_findings_used": {
    "count": 0,
    "summaries": []
  },
  "findings_left_for_future_quests": {
    "count": 0,
    "summaries": []
  },
  "test_count": 1530,
  "tests_added": null,
  "files_changed": 24
}
```
<!-- celebration-data-end -->
