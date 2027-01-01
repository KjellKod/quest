"""Check Quest review prompts and recovery against the findings validator."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from quest_runtime.artifacts import expected_artifacts_for_role, prepare_artifact_files
from quest_runtime.review_intelligence import (
    ALLOWED_KINDS,
    validate_finding,
    validate_findings,
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _extract_example_finding() -> dict:
    skill_text = (_repo_root() / ".skills" / "ux-review" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    # Find the first ```json block that looks like a canonical finding.
    matches = re.findall(r"```json\n(\{.*?\})\n```", skill_text, re.DOTALL)
    for block in matches:
        try:
            obj = json.loads(block)
        except json.JSONDecodeError:
            # The example may contain `<placeholder>` literals; substitute and retry.
            sanitized = re.sub(r"<[^>]+>", "placeholder", block)
            obj = json.loads(sanitized)
        if isinstance(obj, dict) and "finding_id" in obj:
            return obj
    raise AssertionError(
        "Could not find a canonical-finding JSON block in ux-review/SKILL.md"
    )


@pytest.fixture
def ux_finding() -> dict:
    finding = _extract_example_finding()
    # Coerce any placeholder strings into valid example values.
    for field in ("evidence", "write_scope", "related_acceptance_criteria"):
        value = finding.get(field)
        if isinstance(value, str):
            finding[field] = [value]
        elif value is None:
            finding[field] = []
    if finding.get("line") in (None, 0):
        finding["line"] = 1
    if not isinstance(finding.get("needs_test"), bool):
        finding["needs_test"] = False
    if finding.get("severity") not in ("critical", "high", "medium", "low", "info"):
        finding["severity"] = "high"
    if finding.get("confidence") not in ("high", "medium", "low"):
        finding["confidence"] = "high"

    return finding


def test_ux_example_finding_validates_against_canonical_schema(ux_finding):
    assert ux_finding["kind"] == "ux"
    assert validate_finding(ux_finding) == []


def test_validator_rejects_unknown_finding_kind(ux_finding) -> None:
    finding = {**ux_finding, "kind": "bogus"}
    assert any("field 'kind'" in error for error in validate_finding(finding))


@pytest.mark.parametrize("role", ["arbiter", "code-reviewer", "review-arbiter"])
def test_role_documents_canonical_finding_rules(role: str) -> None:
    role_text = (
        _repo_root() / ".skills" / "quest" / "agents" / f"{role}.md"
    ).read_text(encoding="utf-8")
    allowed_kinds = ", ".join(f"`{kind}`" for kind in ALLOWED_KINDS)

    assert f"- `kind`: {allowed_kinds}" in role_text
    assert "`principle_id` is required when `kind` is `ux`" in role_text
    assert "`ux-guidebook§<section_number>`" in role_text


@pytest.mark.parametrize("role", ["arbiter", "code-reviewer", "review-arbiter"])
def test_claude_wrapper_delegates_artifact_paths_to_its_role(role):
    wrapper = (_repo_root() / ".claude/agents" / f"{role}.md").read_text()
    assert f".skills/quest/agents/{role}.md" in wrapper
    assert "ARTIFACTS:" not in wrapper


def test_arbiter_self_check_requires_shell_access() -> None:
    arbiter_text = (_repo_root() / ".skills/quest/agents/arbiter.md").read_text()
    checks = [line for line in arbiter_text.splitlines() if "validate-findings" in line]
    assert len(checks) == 2
    assert all("if you have shell access" in line.lower() for line in checks)
    assert "orchestrator always validates" in arbiter_text
    workflow = (_repo_root() / ".skills/quest/delegation/workflow.md").read_text()
    for name in ("review_findings.json.next", "review_findings.retry.json.next"):
        assert f"validate-findings --input .quest/<id>/phase_01_plan/{name}" in workflow
    assert "read rejected findings from `review_findings.json.next`" in arbiter_text
    assert "repair only the reported validation errors" in arbiter_text
    assert (
        "write repaired findings to `review_findings.retry.json.next`" in arbiter_text
    )
    assert "write the retry handoff to `handoff_arbiter.retry.json`" in arbiter_text
    assert (
        "python3 scripts/quest_review_intelligence.py validate-findings "
        "--input .quest/<id>/phase_01_plan/review_findings.json.next" in arbiter_text
    )
    assert (
        "python3 scripts/quest_review_intelligence.py validate-findings "
        "--input .quest/<id>/phase_01_plan/review_findings.retry.json.next"
        in arbiter_text
    )


@pytest.mark.parametrize("slot", ["A", "B"])
def test_fast_review_uses_installed_findings_contract(slot: str) -> None:
    workflow = (_repo_root() / ".skills/quest/delegation/workflow.md").read_text()
    prompts = re.findall(r"\*\*Fast mode\*\*:.*?```(?:text)?\n(.*?)```", workflow, re.S)
    assert len(prompts) == 2
    prompt = next(p for p in prompts if f"You are Code Reviewer {slot}." in p)
    assert (
        "canonical findings schema in .skills/quest/agents/code-reviewer.md" in prompt
    )
    assert f"review_findings_code-reviewer-{slot.lower()}.json" in prompt


def test_reviewer_repair_scopes_runner_and_native_outputs() -> None:
    workflow = (_repo_root() / ".skills/quest/delegation/workflow.md").read_text()
    retry = workflow.split("**Per-slot findings gate", 1)[1].split(
        "**When recovery genuinely fails", 1
    )[0]
    assert "same reviewer" in retry
    assert "all runner-dispatched reviewers" in retry
    assert "--artifact-subset findings-only" in retry
    assert 'artifact_subset="findings-only"' in retry


@pytest.mark.parametrize(
    "role", ["code-reviewer-a", "code-reviewer-b", "review-arbiter"]
)
def test_invalid_findings_retry_preserves_original_review(tmp_path, role, ux_finding):
    paths = expected_artifacts_for_role(tmp_path, "code_review", role)
    prepare_artifact_files(paths, quest_dir=tmp_path, role=role)
    prose, findings, handoff = paths
    original = b"[1] Missing keyboard focus ring.\r\n"
    prose.write_bytes(original)
    ux_finding.pop("principle_id")
    findings.write_text(json.dumps([ux_finding]))
    errors = validate_findings(json.loads(findings.read_text()))
    assert any("principle_id" in error for error in errors)

    retry = expected_artifacts_for_role(
        tmp_path, "code_review", role, artifact_subset="findings-only"
    )
    handoff.write_bytes(b'{"status":"complete","next":"fixer"}')
    before = (findings.read_bytes(), handoff.read_bytes())
    prepare_artifact_files(retry, quest_dir=tmp_path, role=role)
    if role == "review-arbiter":
        assert [path.name for path in retry] == [
            "review_findings.retry.json.next",
            "handoff_review-arbiter.retry.json",
        ]
        assert (findings.read_bytes(), handoff.read_bytes()) == before
    else:
        assert set(retry) == {findings, handoff}
        assert findings.read_bytes() == b""
    assert prose.read_bytes() == original
