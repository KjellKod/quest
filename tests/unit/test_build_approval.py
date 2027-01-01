"""Build consent binds the exact reviewed bytes through dispatch and retries."""

import hashlib
import json
import sys
from pathlib import Path

import pytest
import quest_state
import quest_runtime.codex_runner as codex
from quest_runtime.build_approval import (
    BuildApprovalError,
    approved_plan,
    prepare_build_approval,
    record_build_answer,
)
from quest_runtime.antigravity_runner import run_antigravity_role
from quest_runtime.claude_runner import run_claude_role
from quest_runtime.codex_runner import run_codex_role

from quest_runtime.state import (
    ReplanError,
    record_user_replan_feedback,
    transition_state,
    update_state,
)


def publish_review(quest: Path):
    from test_plan_iteration_lifecycle import _handoff, _write_json

    state = json.loads((quest / "state.json").read_text())
    phase = quest / "phase_01_plan"
    request = state.get("user_replan")
    for role in ("plan-reviewer-a", "plan-reviewer-b", "arbiter"):
        data = _handoff(
            "builder" if role == "arbiter" else "arbiter", state["plan_iteration"]
        )
        data["user_replan_generation"] = (
            request.get("generation") if isinstance(request, dict) else None
        )
        _write_json(phase / f"handoff_{role}.json", data)
    _write_json(phase / "review_backlog.json", {"phase": "plan", "items": []})
    (phase / "arbiter_verdict.md").write_text("Approved.")


def make_quest(tmp_path: Path, phase: str = "presentation_complete") -> Path:
    quest = tmp_path / ".quest" / "example"
    quest.mkdir(parents=True)
    (quest / "state.json").write_text(json.dumps({"phase": phase, "plan_iteration": 1}))
    (quest / "phase_01_plan").mkdir()
    (quest / "phase_01_plan/plan.md").write_text("Reviewed scope.\n")
    return quest


def test_build_transition_without_consent_preserves_state(tmp_path):
    quest = make_quest(tmp_path)
    before = (quest / "state.json").read_bytes()
    with pytest.raises(Exception, match="approval_missing"):
        transition_state(
            quest, target_phase="building", expected_phase="presentation_complete"
        )
    assert (quest / "state.json").read_bytes() == before


def prepare(quest):

    return prepare_build_approval(quest, expected_phase="presentation_complete")


def answer(quest, value="approve", source="build_gate"):

    return record_build_answer(
        quest, answer=value, source=source, expected_phase="presentation_complete"
    )


def test_explicit_approval_is_idempotent_and_path_is_outside_builder_output(tmp_path):

    quest = make_quest(tmp_path)
    prepared = prepare(quest)
    path = Path(prepared["build_approval"]["plan_path"])
    assert path.is_absolute()
    assert path.parent == quest / "approval"
    assert path.read_bytes() == (quest / "phase_01_plan/plan.md").read_bytes()
    first = answer(quest)
    before = (quest / "state.json").read_bytes()
    assert answer(quest) == first
    assert (quest / "state.json").read_bytes() == before
    transition_state(
        quest, target_phase="building", expected_phase="presentation_complete"
    )
    assert approved_plan(quest, dispatch=True) == path


@pytest.mark.parametrize("value", ["refuse", "unclear"])
def test_refusal_or_unclear_survives_preparation_and_blocks_automation(tmp_path, value):

    quest = make_quest(tmp_path)
    owner_config = tmp_path / ".ai/allowlist.json"
    owner_config.parent.mkdir()
    owner_config.write_text(
        json.dumps({"auto_approve_phases": {"implementation": True}})
    )
    prepare(quest)
    answer(quest, value)
    assert prepare(quest)["build_approval"]["answer"] == value
    with pytest.raises(BuildApprovalError, match="explicit_approval_required"):
        answer(quest, source="automation")
    assert answer(quest)["build_approval"]["answer"] == "approve"


@pytest.mark.parametrize("edit", ["live", "frozen", "iteration"])
@pytest.mark.parametrize(
    "when", ["before_answer", "before_transition", "before_dispatch"]
)
def test_changed_plan_blocks_each_boundary(tmp_path, edit, when):

    quest = make_quest(tmp_path)
    frozen = Path(prepare(quest)["build_approval"]["plan_path"])
    if when != "before_answer":
        answer(quest)
    if when == "before_dispatch":
        transition_state(
            quest, target_phase="building", expected_phase="presentation_complete"
        )
    if edit == "iteration":
        path = quest / "state.json"
        state = json.loads(path.read_text())
        state["plan_iteration"] = 2
        path.write_text(json.dumps(state))
    else:
        path = frozen if edit == "frozen" else quest / "phase_01_plan/plan.md"
        path.write_text("Unreviewed changed scope.\n")
    before = (quest / "state.json").read_bytes()
    with pytest.raises(BuildApprovalError, match="changed"):
        if when == "before_answer":
            answer(quest)
        elif when == "before_transition":
            transition_state(
                quest, target_phase="building", expected_phase="presentation_complete"
            )
        else:
            approved_plan(quest, dispatch=True)
    assert (quest / "state.json").read_bytes() == before


def test_review_transition_freezes_before_presentation_and_allows_owner_automation(
    tmp_path,
):

    quest = make_quest(tmp_path, phase="plan")
    config = tmp_path / ".ai/allowlist.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"auto_approve_phases": {"implementation": True}}))
    publish_review(quest)
    transition_state(quest, target_phase="plan_reviewed", expected_phase="plan")
    transition_state(quest, target_phase="presenting", expected_phase="plan_reviewed")
    transition_state(
        quest, target_phase="presentation_complete", expected_phase="presenting"
    )
    state = record_build_answer(
        quest,
        answer="approve",
        source="automation",
        expected_phase="presentation_complete",
    )
    assert state["build_approval"]["source"] == "automation"


def test_legacy_pending_build_requires_explicit_consent_even_with_owner_automation(
    tmp_path,
):

    quest = make_quest(tmp_path)
    config = tmp_path / ".ai/allowlist.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"auto_approve_phases": {"implementation": True}}))
    prepare(quest)
    with pytest.raises(BuildApprovalError, match="explicit_approval_required"):
        answer(quest, source="automation")


def test_reviewed_copy_cannot_be_replaced_by_editing_live_plan_before_presentation(
    tmp_path,
):

    quest = make_quest(tmp_path, phase="plan")
    publish_review(quest)
    reviewed = transition_state(
        quest, target_phase="plan_reviewed", expected_phase="plan"
    )
    (quest / "phase_01_plan/plan.md").write_text("Changed before summary.\n")
    with pytest.raises(BuildApprovalError, match="live_plan_changed"):
        prepare_build_approval(quest, expected_phase="plan_reviewed")
    assert (
        json.loads((quest / "state.json").read_text())["build_approval"]
        == reviewed["build_approval"]
    )


def test_verified_iteration_snapshot_is_reused(tmp_path):

    quest = make_quest(tmp_path)
    snapshot = quest / "history/plan/iteration-0001"
    snapshot.mkdir(parents=True)
    data = (quest / "phase_01_plan/plan.md").read_bytes()
    (snapshot / "plan.md").write_bytes(data)
    (snapshot / "snapshot.json").write_text(
        json.dumps(
            {"iteration": 1, "files": {"plan.md": hashlib.sha256(data).hexdigest()}}
        )
    )
    state = prepare_build_approval(quest, expected_phase="presentation_complete")
    assert Path(state["build_approval"]["plan_path"]) == snapshot / "plan.md"
    assert not (quest / "approval").exists()


def test_unfinished_replan_cannot_approve_previous_scope(tmp_path):

    quest = make_quest(tmp_path)
    prepare(quest)
    path = quest / "state.json"
    state = json.loads(path.read_text())
    state["user_replan"] = {"lifecycle": "recorded"}
    state["approval_invalidated"] = True
    path.write_text(json.dumps(state))
    with pytest.raises(BuildApprovalError, match="replan_pending"):
        answer(quest)


def test_new_review_after_refusal_requires_explicit_answer(tmp_path):

    quest = make_quest(tmp_path)
    prepare(quest)
    answer(quest, "refuse")
    config = tmp_path / ".ai/allowlist.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"auto_approve_phases": {"implementation": True}}))
    path = quest / "state.json"
    state = json.loads(path.read_text())
    state.update(phase="plan", plan_iteration=2)
    path.write_text(json.dumps(state))
    (quest / "phase_01_plan/plan.md").write_text("Reviewed revised plan.\n")
    publish_review(quest)
    transition_state(quest, target_phase="plan_reviewed", expected_phase="plan")
    transition_state(quest, target_phase="presenting", expected_phase="plan_reviewed")
    transition_state(
        quest, target_phase="presentation_complete", expected_phase="presenting"
    )
    with pytest.raises(BuildApprovalError, match="explicit_approval_required"):
        answer(quest, source="automation")
    assert answer(quest)["build_approval"]["plan_iteration"] == 2


def test_automation_cannot_borrow_permissions_from_current_source_workspace(
    tmp_path, monkeypatch
):

    quest = make_quest(tmp_path, phase="plan")
    other = tmp_path / "other"
    (other / ".ai").mkdir(parents=True)
    (other / ".ai/allowlist.json").write_text(
        json.dumps({"auto_approve_phases": {"implementation": True}})
    )
    monkeypatch.chdir(other)
    publish_review(quest)
    transition_state(quest, target_phase="plan_reviewed", expected_phase="plan")
    transition_state(quest, target_phase="presenting", expected_phase="plan_reviewed")
    transition_state(
        quest, target_phase="presentation_complete", expected_phase="presenting"
    )
    with pytest.raises(BuildApprovalError, match="automation_not_permitted"):
        answer(quest, source="automation")


def test_completed_legacy_builder_work_can_advance_without_new_gate(tmp_path):
    quest = make_quest(tmp_path, phase="building")
    output = quest / "phase_02_implementation/handoff.json"
    output.parent.mkdir()
    output.write_text(json.dumps({"status": "complete", "next": "code_review"}))
    before = output.read_bytes()
    state = transition_state(quest, target_phase="reviewing", expected_phase="building")
    assert state["phase"] == "reviewing"
    assert output.read_bytes() == before
    assert "build_approval" not in state


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
@pytest.mark.parametrize("consent", ["missing", "refuse", "changed"])
def test_missing_or_refused_approval_blocks_builder_before_artifact_cleanup_or_model_call(
    tmp_path, host, consent
):

    quest = make_quest(tmp_path, phase="building")
    if consent in {"refuse", "changed"}:
        prepare_build_approval(quest, expected_phase="building")
        record_build_answer(
            quest,
            answer="refuse" if consent == "refuse" else "approve",
            source="build_gate",
            expected_phase="building",
        )
    if consent == "changed":
        (quest / "phase_01_plan/plan.md").write_text("Changed after interruption.\n")
    output = quest / "phase_02_implementation/handoff.json"
    output.parent.mkdir()
    output.write_text("Saved work.\n")
    prompt = quest / "prompt.txt"
    prompt.write_text("Build approved scope.\n")
    (quest / "orchestration.json").write_text(
        json.dumps({"models": {"builder": "gpt-saved"}, "effort": {"builder": "high"}})
    )
    if host == "codex":
        result = run_codex_role(
            cwd=tmp_path,
            quest_dir=quest,
            phase="building",
            agent="builder",
            iteration=1,
            prompt="Build",
        )
    elif host == "antigravity":
        result = run_antigravity_role(
            cwd=tmp_path,
            quest_dir=quest,
            phase="building",
            agent="builder",
            iteration=1,
            prompt_file=prompt,
            handoff_file=output,
            model="gemini",
            timeout=1,
            artifact_paths=[output],
            add_dirs=[quest],
            agy_binary=str(tmp_path / "missing-agy"),
        )
    else:
        result = run_claude_role(
            cwd=tmp_path,
            quest_dir=quest,
            phase="building",
            agent="builder",
            iteration=1,
            prompt_file=prompt,
            handoff_file=output,
            bridge_script=tmp_path / "missing-bridge",
            model="claude",
            timeout=1,
            permission_mode="default",
            artifact_paths=[output],
        )
    assert result.result_kind == "precondition_failed"
    assert output.read_text() == "Saved work.\n"
    if host == "codex":
        category = {
            "missing": "approval_missing",
            "refuse": "approval_required",
            "changed": "live_plan_changed",
        }[consent]
        assert result.message == f"build_approval_error[{category}]"


def test_both_runners_receive_same_frozen_plan_and_retry_rechecks_live_plan(
    tmp_path, monkeypatch
):

    quest = make_quest(tmp_path)
    publish_review(quest)
    frozen = Path(prepare(quest)["build_approval"]["plan_path"])
    answer(quest)
    transition_state(
        quest, target_phase="building", expected_phase="presentation_complete"
    )
    (quest / "orchestration.json").write_text(
        json.dumps({"models": {"builder": "gpt-saved"}, "effort": {"builder": "high"}})
    )
    prompt = quest / "prompt.txt"
    prompt.write_text("Build the reviewed scope.\n")
    output = quest / "phase_02_implementation/handoff.json"
    received = []

    def fake_codex(**kwargs):
        received.append(kwargs["prompt"])
        return codex.CodexResult("invocation_error")

    monkeypatch.setattr(codex, "run_codex", fake_codex)
    codex_args = dict(
        cwd=tmp_path,
        quest_dir=quest,
        phase="building",
        agent="builder",
        iteration=1,
        prompt=prompt.read_text(),
    )
    codex.run_codex_role(**codex_args)
    bridge = tmp_path / "fake_bridge.py"
    capture = tmp_path / "received_prompt.txt"
    bridge.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"Path({str(capture)!r}).write_text(Path(sys.argv[sys.argv.index('--prompt-file') + 1]).read_text())\n"
        f'Path({str(output)!r}).write_text(\'{{"status":"complete","artifacts":[],"next":"code_review","summary":"done"}}\')\n'
    )
    claude_args = dict(
        cwd=tmp_path,
        quest_dir=quest,
        phase="building",
        agent="builder",
        iteration=1,
        prompt_file=prompt,
        handoff_file=output,
        bridge_script=bridge,
        model="claude",
        timeout=2,
        permission_mode="default",
        poll_interval=0.01,
    )
    result = run_claude_role(**claude_args)
    assert result.exit_code == 0
    assert (
        received[0].splitlines()[0]
        == capture.read_text().splitlines()[0]
        == f"Approved Build plan: {frozen}"
    )
    assert frozen.read_bytes() == (quest / "phase_01_plan/plan.md").read_bytes()
    for name in ("review_backlog.json", "arbiter_verdict.md"):
        path = str(quest / "phase_01_plan" / name)
        assert path in received[0] and path in capture.read_text()
    before = output.read_bytes()
    (quest / "phase_01_plan/plan.md").write_text("Changed after interruption.\n")
    assert codex.run_codex_role(**codex_args).result_kind == "precondition_failed"
    assert len(received) == 1
    assert (
        run_claude_role(
            **claude_args, permission_escalation=True, artifact_paths=[output]
        ).result_kind
        == "precondition_failed"
    )
    assert output.read_bytes() == before


def test_locked_transition_rechecks_plan_after_validator_passes(
    tmp_path, monkeypatch, capsys
):

    quest = make_quest(tmp_path)
    prepare(quest)
    answer(quest)
    before = (quest / "state.json").read_bytes()

    def validator_then_edit(*args):
        (quest / "phase_01_plan/plan.md").write_text("Changed after validator.\n")
        return 0, ""

    monkeypatch.setattr(quest_state, "run_validator", validator_then_edit)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "quest_state.py",
            "--quest-dir",
            str(quest),
            "--transition",
            "building",
            "--expect-phase",
            "presentation_complete",
        ],
    )
    assert quest_state.main() == 1
    assert "live_plan_changed" in capsys.readouterr().err
    assert (quest / "state.json").read_bytes() == before


@pytest.mark.parametrize("automation", [False, True])
def test_changed_plan_before_dispatch_can_replan_and_requires_fresh_explicit_consent(
    tmp_path, automation
):
    quest = make_quest(tmp_path)
    snapshot = quest / "history/plan/iteration-0001"
    snapshot.mkdir(parents=True)
    original = (quest / "phase_01_plan/plan.md").read_bytes()
    (snapshot / "plan.md").write_bytes(original)
    (snapshot / "snapshot.json").write_text(
        json.dumps(
            {"iteration": 1, "files": {"plan.md": hashlib.sha256(original).hexdigest()}}
        )
    )
    config = tmp_path / ".ai/allowlist.json"
    config.parent.mkdir()
    config.write_text(
        json.dumps({"auto_approve_phases": {"implementation": automation}})
    )
    prepare(quest)
    answer(quest)
    transition_state(
        quest, target_phase="building", expected_phase="presentation_complete"
    )
    (quest / "phase_01_plan/plan.md").write_text("Change requiring review.\n")
    with pytest.raises(BuildApprovalError, match="live_plan_changed"):
        approved_plan(quest, dispatch=True)
    feedback = quest / "feedback.txt"
    feedback.write_text("Review the changed scope before dispatch.\n")
    recorded = record_user_replan_feedback(
        quest,
        source="resume_instruction",
        feedback_file=feedback,
        expected_phase="building",
    )
    assert recorded["approval_invalidated"] is True
    transition_state(quest, target_phase="plan", expected_phase="building")
    update_state(quest, plan_iteration=2)
    publish_review(quest)
    transition_state(quest, target_phase="plan_reviewed", expected_phase="plan")
    transition_state(quest, target_phase="presenting", expected_phase="plan_reviewed")
    transition_state(
        quest, target_phase="presentation_complete", expected_phase="presenting"
    )
    with pytest.raises(
        BuildApprovalError, match="automation_not_permitted|explicit_approval_required"
    ):
        answer(quest, source="automation")
    answer(quest)
    transition_state(
        quest, target_phase="building", expected_phase="presentation_complete"
    )
    assert (
        approved_plan(quest, dispatch=True).read_text() == "Change requiring review.\n"
    )


def test_completed_builder_cannot_be_reset_by_replan(tmp_path):
    quest = make_quest(tmp_path, phase="building")
    handoff = quest / "phase_02_implementation/handoff.json"
    handoff.parent.mkdir()
    handoff.write_text(json.dumps({"status": "complete", "next": "code_review"}))
    feedback = quest / "feedback.txt"
    feedback.write_text("Changed instructions.\n")
    before = (quest / "state.json").read_bytes()
    with pytest.raises(ReplanError, match="builder_already_complete"):
        record_user_replan_feedback(
            quest,
            source="resume_instruction",
            feedback_file=feedback,
            expected_phase="building",
        )
    assert (quest / "state.json").read_bytes() == before
    assert json.loads(handoff.read_text())["status"] == "complete"
    transition_state(quest, target_phase="reviewing", expected_phase="building")


def test_antigravity_builder_receives_frozen_plan_path(tmp_path):
    quest = make_quest(tmp_path)
    frozen = Path(prepare(quest)["build_approval"]["plan_path"])
    answer(quest)
    transition_state(
        quest, target_phase="building", expected_phase="presentation_complete"
    )
    prompt = quest / "prompt.txt"
    prompt.write_text("Implement reviewed scope.\n")
    handoff = quest / "phase_02_implementation/handoff.json"
    handoff.parent.mkdir()
    capture = quest / "received_prompt.txt"
    agy = tmp_path / "fake_agy.py"
    agy.write_text(
        f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
        f"Path({str(capture)!r}).write_text(sys.argv[sys.argv.index('--print') + 1])\n"
        f'Path({str(handoff)!r}).write_text(\'{{"status":"complete","next":"code_review","artifacts":[],"summary":"done"}}\')\n'
        'print(\'{"status":"SUCCESS","response":"done"}\')\n'
    )
    agy.chmod(0o755)
    result = run_antigravity_role(
        cwd=tmp_path,
        quest_dir=quest,
        phase="building",
        agent="builder",
        iteration=1,
        prompt_file=prompt,
        handoff_file=handoff,
        model="gemini",
        timeout=2,
        artifact_paths=[handoff],
        add_dirs=[quest],
        agy_binary=str(agy),
    )
    assert result.exit_code == 0
    assert capture.read_text().splitlines()[0] == f"Approved Build plan: {frozen}"
    assert frozen.read_bytes() == (quest / "phase_01_plan/plan.md").read_bytes()


def test_locked_replan_transition_preserves_builder_completed_after_feedback(tmp_path):
    quest = make_quest(tmp_path, phase="building")
    feedback = quest / "phase_01_plan/user_feedback.md"
    feedback.write_text("Reconsider changed scope.\n")
    state = json.loads((quest / "state.json").read_text())
    state.update(
        approval_invalidated=True,
        user_replan_generation=1,
        user_replan={
            "generation": 1,
            "source": "resume_instruction",
            "source_phase": "building",
            "source_plan_iteration": 1,
            "requested_plan_iteration": 2,
            "feedback_sha256": hashlib.sha256(feedback.read_bytes()).hexdigest(),
            "lifecycle": "recorded",
        },
    )
    (quest / "state.json").write_text(json.dumps(state))
    handoff = quest / "phase_02_implementation/handoff.json"
    handoff.parent.mkdir()
    handoff.write_text(json.dumps({"status": "complete", "next": "code_review"}))
    before = (quest / "state.json").read_bytes()
    with pytest.raises(ReplanError, match="builder_already_complete"):
        transition_state(quest, target_phase="plan", expected_phase="building")
    assert (quest / "state.json").read_bytes() == before
    assert json.loads(handoff.read_text())["status"] == "complete"


@pytest.mark.parametrize("target", ["building", "presentation_complete"])
def test_transition_cannot_inject_build_approval(tmp_path, target):
    quest = make_quest(tmp_path)
    pending = prepare(quest)["build_approval"]
    forged = {**pending, "answer": "approve", "source": "build_gate"}
    before = (quest / "state.json").read_bytes()
    with pytest.raises(ReplanError, match="unvalidated_build_approval"):
        transition_state(
            quest,
            target_phase=target,
            expected_phase="presentation_complete",
            build_approval=forged,
        )
    assert (quest / "state.json").read_bytes() == before


@pytest.mark.parametrize("replan", [False, 0, "invalid", [], {}, {"lifecycle": []}])
@pytest.mark.parametrize("boundary", ["answer", "transition", "dispatch"])
def test_malformed_replan_blocks_build_boundaries(tmp_path, replan, boundary):
    quest = make_quest(tmp_path)
    prepare(quest)
    if boundary != "answer":
        answer(quest)
    if boundary == "dispatch":
        transition_state(
            quest, target_phase="building", expected_phase="presentation_complete"
        )
    path = quest / "state.json"
    state = json.loads(path.read_text())
    state["user_replan"] = replan
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    with pytest.raises(BuildApprovalError, match="replan_malformed"):
        if boundary == "answer":
            answer(quest)
        elif boundary == "transition":
            transition_state(
                quest, target_phase="building", expected_phase="presentation_complete"
            )
        else:
            approved_plan(quest, dispatch=True)
    assert path.read_bytes() == before


def test_null_legacy_replan_still_allows_explicit_approval(tmp_path):
    quest = make_quest(tmp_path)
    path = quest / "state.json"
    state = json.loads(path.read_text())
    state["user_replan"] = None
    path.write_text(json.dumps(state))
    publish_review(quest)
    prepare(quest)
    answer(quest)
    transition_state(
        quest, target_phase="building", expected_phase="presentation_complete"
    )
    assert approved_plan(quest, dispatch=True).read_text() == "Reviewed scope.\n"


@pytest.mark.parametrize("status", [[], {}, None])
def test_malformed_handoff_status_returns_stable_replan_error(tmp_path, status):
    quest = make_quest(tmp_path, phase="building")
    handoff = quest / "phase_02_implementation/handoff.json"
    handoff.parent.mkdir()
    handoff.write_text(json.dumps({"status": status, "next": "code_review"}))
    feedback = quest / "feedback.txt"
    feedback.write_text("Change the plan.\n")
    before = (quest / "state.json").read_bytes()
    with pytest.raises(ReplanError, match="builder_handoff_invalid"):
        record_user_replan_feedback(
            quest,
            source="resume_instruction",
            feedback_file=feedback,
            expected_phase="building",
        )
    assert (quest / "state.json").read_bytes() == before
    assert json.loads(handoff.read_text())["status"] == status


@pytest.mark.parametrize(
    "request_data",
    [False, {}, {"lifecycle": "planning"}, {"lifecycle": "invalid", "generation": 1}],
)
def test_plan_review_replan_identity_must_be_valid(tmp_path, request_data):
    quest = make_quest(tmp_path, phase="plan")
    update_state(quest, user_replan=request_data)
    publish_review(quest)
    with pytest.raises(BuildApprovalError, match="replan_malformed"):
        transition_state(quest, target_phase="plan_reviewed", expected_phase="plan")
