"""Review the actual Git changes without disturbing any source workspace."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from quest_runtime.review_intelligence import scan_deferred_backlog

HELPER = Path("scripts/quest_review_scope.py")
ROOT = Path(__file__).resolve().parents[2]


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


def repo(root):
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Test")
    (root / "same").write_text("original\n")
    (root / "remove").write_text("old\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "start")
    return root


@pytest.fixture
def quest(tmp_path):
    q = tmp_path / "parent owner/.quest/example"
    q.mkdir(parents=True)
    return q


def invoke(q, command, *workspaces, options=(), code=0, install=ROOT):
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            install / HELPER,
            command,
            "--quest-dir",
            q,
            *[item for ws in workspaces for item in ("--workspace", ws)],
            *options,
        ],
        text=True,
        capture_output=True,
        cwd=q.parent.parent,
        env={**os.environ, "QUEST_REPO_ROOT": str(q.parent.parent)},
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def decisions(pending, exclude=()):
    return [
        arg
        for item in pending["pending"]
        for arg in (
            "--exclude" if item["path"] in exclude else "--include",
            item["token"],
        )
    ]


def test_installed_review_combines_two_roots_and_late_worktree(
    quest, tmp_path, installed_candidate
):
    install, _, _ = installed_candidate
    assert (install / HELPER).is_file()
    workflow = (install / ".skills/quest/delegation/workflow.md").read_text()
    review = workflow.split("### Step 5: Review Phase")[1]
    prompts = re.findall(
        r"You are (?:Code Reviewer [AB]|the Review Arbiter Agent)\..*?```", review, re.S
    )
    assert len(prompts) == 5  # Both slots, full and fast, plus the arbiter.
    fixer = review.split("**Invoke Fixer**")[1].split("**Artifact preparation**")[0]
    builder = (
        workflow.split("**Invoke Builder**")[1]
        .split("Prompt:", 1)[1]
        .split("**Atomic transition:**", 1)[0]
    )
    for prompt in (builder, fixer):
        assert all(
            key in prompt
            for key in ("quest_review_scope.py", "quest_dir", "workspace labels")
        )
    for prompt in [*prompts, fixer]:
        assert "Non-Git targets:" in prompt
        assert "review_diff.patch" in prompt and "review_scope.json" in prompt
        assert "git diff" not in prompt
    a = repo(tmp_path / "first project")
    b = tmp_path / "linked checkout"
    git(a, "worktree", "add", "--detach", "-q", str(b))
    first, late = f"api={a}", f"web={b}"
    invoke(quest, "capture", first, install=install)
    assert not (quest / "phase_02_implementation").exists()
    (a / "same").write_text("committed\n")
    git(a, "commit", "-qam", "change")
    (a / "remove").unlink()
    (a / "staged file").write_text("staged\n")
    git(a, "add", "staged file")
    (a / "new").write_text("untracked\n")
    (a / ".quest").symlink_to(quest.parent)
    invoke(quest, "capture", late, install=install)
    (b / "same").write_text("unstaged\n")
    git(b, "mv", "remove", "renamed")
    (b / "binary").write_bytes(b"\0bytes")
    before = [git(r, "status", "--porcelain") for r in (a, b)]
    pending = invoke(quest, "build", first, late, code=2, install=install)
    paths = {f["path"] for f in pending["pending"]}
    assert paths == {
        "api/same",
        "api/new",
        "api/remove",
        "api/staged file",
        "web/same",
        "web/remove",
        "web/renamed",
        "web/binary",
    }
    summary = invoke(
        quest, "build", first, late, options=decisions(pending), install=install
    )
    patch = Path(summary["patch"]).read_text()
    assert all(
        s in patch
        for s in (
            "api",
            "web",
            "+committed",
            "+unstaged",
            "+staged",
            "+untracked",
            "GIT binary patch",
            "deleted file mode",
            "renamed",
        )
    )
    assert ".quest/" not in patch
    manifest = json.loads(Path(summary["manifest"]).read_text())
    assert {f["path"] for f in manifest["files"]} == paths
    assert summary["file_count"] == 8 and summary["loc"] == 9 and summary["binary"]
    assert before == [git(r, "status", "--porcelain") for r in (a, b)]


def test_dirty_start_private_paths_and_second_round(quest, tmp_path):
    root = repo(tmp_path / "project")
    w = f"code={root}"
    (root / "same").write_text("preexisting\n")
    (root / "private").write_text("private contents\n")
    invoke(quest, "capture", w)
    assert all(
        "preexisting" not in f.read_text() for f in quest.rglob("*") if f.is_file()
    )
    (root / "same").write_text("overlap\n")
    (root / "unknown").write_text("sensitive data\n")
    invoke(quest, "capture", w)
    scan = invoke(quest, "build", w, code=2)
    candidates = {f["path"]: f for f in scan["pending"]}
    assert set(candidates) == {"code/same", "code/unknown"}
    assert candidates["code/same"]["overlap"]
    assert "sensitive data" not in json.dumps(scan)
    assert not list(quest.rglob("*.patch"))
    result = invoke(quest, "build", w, options=decisions(scan, ["code/unknown"]))
    patch = Path(result["patch"])
    assert "+overlap" in patch.read_text() and "sensitive" not in patch.read_text()
    assert json.loads(Path(result["manifest"]).read_text())["files"][0]["overlap"]
    assert invoke(quest, "build", w) == result
    (root / "same").write_text("changed again\n")
    changed = invoke(quest, "build", w, code=2)
    assert [i["path"] for i in changed["pending"]] == ["code/same"]
    assert not patch.exists()
    assert changed["pending"][0]["token"] != candidates["code/same"]["token"]
    invoke(quest, "build", w, options=decisions(changed))
    assert "+changed again" in patch.read_text() and "+overlap" not in patch.read_text()


def test_resume_requires_known_start_and_detects_lost_ancestry(quest, tmp_path):
    root = repo(tmp_path / "repo")
    w = f"target={root}"
    start = git(root, "rev-parse", "HEAD")
    (root / "new").write_text("belongs\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "already built")
    assert "baseline" in invoke(quest, "build", w, code=1)["error"].lower()
    invoke(quest, "capture", w, options=["--base", start])
    scan = invoke(quest, "build", w, code=2)
    assert scan["pending"][0]["path"] == "target/new"
    assert scan["pending"][0]["recovered"]
    invoke(quest, "build", w, options=decisions(scan))
    git(root, "checkout", "--orphan", "other")
    git(root, "commit", "-qm", "different history")
    scan = invoke(quest, "build", w, code=2)
    assert scan["pending"][0]["history"] == "diverged"


def test_merge_and_new_repository_do_not_mix_scope(quest, tmp_path):
    root = repo(tmp_path / "project")
    other = tmp_path / "another repo"
    git(tmp_path, "init", "-q", str(other))
    a, b = f"app={root}", f"docs={other}"
    invoke(quest, "capture", a)
    git(root, "switch", "-qc", "upstream")
    (root / "other").write_text("not ours\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "independent")
    git(root, "switch", "-q", "-")
    (root / "same").write_text("ours\n")
    git(root, "commit", "-qam", "ours")
    git(root, "merge", "--no-edit", "upstream")
    invoke(quest, "capture", b)
    (other / "same").write_text("different workspace\n")
    invoke(quest, "build", a, code=1)
    scan = invoke(quest, "build", a, b, code=2)
    assert {f["path"] for f in scan["pending"] if f["history"] == "merged"} == {
        "app/other",
        "app/same",
    }
    answer = decisions(scan, ["app/other"])
    result = invoke(quest, "build", a, b, options=answer)
    patch = Path(result["patch"]).read_text()
    assert (
        "not ours" not in patch and "different workspace" in patch and "+ours" in patch
    )
    (other / "same").write_text("changed between answers\n")
    invoke(quest, "build", a, b, options=answer, code=1)
    assert not Path(result["patch"]).exists()


def test_reverting_preexisting_work_remains_visible_without_saving_it(quest, tmp_path):
    root = repo(tmp_path / "project")
    w = f"app={root}"
    (root / "same").write_text("local work\n")
    invoke(quest, "capture", w)
    git(root, "restore", "same")
    scan = invoke(quest, "build", w, code=2)
    (item,) = scan["pending"]
    assert item["overlap"] and item["baseline_only"]
    result = invoke(quest, "build", w, options=decisions(scan))
    assert result["file_count"] == 1 and result["loc"] == 0
    assert "local work" not in Path(result["patch"]).read_text()


def test_invalid_saved_answer_never_shares_an_excluded_file(quest, tmp_path):
    root = repo(tmp_path / "project")
    w = f"app={root}"
    invoke(quest, "capture", w)
    (root / "secret").write_text("private\n")
    scan = invoke(quest, "build", w, code=2)
    token = scan["pending"][0]["token"]
    saved = quest / "review_scope/choices.json"
    saved.write_text(json.dumps({token: "false"}))
    invoke(quest, "build", w, code=1)
    assert not list(quest.rglob("*.patch"))


def test_submodule_pointer_change_requires_new_scope_decision(quest, tmp_path):
    root = repo(tmp_path / "project")
    sub = repo(root / "module")
    git(root, "add", "module")
    git(root, "commit", "-qm", "add module")
    w = f"app={root}"
    invoke(quest, "capture", w)
    for value in ("first", "second"):
        (sub / "same").write_text(value)
        git(sub, "commit", "-qam", value)
        scan = invoke(quest, "build", w, code=2)
        assert [f["path"] for f in scan["pending"]] == ["app/module"]
        result = invoke(quest, "build", w, options=decisions(scan))
        assert git(sub, "rev-parse", "HEAD") in Path(result["patch"]).read_text()


def test_deferred_scan_keeps_brief_paths_distinct_from_review_labels(tmp_path):
    owner = repo(tmp_path / "project")
    q = owner / ".quest/example"
    q.mkdir(parents=True)
    nested = repo(owner / "backend")
    roots = [f"main={owner}", f"service={nested}"]
    invoke(q, "capture", *roots)
    for root in (owner, nested):
        (root / "same").write_text("edit\n")
    scan = invoke(q, "build", *roots, code=2)
    result = invoke(q, "build", *roots, options=decisions(scan))
    files = json.loads(Path(result["manifest"]).read_text())["files"]
    backlog = q / "backlog.jsonl"
    backlog.write_text(
        "".join(
            json.dumps({"path": f["path"], "write_scope": f["write_scope"]}) + "\n"
            for f in files
        )
    )
    for brief_path, label in [("same", "main"), ("backend/same", "service")]:
        (match,) = scan_deferred_backlog(backlog, {brief_path})
        assert match["path"] == label + "/same"
