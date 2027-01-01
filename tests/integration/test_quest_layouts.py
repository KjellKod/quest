"""Exercise state and startup from real workspaces without model calls."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import stage_distribution
from test_quest_effort_install import EFFORT_PROMPT, run_interactive_installer
from quest_runtime import layout
from quest_runtime.orchestration import DEFAULT_MODELS, write_default_from_allowlist
from quest_runtime.review_intelligence import build_review_backlog

ROOT = Path(__file__).resolve().parents[2]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def run(cwd, *command, override=None):
    env = dict(os.environ, PYTHONPATH="")
    env.pop("QUEST_REPO_ROOT", None)
    if override is not None:
        env["QUEST_REPO_ROOT"] = str(override)
    return subprocess.run(command, cwd=cwd, env=env, text=True, capture_output=True)


def git(cwd, *args):
    cwd.mkdir(exist_ok=True)
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True)


def plan(owner, mode="workflow", suffix=""):
    q = owner / ".quest" / (mode + suffix)
    write(
        q / "state.json",
        dict(phase="plan", quest_mode=mode, plan_iteration=1, fix_iteration=0),
    )
    write_default_from_allowlist(
        q / "orchestration.json",
        DEFAULT_MODELS,
        effort=dict.fromkeys(DEFAULT_MODELS, "medium"),
        quest_mode=mode,
    )
    p = q / "phase_01_plan"
    p.mkdir()
    (p / "plan.md").write_text("Test change")
    (p / "review_plan-reviewer-a.md").write_text("Ready")
    if mode == "workflow":
        (p / "review_plan-reviewer-b.md").write_text("Ready")
        (p / "arbiter_verdict.md").write_text("Ready")
        write(p / "review_findings.json", [])
        write(
            p / "review_backlog.json",
            build_review_backlog([], phase="plan", at_loop_cap=False),
        )
        for slot in ("a", "b"):
            write(
                p / f"handoff_plan-reviewer-{slot}.json",
                dict(
                    status="complete",
                    next="arbiter",
                    plan_iteration=1,
                    user_replan_generation=None,
                ),
            )
    role = "arbiter" if mode == "workflow" else "plan-reviewer-a"
    write(
        p / f"handoff_{role}.json",
        dict(
            status="complete",
            next="builder",
            plan_iteration=1,
            user_replan_generation=None,
        ),
    )
    return q


def state_command(scripts, q, *args, cwd=None):
    return run(
        cwd or q.parent.parent,
        sys.executable,
        scripts / "quest_state.py",
        "--quest-dir",
        q,
        *args,
    )


@pytest.mark.parametrize("mode", ["workflow", "solo"])
def test_legacy_build_without_approval_stops_before_transition(tmp_path, mode):
    q = plan(tmp_path, mode)
    state = json.loads((q / "state.json").read_text())
    state["phase"] = "presentation_complete"
    write(q / "state.json", state)
    before = (q / "state.json").read_bytes()

    result = state_command(
        ROOT / "scripts",
        q,
        "--transition",
        "building",
        "--expect-phase",
        "presentation_complete",
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "approval" in (result.stdout + result.stderr).lower()
    assert (q / "state.json").read_bytes() == before


def ready_for_build(owner, mode, suffix):
    q = plan(owner, mode, suffix)
    state = json.loads((q / "state.json").read_text())
    state["phase"] = "presentation_complete"
    write(q / "state.json", state)
    return q


def prepare_approval(scripts, q):
    result = state_command(
        scripts,
        q,
        "--prepare-build-approval",
        "--expect-phase",
        "presentation_complete",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["build_approval"]


def answer_build(scripts, q, answer, source="build_gate"):
    return state_command(
        scripts,
        q,
        "--record-build-answer",
        answer,
        "--source",
        source,
        "--expect-phase",
        "presentation_complete",
    )


def reviewed_for_build(scripts, owner, mode, suffix):
    q = plan(owner, mode, suffix)
    phase = "plan"
    for target in ("plan_reviewed", "presenting", "presentation_complete"):
        result = state_command(
            scripts, q, "--transition", target, "--expect-phase", phase
        )
        assert result.returncode == 0, result.stdout + result.stderr
        phase = target
    return q


def test_installed_approval_survives_resume_and_blocks_changed_dispatch(
    installed_candidate, tmp_path
):
    installed, _, _ = installed_candidate
    parent = tmp_path / "parent installation"
    shutil.copytree(installed, parent, ignore=shutil.ignore_patterns(".git"))
    child = parent / "external target"
    git(child, "init", "-q")
    source = tmp_path / "candidate snapshot"
    git(source, "init", "-q")

    for owner in (source, installed, parent):
        scripts = owner / "scripts"
        write(
            owner / ".ai/allowlist.json",
            {"auto_approve_phases": {"implementation": True}},
        )
        for mode in ("workflow", "solo"):
            automatic_q = reviewed_for_build(scripts, owner, mode, "-automatic")
            automatic = answer_build(scripts, automatic_q, "approve", "automation")
            assert automatic.returncode == 0, automatic.stdout + automatic.stderr
            assert (
                json.loads(automatic.stdout)["build_approval"]["source"] == "automation"
            )
            for answer in ("refuse", "unclear"):
                q = reviewed_for_build(scripts, owner, mode, "-" + answer)
                config = (q / "orchestration.json").read_bytes()
                reviewed = (q / "phase_01_plan/plan.md").read_bytes()
                prepared = prepare_approval(scripts, q)
                frozen = q / prepared["plan_path"]
                assert frozen.read_bytes() == reviewed
                assert "phase_02_implementation" not in frozen.parts
                assert prepared["plan_sha256"] == hashlib.sha256(reviewed).hexdigest()
                assert prepared["plan_iteration"] == 1
                assert prepared["answer"] == "pending"
                assert prepared["requires_explicit"] is False
                recorded = answer_build(scripts, q, answer)
                assert recorded.returncode == 0, recorded.stdout + recorded.stderr
                assert prepare_approval(scripts, q)["answer"] == answer

                automatic = answer_build(scripts, q, "approve", "automation")
                assert automatic.returncode != 0
                assert (
                    json.loads((q / "state.json").read_text())["build_approval"][
                        "answer"
                    ]
                    == answer
                )
                approved = answer_build(scripts, q, "approve", "build_choice")
                assert approved.returncode == 0, approved.stdout + approved.stderr
                record = json.loads(approved.stdout)["build_approval"]
                assert record["source"] == "build_choice" and record["recorded_at"]
                entered = state_command(
                    scripts,
                    q,
                    "--transition",
                    "building",
                    "--expect-phase",
                    "presentation_complete",
                )
                assert entered.returncode == 0, entered.stdout + entered.stderr
                # A fresh process resumes between transition and builder dispatch.
                for cwd in (owner, child):
                    dispatch = state_command(scripts, q, "--approved-plan", cwd=cwd)
                    assert dispatch.returncode == 0, dispatch.stdout + dispatch.stderr
                    dispatched_path = Path(dispatch.stdout.strip())
                    assert dispatched_path.is_absolute()
                    assert dispatched_path.resolve() == frozen.resolve()
                    assert dispatched_path.read_bytes() == reviewed
                    inputs = state_command(scripts, q, "--builder-inputs", cwd=cwd)
                    assert inputs.returncode == 0, inputs.stderr
                    assert str(dispatched_path) in inputs.stdout
                    expected = (
                        "review_plan-reviewer-a.md"
                        if mode == "solo"
                        else "review_backlog.json"
                    )
                    assert expected in inputs.stdout
                (q / "phase_01_plan/plan.md").write_text(
                    "Unreviewed edit after approval"
                )
                changed = state_command(scripts, q, "--approved-plan", cwd=child)
                assert changed.returncode != 0
                assert frozen.read_bytes() == reviewed
                assert (q / "orchestration.json").read_bytes() == config


@pytest.mark.parametrize("approval_recorded", [False, True])
def test_plan_edit_blocks_approval_or_build_transition(tmp_path, approval_recorded):
    write(
        tmp_path / ".ai/allowlist.json",
        {"auto_approve_phases": {"implementation": True}},
    )
    q = ready_for_build(tmp_path, "workflow", "-changed")
    scripts = ROOT / "scripts"
    prepared = prepare_approval(scripts, q)
    frozen = q / prepared["plan_path"]
    reviewed = frozen.read_bytes()
    if approval_recorded:
        approved = answer_build(scripts, q, "approve")
        assert approved.returncode == 0, approved.stdout + approved.stderr
    (q / "phase_01_plan/plan.md").write_text("Changed before Build")

    result = (
        state_command(
            scripts,
            q,
            "--transition",
            "building",
            "--expect-phase",
            "presentation_complete",
        )
        if approval_recorded
        else answer_build(scripts, q, "approve")
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert (
        json.loads((q / "state.json").read_text())["phase"] == "presentation_complete"
    )
    assert frozen.read_bytes() == reviewed
    assert answer_build(scripts, q, "approve", "automation").returncode != 0


def assert_installed_review_contract(installation: Path) -> None:
    helper = Path("scripts/quest_review_scope.py")
    assert (installation / helper).read_bytes() == (ROOT / helper).read_bytes()
    for role in (
        "plan-reviewer",
        "arbiter",
        "code-reviewer",
        "review-arbiter",
        "builder",
        "fixer",
    ):
        instructions = Path(".skills/quest/agents") / f"{role}.md"
        assert (installation / instructions).read_bytes() == (
            ROOT / instructions
        ).read_bytes()
        wrapper = installation / ".claude/agents" / f"{role}.md"
        assert (
            wrapper.read_bytes()
            == (ROOT / ".claude/agents" / wrapper.name).read_bytes()
        )
        assert str(instructions) in wrapper.read_text()
    workflow = Path(".skills/quest/delegation/workflow.md")
    assert (installation / workflow).read_bytes() == (ROOT / workflow).read_bytes()


@pytest.mark.parametrize(
    "installed_candidate",
    ["67603ec", "7b956e0", "1d605f6", "bd04d7a", "d99e7b8", "c3c5ff3", "1.13.1"],
    indirect=True,
)
def test_direct_upgrade_requires_legacy_approval_and_preserves_completed_build(
    installed_candidate, tmp_path
):
    owner, env, command = installed_candidate
    saved = []
    for mode in ("workflow", "solo"):
        for phase in ("presentation_complete", "building"):
            q = ready_for_build(owner, mode, "-" + phase)
            state = json.loads((q / "state.json").read_text())
            state["phase"] = phase
            write(q / "state.json", state)
            if phase == "building":
                write(
                    q / "phase_02_implementation/handoff.json",
                    dict(status="complete", next="code_review"),
                )
                (q / "phase_02_implementation/implementation_notes.md").write_text(
                    "Saved completed builder work"
                )
            saved.append((q, phase, (q / "orchestration.json").read_bytes()))
    allowlist_path = owner / ".ai/allowlist.json"
    allowlist = allowlist_path.read_bytes()
    state_before = {q: (q / "state.json").read_bytes() for q, _, _ in saved}
    stage_distribution(tmp_path / "candidate snapshot")
    for attempt in range(2):
        # 1.13.1 requires consent for the effort format migration before upgrade.
        upgrade_command = (
            [arg for arg in command if arg != "--force"]
            if "effort" not in json.loads(allowlist)
            else command
        )
        upgraded = run_interactive_installer(upgrade_command, owner, env)
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        if attempt == 0 and "effort" not in json.loads(allowlist):
            assert EFFORT_PROMPT in upgraded.stdout
            migrated = json.loads(allowlist_path.read_bytes())
            effort = migrated.pop("effort")
            assert (
                effort
                == json.loads((ROOT / ".ai/allowlist.json").read_text())["effort"]
            )
            assert migrated == json.loads(allowlist)
            allowlist = allowlist_path.read_bytes()
        else:
            assert EFFORT_PROMPT not in upgraded.stdout
            assert allowlist_path.read_bytes() == allowlist
        assert_installed_review_contract(owner)
        for q, _, config in saved:
            assert (q / "state.json").read_bytes() == state_before[q]
            assert (q / "orchestration.json").read_bytes() == config

    scripts = owner / "scripts"
    for q, phase, config in saved:
        if phase == "building":
            # Completed legacy work proceeds to review without a repeated build.
            resumed = state_command(
                scripts, q, "--transition", "reviewing", "--expect-phase", "building"
            )
            assert resumed.returncode == 0, resumed.stdout + resumed.stderr
            assert (
                q / "phase_02_implementation/implementation_notes.md"
            ).read_text() == ("Saved completed builder work")
        else:
            denied = state_command(
                scripts,
                q,
                "--transition",
                "building",
                "--expect-phase",
                phase,
            )
            assert denied.returncode != 0
            assert prepare_approval(scripts, q)["requires_explicit"] is True
            assert answer_build(scripts, q, "approve", "automation").returncode != 0
            approved = answer_build(scripts, q, "approve")
            assert approved.returncode == 0, approved.stdout + approved.stderr
            resumed = state_command(
                scripts, q, "--transition", "building", "--expect-phase", phase
            )
            assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        assert (q / "orchestration.json").read_bytes() == config


def test_conflicting_override_rejected_before_writes(tmp_path):
    owner = tmp_path / "outer"
    nested = owner / "nested"
    owner.mkdir()
    git(owner, "init", "-q")
    git(nested, "init", "-q")
    q = plan(owner)
    plan(nested)
    before = (q / "state.json").read_bytes()
    for cmd in [
        ["bash", ROOT / "scripts/quest_validate-quest-state.sh", q, "plan"],
        [
            sys.executable,
            ROOT / "scripts/quest_state.py",
            "--quest-dir",
            q,
            "--status",
            "changed",
        ],
        [
            sys.executable,
            ROOT / "scripts/quest_state.py",
            "--quest-dir",
            q,
            "--transition",
            "plan_reviewed",
            "--expect-phase",
            "plan",
        ],
    ]:
        r = run(nested, *cmd, override=nested)
        assert r.returncode and "QUEST_REPO_ROOT" in r.stderr + r.stdout
        assert before == (q / "state.json").read_bytes()
        assert not (q / "logs").exists()
    r = run(
        owner,
        sys.executable,
        ROOT / "scripts/quest_startup_branch.py",
        "--slug",
        "sample",
        "--mode",
        "none",
        override=nested,
    )
    assert json.loads(r.stdout)["status"] == "blocked"


def test_shared_worktree_uses_owner_settings_from_any_cwd(tmp_path):
    owner = tmp_path / "owner"
    linked = tmp_path / "linked tree"
    git(owner, "init", "-q")
    git(
        owner,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    git(owner, "worktree", "add", "-b", "linked", str(linked))
    q = plan(owner, "solo")
    write(owner / ".ai/allowlist.json", {"gates": {"max_plan_iterations": 9}})
    write(linked / ".ai/allowlist.json", {"gates": {"max_plan_iterations": 6}})
    startup = run(
        tmp_path,
        sys.executable,
        ROOT / "scripts/quest_startup_branch.py",
        "--repo-root",
        linked,
        "--slug",
        "sample",
        "--mode",
        "none",
        override=linked,
    )
    assert json.loads(startup.stdout)["status"] == "skipped"
    assert json.loads(startup.stdout)["worktree_path"] == str(linked.resolve())
    # Older startup kept an existing linked checkout but saved a null path.
    legacy = dict(
        branch="linked", branch_mode="none", worktree_path=None, quest_symlink="present"
    )
    assert layout.source_workspace(q, json.loads(startup.stdout)) == linked.resolve()
    assert layout.source_workspace(q, legacy) == linked.resolve()
    replacement = tmp_path / "unrelated"
    git(replacement, "init", "-q", "-b", "linked")
    with pytest.raises(ValueError):
        layout.source_workspace(q, dict(legacy, worktree_path=str(replacement)))
    assert layout.source_workspace(q, {}) == owner.resolve()
    with pytest.raises(ValueError):
        layout.source_workspace(q, dict(legacy, branch="gone"))
    with pytest.raises(ValueError):
        layout.source_workspace(q, dict(legacy, worktree_path=str(tmp_path / "gone")))
    for cwd, override in [(tmp_path, None), (linked, linked), (linked, owner)]:
        result = run(
            cwd,
            "bash",
            ROOT / "scripts/quest_validate-quest-state.sh",
            linked / ".quest" / q.name,
            "plan",
            override=override,
        )
        assert result.returncode == 0 and "max 9" in result.stdout, (
            result.stdout + result.stderr
        )


def test_plain_directory_inside_repo_does_not_adopt_outer_repo(tmp_path):
    git(tmp_path, "init", "-q")
    plain = tmp_path / "ordinary"
    plain.mkdir()
    result = run(
        plain,
        sys.executable,
        ROOT / "scripts/quest_startup_branch.py",
        "--mode",
        "none",
        "--slug",
        "demo",
    )
    assert json.loads(result.stdout)["vcs_available"] is False
    assert not (tmp_path / ".quest").exists()
    q = plan(plain)
    write(plain / ".ai/allowlist.json", {"gates": {"max_plan_iterations": 7}})
    r = run(
        plain,
        "bash",
        ROOT / "scripts/quest_validate-quest-state.sh",
        q,
        "plan",
        override=plain,
    )
    assert r.returncode == 0 and "max 7" in r.stdout


def test_external_startup_uses_project_policy(tmp_path):
    install = tmp_path / "installation"
    owner = install / "project"
    q = owner / ".quest/demo"
    q.mkdir(parents=True)
    defaults = {
        "auto_approve_phases": {"implementation": True},
        "models": DEFAULT_MODELS,
        "effort": dict.fromkeys(DEFAULT_MODELS, "medium"),
        "role_permissions": {"builder_agent": {"file_write": ["**"]}},
    }
    write(install / ".ai/allowlist.json", defaults)
    layout.snapshot_settings(q, install)
    saved = json.loads((q / "logs/allowlist_snapshot.json").read_text())
    assert saved["auto_approve_phases"]["implementation"] is False
    assert "role_permissions" not in saved
    write_default_from_allowlist(
        q / "orchestration.json", saved["models"], effort=saved["effort"]
    )
    assert not (owner / ".ai").exists()
    (owner / ".ai").mkdir()
    (owner / ".ai/allowlist.json").write_text("{")
    with pytest.raises(ValueError):
        layout.snapshot_settings(owner / ".quest/bad", install)
    assert not (owner / ".quest/bad/logs").exists()
    r = run(
        install,
        "bash",
        ROOT / "scripts/quest_validate-quest-state.sh",
        plan(owner),
        "plan",
    )
    assert r.returncode and "allowlist.json" in r.stdout + r.stderr


@pytest.mark.parametrize(
    "bad", [{"gates": "bad"}, {"auto_approve_phases": {"implementation": "true"}}]
)
def test_malformed_owner_policy_never_becomes_defaults(tmp_path, bad):
    write(tmp_path / ".ai/allowlist.json", bad)
    q = plan(tmp_path)
    with pytest.raises(ValueError, match="allowlist.json"):
        layout.snapshot_settings(q, ROOT)
    result = run(
        tmp_path, "bash", ROOT / "scripts/quest_validate-quest-state.sh", q, "plan"
    )
    assert result.returncode and "allowlist.json" in result.stderr + result.stdout


def test_installed_full_and_solo_follow_one_owner_across_targets(
    installed_candidate, tmp_path, monkeypatch
):
    installed, env, _ = installed_candidate
    # Completion sweeps parked sessions. Never inspect the developer's CLI.
    cli = tmp_path / "bin/claude"
    cli.write_text("#!/bin/sh\necho '[]'\n")
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setenv("HOME", env["HOME"])
    parent = tmp_path / "outside in"
    shutil.copytree(installed, parent, ignore=shutil.ignore_patterns(".git"))
    repo_a = parent / "repo a"
    installed.rename(repo_a)
    repo_b = parent / "repo b"
    git(repo_b, "init", "-q")
    plain = parent / "ordinary"
    plain.mkdir()
    source = tmp_path / "candidate snapshot"
    git(source, "init", "-q")

    for owner, suffix in [(source, ""), (parent, ""), (repo_a, ""), (repo_a, "-rival")]:
        if suffix:
            assert not (repo_b / "scripts").exists()
            for folder in ("scripts", ".skills", ".agents", ".claude"):
                shutil.copytree(repo_a / folder, repo_b / folder)
            # A wrong helper lookup fails even if both copies otherwise match.
            (repo_b / "scripts/quest_review_intelligence.py").write_text(
                "raise SystemExit(1)"
            )
            write(
                repo_b / ".ai/allowlist.json",
                {
                    "auto_approve_phases": {"implementation": True},
                    "gates": {"max_plan_iterations": 7},
                },
            )
        scripts = owner / "scripts"
        assert_installed_review_contract(owner)
        for role in ("planner", "builder"):
            assert (owner / ".claude/agents" / f"{role}.md").is_file()
            assert (owner / ".skills/quest/agents" / f"{role}.md").is_file()
        startup = run(
            owner,
            sys.executable,
            scripts / "quest_startup_branch.py",
            "--mode",
            "none",
            "--slug",
            "demo",
        )
        assert (
            startup.returncode == 0
            and json.loads(startup.stdout)["status"] != "blocked"
        )
        for mode in ["workflow", "solo"]:
            q = plan(owner, mode, suffix)
            config = (q / "orchestration.json").read_bytes()
            p = q / "phase_03_review"
            phase = "plan"
            for target, cwd in [
                ("plan_reviewed", repo_b),
                ("presenting", plain),
                ("presentation_complete", repo_a),
                ("building", repo_b),
                ("reviewing", plain),
                ("complete", repo_a),
            ]:
                if target == "presenting":
                    prepared = state_command(
                        scripts, q, "--prepare-build-approval", "--expect-phase", phase
                    )
                    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
                if target == "building":
                    approved = state_command(
                        scripts,
                        q,
                        "--record-build-answer",
                        "approve",
                        "--source",
                        "build_gate",
                        "--expect-phase",
                        phase,
                    )
                    assert approved.returncode == 0, approved.stdout + approved.stderr
                if phase == "building":
                    write(
                        q / "phase_02_implementation/handoff.json",
                        dict(status="complete", next="code_review"),
                    )
                if target == "complete":
                    p.mkdir(exist_ok=True)
                    minor = dict(
                        finding_id="F1",
                        source="code-reviewer-a",
                        kind="code",
                        severity="low",
                        confidence="medium",
                        path="doc.md",
                        line=1,
                        summary="Typo",
                        why_it_matters="Readability",
                        evidence=["Repeated word"],
                        action="Remove word",
                        needs_test=False,
                        write_scope=["doc.md"],
                        related_acceptance_criteria=[],
                    )
                    for slot in ("ab" if mode == "workflow" else "a"):
                        findings = [minor] if mode == "solo" else []
                        (p / f"review_code-reviewer-{slot}.md").write_text(
                            "Typo" if findings else "Clean"
                        )
                        write(
                            p / f"handoff_code-reviewer-{slot}.json",
                            dict(status="complete", next="fixer" if findings else None),
                        )
                        write(
                            p / f"review_findings_code-reviewer-{slot}.json", findings
                        )
                    published = run(
                        cwd,
                        sys.executable,
                        scripts / "quest_review_intelligence.py",
                        "publish-review",
                        "--quest-dir",
                        q,
                    )
                    assert published.returncode == 0, published.stderr
                result = run(
                    cwd,
                    sys.executable,
                    scripts / "quest_state.py",
                    "--quest-dir",
                    q,
                    "--transition",
                    target,
                    "--expect-phase",
                    phase,
                    *(["--status", "complete"] if target == "complete" else []),
                    override=owner,
                )
                assert result.returncode == 0, result.stdout + result.stderr
                phase = target
            assert json.loads((q / "state.json").read_text())["phase"] == "complete"
            result = run(
                repo_b, sys.executable, scripts / "quest_complete.py", "--quest-dir", q
            )
            assert result.returncode == 0, result.stdout + result.stderr
            archived = owner / ".quest/archive" / q.name
            assert (archived / "orchestration.json").read_bytes() == config
    assert not (repo_b / ".quest").exists() and not (plain / ".quest").exists()


def test_completion_never_writes_to_an_enclosing_journal(tmp_path):
    outer = tmp_path / "docs/quest-journal"
    outer.mkdir(parents=True)
    owner = tmp_path / "nested"
    q = owner / ".quest/sample"
    write(q / "state.json", {"status": "complete", "slug": "sample"})
    cmd = [
        sys.executable,
        ROOT / "scripts/quest_complete.py",
        "--quest-dir",
        q,
        "--skip-archive",
        "--date",
        "2026-04-29",
    ]
    loose = tmp_path / "loose"
    write(loose / "state.json", {"status": "complete", "slug": "sample"})
    assert run(tmp_path, *[loose if arg == q else arg for arg in cmd]).returncode
    blocked = run(tmp_path, *cmd, override=tmp_path)
    assert blocked.returncode and "QUEST_REPO_ROOT" in blocked.stderr
    result = run(tmp_path, *cmd)
    assert result.returncode == 0, result.stderr
    assert (owner / "docs/quest-journal/sample_2026-04-29.md").is_file()
    assert not list(outer.iterdir())


@pytest.mark.parametrize("settings", [{"models": []}, {"models": {}, "effort": "high"}])
def test_chooser_rejects_invalid_defaults_before_snapshot(tmp_path, settings):
    write(tmp_path / ".ai/allowlist.json", settings)
    q = tmp_path / ".quest/sample"
    with pytest.raises(ValueError):
        layout.snapshot_settings(q, ROOT)
    assert not q.exists()


def test_submodule_owns_policy_and_journal_outside_git_metadata(tmp_path):
    upstream = tmp_path / "source"
    parent = tmp_path / "parent"
    git(upstream, "init", "-q", "-b", "main")
    git(
        upstream,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    git(parent, "init", "-q")
    git(
        parent,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(upstream),
        "nested",
    )
    sub = parent / "nested"
    write(
        sub / ".ai/allowlist.json",
        {"quest_startup": {"branch_mode": "none"}, "gates": {"max_plan_iterations": 7}},
    )
    cmd = [sys.executable, ROOT / "scripts/quest_startup_branch.py", "--slug", "demo"]
    assert json.loads(run(sub, *cmd).stdout)["requested_branch_mode"] == "none"
    assert not (sub / ".quest").is_symlink()
    q = plan(sub, "solo")
    result = run(
        parent, "bash", ROOT / "scripts/quest_validate-quest-state.sh", q, "plan"
    )
    assert result.returncode == 0 and "max 7" in result.stdout
    write(q / "state.json", {"status": "complete", "slug": "demo"})
    result = run(
        parent,
        sys.executable,
        ROOT / "scripts/quest_complete.py",
        "--quest-dir",
        q,
        "--skip-archive",
        "--date",
        "2026-04-29",
    )
    assert (
        result.returncode == 0
        and (sub / "docs/quest-journal/demo_2026-04-29.md").exists()
    )
    linked = tmp_path / "linked"
    git(sub, "worktree", "add", "-b", "worker", str(linked))
    assert json.loads(run(linked, *cmd).stdout)["requested_branch_mode"] == "none"
    assert (linked / ".quest").resolve() == sub / ".quest"
    assert not (parent / ".git/modules/.quest").exists()
    with pytest.raises(ValueError):
        layout.quest_owner(parent / ".git/modules/.quest/old")


@pytest.mark.parametrize("has_settings", [True, False])
def test_chooser_allows_omitted_model_overrides(tmp_path, has_settings):
    settings = json.loads((ROOT / ".ai/allowlist.json").read_text())
    del settings["models"]
    write(tmp_path / ".ai/allowlist.json", settings)
    owner = tmp_path if has_settings else tmp_path / "child"
    q = owner / ".quest/sample"
    snapshot = json.loads(layout.snapshot_settings(q, tmp_path).read_text())
    write_default_from_allowlist(
        q / "orchestration.json", snapshot["models"], effort=snapshot["effort"]
    )
    assert (
        json.loads((q / "orchestration.json").read_text())["models"] == DEFAULT_MODELS
    )


def test_historical_distribution_supports_python_without_tar_filters(
    tmp_path, monkeypatch
):
    extractall = tarfile.TarFile.extractall

    def legacy_extractall(archive, path):
        return extractall(archive, path)

    monkeypatch.setattr("conftest.tarfile", SimpleNamespace(open=tarfile.open))
    monkeypatch.setattr(tarfile.TarFile, "extractall", legacy_extractall)
    stage_distribution(tmp_path, "1.13.1")
    assert (tmp_path / ".quest-manifest").is_file()
    assert (tmp_path / "scripts/quest_installer.sh").is_file()
