"""Exercise state and startup from real workspaces without model calls."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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
    role = "arbiter" if mode == "workflow" else "plan-reviewer-a"
    write(p / f"handoff_{role}.json", dict(status="complete", next="builder"))
    return q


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
        for role in ("planner", "builder", "code-reviewer"):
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
            write(p / "review_findings.json", [])
            write(
                p / "review_backlog.json", build_review_backlog([], at_loop_cap=False)
            )
            for slot in ("ab" if mode == "workflow" else "a"):
                (p / f"review_code-reviewer-{slot}.md").write_text("Clean")
                write(
                    p / f"handoff_code-reviewer-{slot}.json",
                    dict(status="complete", next=None),
                )
                write(p / f"review_findings_code-reviewer-{slot}.json", [])
            phase = "plan"
            for target, cwd in [
                ("plan_reviewed", repo_b),
                ("presenting", plain),
                ("presentation_complete", repo_a),
                ("building", repo_b),
                ("reviewing", plain),
                ("complete", repo_a),
            ]:
                if phase == "building":
                    write(
                        q / "phase_02_implementation/handoff.json",
                        dict(status="complete", next="code_review"),
                    )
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
