# Quest model routing

Shipped defaults and evidence reviewed December 30, 2026. New quests read their
defaults from [`.ai/allowlist.json`](../../.ai/allowlist.json).

| Role | Model | Effort | Rationale |
| --- | --- | --- | --- |
| Planner | `gpt-6.3-astra` | High | Reason across the system before implementation |
| Plan and code reviewers A | `claude-opus-5-6` | Medium | Independent Claude review of a bounded plan or diff |
| Plan and code reviewers B | `gpt-6.3-astra` | Medium | Independent Codex review of correctness across integrations |
| Plan and code arbiters | `claude-opus-5-6` | High | Resolve conflicting reviews and decide what merits action |
| Builder and fixer | `gpt-6.2-sol` | Medium | Implement an approved plan or address filtered findings |

OpenAI positions Sol for general coding and Astra for difficult reasoning.
Anthropic positions Opus for agentic coding and lists medium as its default
effort. These defaults reflect the work each role does. Quest has no comparative
quality, latency or task-cost measurements for this matrix.
[OpenAI model selection](https://developers.openai.com/api/docs/guides/model-selection)
[Anthropic Opus overview](https://platform.claude.com/docs/en/models/opus-5-6/overview)

## Availability evidence

- The native Codex host and the ChatGPT-authenticated Codex CLI 0.180.0
  account catalog each listed Astra and Sol at the selected levels. These were
  catalog checks. Bounded native Astra probes also completed at high and
  medium, but the host supplied no independent effective-setting metadata.
  CLI inference remains unverified and can still be rejected at execution.
  [Codex model availability](https://learn.chatgpt.com/docs/models)
- Claude Code 2.1.358 on a Claude Team login completed a background probe,
  independent plan reviews and adjudication. Main-session assistant records
  showed `claude-opus-5-6`, with medium effort for the probe/reviews and high
  for adjudication. Live behavior with conflicting environment effort,
  provider-side effort enforcement, managed caps,
  remaining allowance and live bridge behavior remain unverified. Provider
  announcements alone do not establish access on a particular account or
  transport. [Claude model configuration](https://code.claude.com/docs/en/model-config)

## Pins and dispatch

Preflight checks runtime readiness. The chooser applies explicit overrides,
checks effort syntax and known incompatible model/effort pairs, and consults
the native Codex catalog when available. Future model IDs can pass local
validation and still face host or provider checks. Astra's `persistent` is
advertised by Codex and described as a separate API mode. Quest accepts fixed
effort pins only. [Astra model and effort support](https://developers.openai.com/api/docs/models/gpt-6.3-astra)

Quest saves the selected pins and runtime settings in
`.quest/<id>/orchestration.json`. Resume uses that configuration. An unsupported
saved pin, provider model rejection, or observed background pin mismatch
blocks the run for explicit resolution. Quest does not automatically substitute a
model, lower effort, switch provider or transport, or change auth and billing.

Claude dispatch passes the requested model and effort pins to the CLI. The
background runner reports effective values from qualifying main-session
assistant records for the current dispatch. These are client-recorded values.
Missing or ambiguous evidence yields `null` for the corresponding field.
A recorded mismatch is terminal, including with a completed handoff. The
bridge uses text output and reports requested pins with `null` effective
fields. For Codex, effective values depend on available host or runner metadata.
Saved settings alone establish what was requested.

The [setup guide](quest_setup.md#codex-led-claude-transports) covers Claude
credentials and explicit bridge opt-in. Authentication and account policy
determine billing. A transport choice alone cannot establish how usage is billed.
