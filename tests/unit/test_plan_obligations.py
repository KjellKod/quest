"""The builder receives only the approved iteration's outstanding work."""

import json

import pytest

from quest_runtime.build_approval import (
    BuildApprovalError,
    approved_plan,
    builder_plan_instruction,
    prepare_build_approval,
    record_build_answer,
)
from quest_runtime.review_intelligence import build_review_backlog
from quest_runtime.state import transition_state
from test_plan_iteration_lifecycle import (
    _write_completed_iteration,
    _write_json,
    _valid_finding,
)


@pytest.fixture(params=["workflow", "solo"])
def review(tmp_path, request):
    q = tmp_path / ".quest/example"
    p = _write_completed_iteration(q, mode=request.param)
    if request.param == "solo":
        return q, p / "review_plan-reviewer-a.md", p / "handoff_plan-reviewer-a.json"
    return q, p / "review_backlog.json", p / "handoff_arbiter.json"


def approve(q, *, legacy=False):
    if legacy:
        state = json.loads((q / "state.json").read_text())
        _write_json(q / "state.json", dict(state, phase="presentation_complete"))
        prepare_build_approval(q, expected_phase="presentation_complete")
    else:
        for start, end in [
            ("plan", "plan_reviewed"),
            ("plan_reviewed", "presenting"),
            ("presenting", "presentation_complete"),
        ]:
            transition_state(q, expected_phase=start, target_phase=end)
    record_build_answer(
        q, answer="approve", source="build_gate", expected_phase="presentation_complete"
    )
    transition_state(q, expected_phase="presentation_complete", target_phase="building")


@pytest.mark.parametrize("empty", [False, True])
def test_approved_inputs_reach_builder_and_changes_stop_retries(review, empty):
    q, source, handoff = review
    if not empty:
        if source.suffix == ".json":
            _write_json(
                source,
                build_review_backlog(
                    [_valid_finding()], phase="plan", at_loop_cap=False
                ),
            )
        else:
            source.write_text("Keep the migration reversible.")
            _write_json(handoff, dict(json.loads(handoff.read_text()), next="builder"))
    approve(q)
    instruction = builder_plan_instruction(q)
    assert str(approved_plan(q)) in instruction and str(source) in instruction
    assert ("arbiter_verdict.md" in instruction) == (source.suffix == ".json")
    source.write_text(source.read_text() + "\nchanged")
    with pytest.raises(BuildApprovalError, match="findings"):
        approved_plan(q, dispatch=True)
    source.unlink()
    with pytest.raises(BuildApprovalError, match="findings"):
        builder_plan_instruction(q)


@pytest.mark.parametrize("issue", ["missing", "invalid", "superseded", "rejected"])
def test_review_requires_current_approved_inputs(review, issue):
    q, source, handoff = review
    if issue == "missing":
        source.unlink()
    elif issue == "invalid":
        source.write_text(
            '{"phase":"review","items":[]}' if source.suffix == ".json" else "   "
        )
    else:
        change = (
            dict(plan_iteration=2) if issue == "superseded" else dict(next="planner")
        )
        _write_json(handoff, dict(json.loads(handoff.read_text()), **change))
    with pytest.raises(BuildApprovalError, match="findings"):
        transition_state(q, target_phase="plan_reviewed", expected_phase="plan")


def test_unmarked_approval_uses_only_provable_findings(review):
    q, source, handoff = review
    approve(q, legacy=True)
    assert str(source) in builder_plan_instruction(q)
    _write_json(handoff, dict(json.loads(handoff.read_text()), plan_iteration=2))
    instruction = builder_plan_instruction(q)
    assert str(source) not in instruction and "unavailable" in instruction
    source.unlink()
    assert "unavailable" in builder_plan_instruction(q)


def test_cannot_bind_changed_findings_to_existing_sealed_plan(review):
    from quest_runtime.plan_iterations import snapshot_plan_iteration

    q, source, _ = review
    snapshot_plan_iteration(q, 1)
    source.write_text(source.read_text() + "\n")
    with pytest.raises(BuildApprovalError, match="findings"):
        transition_state(q, target_phase="plan_reviewed", expected_phase="plan")


def test_completed_legacy_build_can_review_without_reauthorizing(review):
    import subprocess
    import sys
    from pathlib import Path

    q, source, _ = review
    state = json.loads((q / "state.json").read_text())
    _write_json(q / "state.json", dict(state, phase="reviewing"))
    cli = [
        sys.executable,
        Path(__file__).resolve().parents[2] / "scripts/quest_state.py",
        "--quest-dir",
        q,
    ]
    assert subprocess.run([*cli, "--builder-inputs"]).returncode != 0
    assert str(source) in subprocess.check_output([*cli, "--review-inputs"], text=True)
    source.unlink()
    assert "unavailable" in subprocess.check_output(
        [*cli, "--review-inputs"], text=True
    )
    assert "build_approval" not in json.loads((q / "state.json").read_text())


def test_reviewers_receive_the_same_obligations_and_reject_replaced_inputs(review):
    q, source, _ = review
    approve(q)
    instruction = builder_plan_instruction(q)
    transition_state(q, expected_phase="building", target_phase="reviewing")
    assert str(source) in instruction
    assert str(source) in builder_plan_instruction(q, review=True)
    source.unlink()
    with pytest.raises(BuildApprovalError, match="findings"):
        builder_plan_instruction(q, review=True)


@pytest.mark.parametrize("route", ["builder", "arbiter"])
def test_replaced_solo_handoff_cannot_override_sealed_rejection(tmp_path, route):
    from quest_runtime.plan_iterations import snapshot_plan_iteration

    q = tmp_path / ".quest/example"
    phase = _write_completed_iteration(q, mode="solo", decision="planner")
    snapshot_plan_iteration(q, 1)
    handoff = phase / "handoff_plan-reviewer-a.json"
    _write_json(handoff, dict(json.loads(handoff.read_text()), next=route))
    with pytest.raises(BuildApprovalError, match="findings"):
        transition_state(q, target_phase="plan_reviewed", expected_phase="plan")
    assert json.loads((q / "state.json").read_text())["phase"] == "plan"
