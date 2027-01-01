"""Quest code-review gates, including upgrades paused during review."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from quest_runtime import review_intelligence as ri
from quest_runtime.state import transition_state
from test_review_intelligence import _finding

CLI = Path(__file__).resolve().parents[2] / "scripts/quest_review_intelligence.py"


def write(path, value):
    path.write_text(json.dumps(value))


def minor(**kwargs):
    finding = _finding(kind="code", severity="low", evidence=["example"])
    return dict(finding, **kwargs)


def start(q, mode):
    write(q / "state.json", dict(phase="building", quest_mode=mode, fix_iteration=0))
    transition_state(q, expected_phase="building", target_phase="reviewing")


def slot(q, name, findings, next_role=None):
    p = q / "phase_03_review"
    p.mkdir(exist_ok=True)
    write(p / f"handoff_{name}.json", dict(status="complete", next=next_role))
    if name == "review-arbiter":
        write(p / "review_findings.json.next", findings)
    else:
        write(p / f"review_findings_{name}.json", findings)


def run(q, command, *args, ok=True):
    result = subprocess.run(
        [sys.executable, CLI, command, "--quest-dir", q, *args],
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) == ok, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    return json.loads(result.stdout) if ok else result.stderr


@pytest.mark.parametrize("severity", ["low", "info"])
@pytest.mark.parametrize(
    "confidence,evidence,group",
    [
        ("medium", ["proof"], "minor"),
        ("high", ["one", "two"], "minor"),
        ("low", ["proof"], "unconfirmed"),
        ("high", [], "unconfirmed"),
        ("medium", ["  "], "unconfirmed"),
    ],
)
def test_minor_decisions_are_quest_only(severity, confidence, evidence, group):
    finding = minor(severity=severity, confidence=confidence, evidence=evidence)
    assert (
        ri.build_review_backlog([finding], at_loop_cap=False, phase="plan")["items"][0][
            "decision"
        ]
        == "fix_now"
    )
    generic = ri.build_review_backlog([finding], at_loop_cap=False)["items"][0]
    assert (
        generic["decision"]
        == ri.select_decision(finding, at_loop_cap=False)["decision"]
    )
    item = ri.build_review_backlog([finding], at_loop_cap=False, quest_review=True)[
        "items"
    ][0]
    assert item["decision"] == "defer" and item["defer_group"] == group
    capped = ri.build_review_backlog([finding], at_loop_cap=True, quest_review=True)
    assert (
        capped["items"] == ri.build_review_backlog([finding], at_loop_cap=True)["items"]
    )


@pytest.mark.parametrize("mode", ["solo", "workflow", "fallback"])
@pytest.mark.parametrize("next_role", ["fixer", None])
def test_minor_round_and_interrupted_repeat(tmp_path, mode, next_role):
    q = tmp_path
    start(q, "solo" if mode == "solo" else "workflow")
    slot(q, "code-reviewer-a", [minor()], next_role)
    if mode != "solo":
        slot(q, "code-reviewer-b", [])
    if mode == "workflow":
        slot(q, "review-arbiter", [minor()], next_role)
    run(q, "publish-review")
    run(q, "check-review", "--complete")
    p = q / "phase_03_review"
    previous = (p / "review_backlog.json").read_bytes()
    transition_state(q, expected_phase="reviewing", target_phase="fixing")
    transition_state(
        q, expected_phase="fixing", target_phase="reviewing", fix_iteration=1
    )
    slot(q, "code-reviewer-a", [minor()], next_role)
    if mode != "solo":
        slot(q, "code-reviewer-b", [])
    if mode == "workflow":
        slot(q, "review-arbiter", [minor()], next_role)
    assert (p / "review_backlog.json").read_bytes() == previous
    run(q, "check-review", "--complete", ok=False)


@pytest.mark.parametrize("mode", ["solo", "workflow", "fallback"])
def test_clean_empty_allowed_but_empty_fix_request_blocked(tmp_path, mode):
    q = tmp_path
    start(q, "solo" if mode == "solo" else "workflow")
    slot(q, "code-reviewer-a", [])
    if mode != "solo":
        slot(q, "code-reviewer-b", [])
    if mode == "workflow":
        slot(q, "code-reviewer-a", [_finding()], "fixer")
        slot(q, "review-arbiter", [])
    run(q, "publish-review")
    run(q, "check-review", "--complete")
    name = "review-arbiter" if mode == "workflow" else "code-reviewer-a"
    slot(q, name, [], "fixer")
    run(q, "check-review", "--complete", ok=False)


def test_fallback_checks_each_request_and_strongest_duplicate(tmp_path):
    q = tmp_path
    start(q, "workflow")
    slot(q, "code-reviewer-a", [minor(finding_id="A")], "fixer")
    slot(q, "code-reviewer-b", [minor(finding_id="B", severity="info")], "fixer")
    run(q, "publish-review")
    run(q, "check-review", "--complete")
    slot(q, "code-reviewer-b", [], "fixer")
    run(q, "check-review", "--complete", ok=False)
    slot(q, "code-reviewer-b", [minor(finding_id="B", severity="high")])
    run(q, "check-review", "--complete", ok=False)


@pytest.mark.parametrize(
    "damage",
    [
        "absent",
        "bad",
        "wrong-phase",
        "missing",
        "extra",
        "severity",
        "same-id",
        "missing-slot",
        "wrong-key",
        "human",
        "actionable",
    ],
)
def test_saved_round_cannot_lose_or_invent_findings(tmp_path, damage):
    q = tmp_path
    p = q / "phase_03_review"
    write(q / "state.json", dict(phase="reviewing", quest_mode="solo"))
    findings = [minor(), minor(summary="another finding", severity="info")]
    slot(q, "code-reviewer-a", findings)
    write(p / "review_findings.json", findings)
    backlog = ri.build_review_backlog(findings, at_loop_cap=False)
    # Legacy reviews can contain a mixture of deferred and dropped findings.
    backlog["items"][0]["decision"] = "defer"
    backlog["items"][1]["decision"] = "drop"
    write(p / "review_backlog.json", backlog)
    before = (p / "review_backlog.json").read_bytes()
    run(q, "check-review", "--complete")
    assert (p / "review_backlog.json").read_bytes() == before
    items = backlog["items"]
    if damage == "absent":
        (p / "review_findings.json").unlink()
    elif damage == "bad":
        write(p / "review_findings.json", {})
    elif damage == "wrong-phase":
        backlog["phase"] = "plan"
    elif damage == "missing":
        items.pop()
    elif damage == "extra":
        items.append(dict(items[0], path="elsewhere"))
    elif damage == "severity":
        items[0]["severity"] = "info"
    elif damage == "same-id":
        findings[0]["severity"] = "high"
        write(p / "review_findings.json", findings)
        slot(q, "code-reviewer-a", findings)
    elif damage == "missing-slot":
        (p / "review_findings_code-reviewer-a.json").unlink()
    elif damage == "wrong-key":
        items[0]["path"] = "different"
    else:
        items[0]["decision"] = (
            "needs_human_decision" if damage == "human" else "verify_first"
        )
    write(p / "review_backlog.json", backlog)
    run(q, "check-review", "--complete", ok=False)


def test_mixed_round_preserves_material_verification(tmp_path):
    q = tmp_path
    start(q, "solo")
    slot(
        q,
        "code-reviewer-a",
        [minor(), _finding(confidence="low", severity="medium")],
        "fixer",
    )
    run(q, "publish-review")
    items = json.loads((q / "phase_03_review/review_backlog.json").read_text())["items"]
    assert [item["decision"] for item in items] == ["defer", "verify_first"]
    run(q, "check-review", "--complete", ok=False)
    items[1]["decision"] = "defer"
    write(
        q / "phase_03_review/review_backlog.json",
        dict(
            json.loads((q / "phase_03_review/review_backlog.json").read_text()),
            items=items,
        ),
    )
    run(q, "check-review", "--complete", ok=False)


def test_contradictory_risk_is_repairable_before_publication(tmp_path):
    q = tmp_path
    start(q, "solo")
    risk = _finding(kind="correctness", severity="low")
    slot(q, "code-reviewer-a", [risk])
    assert not ri.validate_findings([risk])
    result = subprocess.run(
        [
            sys.executable,
            CLI,
            "validate-findings",
            "--quest-review",
            "--input",
            q / "phase_03_review/review_findings_code-reviewer-a.json",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1 and "medium" in json.loads(result.stdout)["errors"][0]
    run(q, "publish-review", ok=False)


def test_deferred_history_preserves_distinct_minor_findings_sharing_id(tmp_path):
    findings = [minor(), minor(path="other.py", confidence="low")]
    backlog = ri.build_review_backlog(findings, at_loop_cap=False, quest_review=True)
    log = tmp_path / "deferred.jsonl"
    lineage = dict(
        deferred_by_quest="test",
        deferred_at="now",
        defer_reason="minor",
        proposed_followup="later",
    )
    assert ri.append_deferred_findings(log, backlog["items"], lineage) == 2
    assert ri.append_deferred_findings(log, backlog["items"], lineage) == 0


def test_arbiter_evidence_cannot_be_swapped_for_an_empty_pair(tmp_path):
    q = tmp_path
    start(q, "workflow")
    slot(q, "code-reviewer-a", [_finding()])
    slot(q, "code-reviewer-b", [])
    slot(q, "review-arbiter", [_finding(severity="high")])
    run(q, "publish-review")
    p = q / "phase_03_review"
    backlog = json.loads((p / "review_backlog.json").read_text())
    write(p / "review_findings.json", [])
    write(p / "review_backlog.json", dict(backlog, items=[]))
    run(q, "check-review", "--complete", ok=False)


def test_republishing_does_not_reset_a_saved_decision(tmp_path):
    start(tmp_path, "solo")
    slot(tmp_path, "code-reviewer-a", [minor()])
    run(tmp_path, "publish-review")
    p = tmp_path / "phase_03_review/review_backlog.json"
    saved = json.loads(p.read_text())
    saved["items"][0]["decision"] = "needs_human_decision"
    write(p, saved)
    run(tmp_path, "publish-review", ok=False)
    run(tmp_path, "check-review", "--complete", ok=False)
    assert json.loads(p.read_text()) == saved


def test_explicit_rereview_invalidates_clean_legacy_pair(tmp_path):
    q = tmp_path
    write(q / "state.json", dict(phase="reviewing", quest_mode="solo", fix_iteration=1))
    slot(q, "code-reviewer-a", [])
    p = q / "phase_03_review"
    write(p / "review_findings.json", [])
    write(p / "review_backlog.json", ri.build_review_backlog([], at_loop_cap=False))
    run(q, "check-review", "--complete")
    transition_state(q, expected_phase="reviewing", target_phase="reviewing")
    slot(q, "code-reviewer-a", [])
    run(q, "check-review", "--complete", ok=False)
    run(q, "publish-review")
    run(q, "check-review", "--complete")
    assert json.loads((q / "state.json").read_text())["fix_iteration"] == 1


def test_arbiter_cannot_publish_over_unrepaired_reviewer_risk(tmp_path):
    start(tmp_path, "workflow")
    slot(tmp_path, "code-reviewer-a", [_finding(severity="info")], "fixer")
    slot(tmp_path, "code-reviewer-b", [])
    slot(tmp_path, "review-arbiter", [])
    assert "medium" in run(tmp_path, "publish-review", ok=False)
    assert not (tmp_path / "phase_03_review/review_backlog.json").exists()


@pytest.mark.parametrize(
    "severity, decision", [("medium", "defer"), ("high", "needs_human_decision")]
)
def test_at_cap_material_fix_reaches_human_review_but_cannot_complete(
    tmp_path, severity, decision
):
    start(tmp_path, "solo")
    slot(
        tmp_path,
        "code-reviewer-a",
        [_finding(severity=severity, confidence="high")],
        "fixer",
    )
    run(tmp_path, "publish-review", "--at-loop-cap")
    backlog = tmp_path / "phase_03_review/review_backlog.json"
    assert json.loads(backlog.read_text())["items"][0]["decision"] == decision
    run(tmp_path, "check-review")
    run(tmp_path, "check-review", "--complete", ok=False)


def test_at_cap_empty_fix_request_still_fails_before_routing(tmp_path):
    start(tmp_path, "solo")
    slot(tmp_path, "code-reviewer-a", [], "fixer")
    run(tmp_path, "publish-review", "--at-loop-cap")
    run(tmp_path, "check-review", ok=False)
