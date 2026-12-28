"""Resolve Quest policy from its state directory, independently of the code cwd."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def check_owner(owner: Path, *, linking: Path | None = None) -> None:
    """A checkout sharing the owner's .quest may name it, never replace it."""
    if ".git" in (owner / ".quest").resolve().parts:
        raise ValueError(
            "Recover the misplaced .quest directory from Git metadata before continuing"
        )
    override = os.environ.get("QUEST_REPO_ROOT")
    if override is None:
        return
    # Startup can identify the current linked checkout from Git before its
    # first .quest link exists. No other override gets this exception.
    if (
        linking
        and override.strip()
        and Path(override).resolve() == linking
        and not os.path.lexists(linking / ".quest")
    ):
        return
    if (
        not override.strip()
        or (Path(override) / ".quest").resolve() != (owner / ".quest").resolve()
    ):
        raise ValueError(
            "QUEST_REPO_ROOT conflicts with the workspace owning this quest"
        )


def quest_owner(quest_dir: Path) -> Path:
    parent = quest_dir.resolve().parent
    if parent.name == "archive" and parent.parent.name == ".quest":
        parent = parent.parent
    # Standalone validator callers may pass a loose directory outside .quest.
    owner = parent.parent if parent.name == ".quest" else Path.cwd()
    check_owner(owner)
    return owner


def role_installation(quest_dir: Path) -> Path:
    """Never dispatch through another installation when a quest pins one."""
    installation = Path(__file__).resolve().parents[2]
    state_path = quest_dir / "state.json"
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("Invalid quest state")
        saved = state.get("installation_root")
        if saved is not None and (
            not isinstance(saved, str)
            or not Path(saved).is_absolute()
            or Path(saved).resolve() != installation
        ):
            raise ValueError("Resume using the original Quest installation")
    return installation


def source_workspace(quest_dir: Path, state: dict[str, object]) -> Path:
    """Locate the primary checkout. A linked quest must never fall back to main."""
    owner = quest_owner(quest_dir)
    recorded = state.get("worktree_path")
    if (
        not recorded
        and state.get("quest_symlink") in (None, "n/a")
        and state.get("branch_mode") != "worktree"
    ):
        return owner

    # Older linked checkouts saved only the branch and symlink. Check even a
    # recorded path against Git because another repository can reuse the path.
    branch = state.get("branch")
    listing = subprocess.check_output(
        ["git", "-C", str(owner), "worktree", "list", "--porcelain", "-z"]
    )
    matches = []
    for entry in os.fsdecode(listing).split("\0\0"):
        path, *fields = entry.split("\0")
        if not branch or f"branch refs/heads/{branch}" not in fields:
            continue
        checkout = Path(path.removeprefix("worktree ")).resolve()
        if recorded and str(checkout) != recorded:
            continue
        if checkout != owner and (checkout / ".quest").resolve() == owner / ".quest":
            matches.append(checkout)
    if len(matches) != 1:
        raise ValueError("Cannot identify the original linked Quest worktree")
    return matches[0]


def read_settings(config: Path) -> dict[str, object] | None:
    """Missing settings allow defaults. Invalid gate settings must be reported."""
    try:
        settings = json.loads(config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if config.is_symlink():
            raise
        return None
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {config}: {exc}") from exc
    if not isinstance(settings, dict):
        raise ValueError(f"Expected an object in {config}")
    for key in ("gates", "solo", "auto_approve_phases"):
        if not isinstance(settings.get(key, {}), dict):
            raise ValueError(f"Expected {key} to be an object in {config}")
    if not isinstance(
        settings.get("auto_approve_phases", {}).get("implementation", False), bool
    ):
        raise ValueError(
            f"Expected a boolean for auto_approve_phases.implementation in {config}"
        )
    return settings


def snapshot_settings(quest_dir: Path, installation: Path) -> Path:
    """Save the chooser inputs for a new quest. Never copy another project's grants."""
    settings = read_settings(quest_owner(quest_dir) / ".ai/allowlist.json")
    if settings is None:
        defaults = read_settings(installation / ".ai/allowlist.json") or {}
        settings = {
            "models": defaults.get("models", {}),
            "effort": defaults.get("effort"),
            "auto_approve_phases": {"implementation": False},
        }
    settings.setdefault("models", {})
    for key in ("models", "effort"):
        if not isinstance(settings.get(key), dict):
            raise ValueError(f"Expected {key} to be an object in .ai/allowlist.json")
    snapshot = quest_dir / "logs/allowlist_snapshot.json"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    with snapshot.open("x", encoding="utf-8") as out:
        json.dump(settings, out, indent=2)
        out.write("\n")
    return snapshot


if __name__ == "__main__":
    # The shell validator uses the same resolver as the state CLI.
    try:
        owner = quest_owner(Path(sys.argv[1]))
        read_settings(owner / ".ai/allowlist.json")
        print(owner)
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
