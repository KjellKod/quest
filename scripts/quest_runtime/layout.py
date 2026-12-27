"""Resolve Quest policy from its state directory, independently of the code cwd."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def check_owner(owner: Path) -> None:
    """A checkout sharing the owner's .quest may name it, never replace it."""
    override = os.environ.get("QUEST_REPO_ROOT")
    if override is None:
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


def snapshot_settings(quest_dir: Path, installation: Path) -> Path:
    """Save the chooser inputs for a new quest. Never copy another project's grants."""
    config = quest_owner(quest_dir) / ".ai/allowlist.json"
    try:
        settings = json.loads(config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if config.is_symlink():
            raise
        defaults = json.loads(
            (installation / ".ai/allowlist.json").read_text(encoding="utf-8")
        )
        settings = {
            "models": defaults["models"],
            "effort": defaults["effort"],
            "auto_approve_phases": {"implementation": False},
        }
    if not isinstance(settings, dict):
        raise ValueError("Expected an object in .ai/allowlist.json")
    snapshot = quest_dir / "logs/allowlist_snapshot.json"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    with snapshot.open("x", encoding="utf-8") as out:
        json.dump(settings, out, indent=2)
        out.write("\n")
    return snapshot


if __name__ == "__main__":
    # The shell validator uses the same resolver as the state CLI.
    try:
        print(quest_owner(Path(sys.argv[1])))
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
