"""Run completion commands with a fake upstream and a counting installer."""

import fcntl
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECK = Path("scripts/quest_update_check.sh")
WORKFLOW = Path(".skills/quest/delegation/workflow.md")


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project with spaces"
    (root / "scripts").mkdir(parents=True)
    (root / ".ai").mkdir()
    (root / ".ai/allowlist.json").write_text("{}")
    (root / ".quest-version").write_text("a" * 40)
    shutil.copy2(ROOT / CHECK, root / CHECK)
    shutil.copytree(ROOT / "scripts/quest_runtime", root / "scripts/quest_runtime")
    subprocess.run(["git", "init", "-q", root], check=True)
    monkeypatch.setenv("REAL_GIT", shutil.which("git"))
    installer = root / "scripts/quest_installer.sh"
    installer.write_text('echo "$PWD" >> "$CALLS"\nexit "${INSTALL_EXIT:-0}"\n')
    installer.chmod(0o755)
    git = tmp_path / "git"
    git.write_text("""#!/bin/bash
if [[ "$1" != ls-remote ]]; then exec "$REAL_GIT" "$@"; fi
echo remote >> "$CALLS"
[[ "$*" == "ls-remote https://github.com/KjellKod/quest.git refs/heads/main" ]] || exit 1
printf '%s\\trefs/heads/main\\n' "$REMOTE"
exit "${GIT_EXIT:-0}"
""")
    git.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("REMOTE", "b" * 40)
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    monkeypatch.delenv("QUEST_REPO_ROOT", raising=False)
    return root


def calls():
    log = Path(os.environ["CALLS"])
    return log.read_text().splitlines() if log.exists() else []


def check(root, owner=None, layout="embedded"):
    return subprocess.check_output(
        ["bash", root / CHECK, owner or root, layout],
        cwd=root.parent,
        text=True,
        stdin=subprocess.DEVNULL,
    ).strip()


def test_opt_out_invalid_settings_and_ambiguous_layouts_stay_offline(project):
    config = project / ".ai/allowlist.json"
    for value in [
        '{"update_check":{"enabled":false}}',
        "{",
        "[]",
        '{"update_check":{"enabled":"true"}}',
        '{"update_check":{"interval_days":0}}',
    ]:
        config.write_text(value)
        assert check(project) == "skipped"
    config.unlink()
    assert check(project) == "skipped"
    config.write_text("{}")
    for layout in ["parent", "unknown", ""]:
        assert check(project, layout=layout) == "skipped"
    target = project / "secondary"
    target.mkdir()
    (target / ".quest-version").write_text("c" * 40)
    assert check(project, owner=target) == "skipped"
    shutil.copy2(ROOT / ".quest-source", project)
    assert check(project) == "skipped"
    (project / ".quest-source").unlink()
    (project / ".quest-version").unlink()
    assert check(project) == "skipped"
    assert not (project / ".quest-last-check").exists()
    assert calls() == []


def test_incomplete_installation_skips_quietly(project, capfd):
    shutil.rmtree(project / "scripts/quest_runtime")
    assert check(project) == "skipped"
    assert capfd.readouterr().err == ""
    assert calls() == []


def test_overlapping_check_skips_while_another_holds_the_version_lock(project):
    with (project / ".quest-version").open() as version:
        fcntl.flock(version, fcntl.LOCK_EX)
        assert check(project) == "skipped"
    assert calls() == []
    assert check(project) == "available"
    assert calls() == ["remote"]


def test_conflicting_owner_stays_offline(project, monkeypatch):
    monkeypatch.setenv("QUEST_REPO_ROOT", str(project.parent))
    assert check(project) == "skipped"
    assert calls() == []


def test_installer_would_redirect_to_enclosing_repository(project):
    subprocess.run(["git", "init", "-q", project.parent], check=True)
    (project / ".git").rename(project / "saved-git")
    assert check(project) == "skipped"
    assert calls() == []


def test_success_respects_default_and_configured_interval(project, monkeypatch):
    assert check(project) == "available"
    last = project / ".quest-last-check"
    last.write_text(str(int(time.time()) - 3 * 86400))
    assert check(project) == "skipped"
    (project / ".ai/allowlist.json").write_text(
        json.dumps({"update_check": {"interval_days": 2}})
    )
    monkeypatch.setenv("REMOTE", "a" * 40)
    assert check(project) == "current"
    assert check(project) == "skipped"
    assert calls() == ["remote", "remote"]


def test_network_failure_never_offers_install_or_advances_timestamp(
    project, monkeypatch
):
    monkeypatch.setenv("GIT_EXIT", "1")
    assert check(project) == "unavailable"
    assert not (project / ".quest-last-check").exists()
    assert calls() == ["remote"]


def test_installed_completion_requires_one_explicit_yes(installed_candidate, project):
    root, _, _ = installed_candidate
    assert (ROOT / ".quest-source").is_file()
    assert not (root / ".quest-source").exists()
    assert (root / CHECK).is_file()
    shutil.copy2(project / "scripts/quest_installer.sh", root / "scripts")
    section = (
        (root / WORKFLOW)
        .read_text()
        .split("10. **Check for Quest updates:**")[1]
        .split("## Q&A")[0]
    )
    probe, install = re.findall(r"```bash\n(.*?)```", section, re.S)
    env = dict(
        os.environ, owner_root=str(root), installation_root=str(root), layout="embedded"
    )
    env.pop("update_reply", None)

    def run(block, **extra):
        return subprocess.run(
            ["bash", "-eu", "-c", block],
            cwd=project,
            env={**env, **extra},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )

    env.pop("update_status", None)
    result = run(
        probe + '\n[[ "$update_status" == available && -z "$update_reply" ]]',
        update_reply="yes",
    )
    assert result.returncode == 0 and result.stdout.strip() == "available"
    for reply in [
        {},
        {"update_reply": ""},
        {"update_reply": "no"},
        {"update_reply": "maybe"},
    ]:
        assert run(install, update_status="available", **reply).returncode == 0
    assert run(install, update_status="skipped", update_reply="yes").returncode == 0
    assert calls() == ["remote"]
    consent = dict(update_status="available", update_reply="yes")
    assert run(install, owner_root=str(project), **consent).returncode == 0
    assert calls() == ["remote"]
    assert run(install, **consent).returncode == 0
    assert calls() == ["remote", str(root)]

    # A refused migration must propagate, without a retry.
    Path(os.environ["CALLS"]).unlink()
    assert run(install, INSTALL_EXIT="1", **consent).returncode == 1
    assert calls() == [str(root)]
