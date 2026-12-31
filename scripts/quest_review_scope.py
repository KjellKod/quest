#!/usr/bin/env python3
"""Capture pre-edit Git state, then publish one scoped patch for a review round."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quest_runtime.layout import quest_owner, role_installation, source_workspace


def git(root: Path, *args: str, data: bytes = b"", **extra: str) -> bytes:
    # A caller may be running inside a different Git worktree or hook.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        env={**env, **extra},
        input=data,
        capture_output=True,
        check=True,
    ).stdout


def head(root: Path) -> str:
    if git(root, "rev-parse", "--revs-only", "HEAD").strip():
        return git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    return git(root, "hash-object", "-t", "tree", "--stdin").decode().strip()


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def fingerprint(path: Path) -> str:
    # Hash the link itself. Never follow a directory replaced by a symlink.
    if path.parent.resolve() != path.parent:
        return "deleted"
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return "deleted"
    if stat.S_ISLNK(mode):
        return "link:" + digest(os.fsencode(os.readlink(path)))
    if stat.S_ISDIR(mode):
        if (path / ".git").exists():
            return "gitlink:" + head(path)
        return "deleted"
    if not stat.S_ISREG(mode):
        raise ValueError(f"Cannot review special file {path}")
    h = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            h.update(chunk)
    return f"{mode & 0o111}:{h.hexdigest()}"


def changes(root: Path, base: str) -> dict[str, str]:
    tracked = git(
        root, "diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base, "--"
    )
    new = git(root, "ls-files", "-z", "--others", "--exclude-standard")
    names = {
        os.fsdecode(s)
        for s in (tracked + new).split(b"\0")
        if s and not s.endswith(b"/")
    }
    return {
        name: fingerprint(root / name)
        for name in sorted(names)
        if ".quest" not in Path(name).parts
    }


@dataclass
class Baseline:
    root: str
    base: str
    dirty: dict[str, str]
    recovered: bool


@dataclass
class Change:
    path: str
    token: str
    overlap: bool
    recovered: bool
    history: str
    baseline_only: bool


def capture(root: Path, saved: Path, base: str | None) -> None:
    if saved.exists():
        if json.loads(saved.read_text())["root"] != str(root) or base:
            raise ValueError("Cannot replace a saved workspace baseline")
        return
    if base:
        if not re.fullmatch(r"[0-9a-f]{7,64}", base):
            raise ValueError("Recovery requires a known starting commit ID")
        revision = (
            git(root, "rev-parse", "--verify", base + "^{commit}").decode().strip()
        )
        baseline = Baseline(str(root), revision, {}, True)
    else:
        revision = head(root)
        baseline = Baseline(str(root), revision, changes(root, revision), False)
    with saved.open("x") as f:
        json.dump(asdict(baseline), f)


def candidates(label: str, root: Path, saved: Path) -> tuple[str, dict[str, Change]]:
    if not saved.exists():
        raise ValueError(
            f"Missing baseline for {label}. Recover the start commit before review. Committed work may be missing."
        )
    raw = saved.read_bytes()
    start = Baseline(**json.loads(raw))
    if not re.fullmatch(r"[0-9a-f]{40,64}", start.base) or not isinstance(
        start.dirty, dict
    ):
        raise ValueError(f"Invalid baseline for {label}")
    if start.root != str(root):
        raise ValueError(f"Workspace {label} no longer matches its baseline")
    base = start.base
    tip = head(root)
    history, context = "linear", ""
    if base != tip and git(root, "cat-file", "-t", base).strip() == b"commit":
        if git(root, "rev-list", "-1", f"{tip}..{base}"):
            history, context = "diverged", tip
        else:
            merge = git(root, "rev-list", "-1", "--merges", f"{base}..{tip}")
            if merge:
                history, context = "merged", merge.decode().strip()
    found = {}
    baseline_id = digest(raw)
    diff = changes(root, base)
    # A reset to HEAD can erase an initial local edit without leaving a Git diff.
    for name in sorted(diff.keys() | start.dirty.keys()):
        current = diff.get(name, "restored")
        if start.dirty.get(name) == current:
            continue
        path = f"{label}/{name}"
        identity = json.dumps([baseline_id, path, current, context]).encode()
        found[name] = Change(
            path,
            digest(identity)[:24],
            name in start.dirty,
            start.recovered,
            history,
            name not in diff,
        )
    return base, found


def render(
    root: Path, base: str, selected: dict[str, Change]
) -> tuple[bytes, int, bool]:
    """Stage only attributed paths in a disposable index and object store."""
    selected = {name: item for name, item in selected.items() if not item.baseline_only}
    if not selected:
        return b"", 0, False
    objects = git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(
            GIT_INDEX_FILE=str(Path(tmp) / "index"),
            GIT_OBJECT_DIRECTORY=tmp,
            GIT_ALTERNATE_OBJECT_DIRECTORIES=json.dumps(
                os.fsdecode(objects.rstrip(b"\n")), ensure_ascii=False
            ),
        )
        git(root, "read-tree", base, **env)
        paths = b"".join(os.fsencode(name) + b"\0" for name in selected)
        git(
            root,
            "update-index",
            "--add",
            "--remove",
            "--replace",
            "-z",
            "--stdin",
            data=paths,
            **env,
        )
        diff = (
            "diff",
            "--cached",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            base,
        )
        stats = git(root, *diff, "--numstat", "-z", "--", **env)
        loc, binary = 0, False
        emitted = set()
        for row in stats.split(b"\0"):
            if not row:
                continue
            added, removed, name = row.split(b"\t", 2)
            emitted.add(os.fsdecode(name))
            if added == b"-":
                binary = True
            else:
                loc += int(added) + int(removed)
        if emitted != selected.keys():
            raise ValueError(
                "Patch differs from selected paths. Check renames, filters or concurrent edits."
            )
        return git(root, *diff, "--binary", "--", **env), loc, binary


def build(
    folder: Path, roots: dict[str, Path], include: set[str], exclude: set[str]
) -> int:
    review = folder.parent / "phase_03_review"
    review.mkdir(exist_ok=True)
    patch = review / "review_diff.patch"
    manifest = review / "review_scope.json"
    patch.unlink(missing_ok=True)
    manifest.unlink(missing_ok=True)
    if {p.stem for p in folder.glob("*.baseline")} - roots.keys():
        raise ValueError("Include every previously captured workspace in this review")
    plans = {
        label: candidates(label, root, folder / f"{label}.baseline")
        for label, root in roots.items()
    }
    choices = folder / "choices.json"
    if choices.is_symlink():
        raise ValueError("Scope choices must stay in the quest directory")
    saved: dict[str, bool] = json.loads(choices.read_text()) if choices.exists() else {}
    if not isinstance(saved, dict) or not all(
        isinstance(value, bool) for value in saved.values()
    ):
        raise ValueError(
            "Invalid saved scope choices. Recover the decisions before dispatch."
        )
    items = [item for _, files in plans.values() for item in files.values()]
    if include & exclude or (include | exclude) - {item.token for item in items}:
        raise ValueError(
            "Conflicting or stale scope decisions. Run build again without answers."
        )
    saved.update({token: True for token in include})
    saved.update({token: False for token in exclude})
    pending = [asdict(item) for item in items if item.token not in saved]
    if pending:
        print(json.dumps({"pending": pending}))
        return 2

    # Labels disambiguate this round. Deferred scans use stable brief paths.
    quest = folder.parent
    state = quest / "state.json"
    primary = source_workspace(
        quest, json.loads(state.read_text()) if state.exists() else {}
    )
    owner = quest_owner(quest)
    sections = []
    files = []
    loc, binary = 0, False
    for label, (base, found) in plans.items():
        selected = {k: v for k, v in found.items() if saved[v.token]}
        content, count, has_binary = render(roots[label], base, selected)
        sections.append(f"\n### Workspace: {label}\n".encode() + content)
        root = roots[label]
        for name, change in selected.items():
            path = root / name
            if path.is_relative_to(primary):
                path = path.relative_to(primary)
            elif path.is_relative_to(owner):
                path = path.relative_to(owner)
            files.append({**asdict(change), "write_scope": [str(path)]})
        loc += count
        binary |= has_binary
    for label, root in roots.items():
        if candidates(label, root, folder / f"{label}.baseline") != plans[label]:
            raise ValueError(
                "Workspace changed during patch preparation. Rebuild before dispatch."
            )
    summary = {
        "patch": str(patch),
        "manifest": str(manifest),
        "file_count": len(files),
        "loc": loc,
        "binary": binary,
    }
    patch.write_bytes(b"".join(sections))
    manifest.write_text(
        json.dumps(
            {
                **summary,
                "workspaces": {k: str(v) for k, v in roots.items()},
                "files": files,
            },
            indent=2,
        )
    )
    choices.write_text(json.dumps({item.token: saved[item.token] for item in items}))
    print(json.dumps(summary))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["capture", "build"])
    parser.add_argument("--quest-dir", type=Path, required=True)
    parser.add_argument(
        "--workspace", action="append", required=True, metavar="LABEL=/absolute/root"
    )
    parser.add_argument(
        "--base", help="Recover a missing baseline from a verified starting commit"
    )
    parser.add_argument("--include", action="append", default=[])
    parser.add_argument("--exclude", action="append", default=[])
    args = parser.parse_args()
    try:
        q = args.quest_dir.resolve(strict=True)
        quest_owner(q)
        role_installation(q)
        if q.parent.name != ".quest" or not q.is_dir():
            raise ValueError("Expected the active .quest/<id> directory")
        folder = q / "review_scope"
        if folder.is_symlink() or (q / "phase_03_review").is_symlink():
            raise ValueError("Review artifacts must stay in the quest directory")
        folder.mkdir(exist_ok=True)
        roots = {}
        for spec in args.workspace:
            label, _, path = spec.partition("=")
            if (
                not re.fullmatch("[A-Za-z0-9_-]+", label)
                or not Path(path).is_absolute()
            ):
                raise ValueError("Specify --workspace LABEL=/absolute/root")
            root = Path(path).resolve(strict=True)
            if label in roots or root in roots.values():
                raise ValueError("Duplicate workspace or label")
            if (
                Path(
                    os.fsdecode(git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))
                ).resolve()
                != root
            ):
                raise ValueError(
                    f"{label} is not a Git root. Use notes for non-Git targets."
                )
            roots[label] = root
        if args.command == "capture":
            if args.include or args.exclude or (args.base and len(roots) != 1):
                raise ValueError("Capture a recovered baseline one workspace at a time")
            for label, root in roots.items():
                capture(root, folder / f"{label}.baseline", args.base)
            print(json.dumps({"captured": list(roots)}))
            return 0
        if args.base:
            raise ValueError("Use --base only for capture")
        return build(folder, roots, set(args.include), set(args.exclude))
    except subprocess.CalledProcessError as error:
        print(
            json.dumps(
                {
                    "error": f"Git {error.cmd[4]} failed. Check workspace, baseline and history before dispatch."
                }
            )
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"error": str(error)}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
