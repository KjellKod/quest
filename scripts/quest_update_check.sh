#!/usr/bin/env bash
# Usage: bash quest_update_check.sh <absolute-owner-root> <layout>
# Report availability only. Consent and installation belong to the chat workflow.
# Exclude site packages so a partial install cannot import another checkout.
exec python3 -I -B -S - "${BASH_SOURCE[0]}" "$@" <<'PY'
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


def check():
    if len(sys.argv) != 4 or sys.argv[3] != "embedded":
        return "skipped"
    root = Path(sys.argv[1]).resolve().parent.parent
    owner = Path(sys.argv[2])
    if not owner.is_absolute() or owner.resolve() != root:
        return "skipped"
    if os.path.lexists(root / ".quest-source") or not (root / "scripts/quest_installer.sh").is_file():
        return "skipped"

    sys.path.insert(0, str(root / "scripts"))
    try:
        import fcntl
        from quest_runtime.layout import check_owner

        check_owner(root)
        config = json.loads((root / ".ai/allowlist.json").read_text(encoding="utf-8"))
        settings = config.get("update_check", {}) if isinstance(config, dict) else None
        if not isinstance(settings, dict) or settings.get("enabled", True) is not True:
            return "skipped"
        days = settings.get("interval_days", 7)
        if type(days) is not int or days < 1:
            return "skipped"
        # The installer changes directory to Git's top level. Never offer another root.
        top = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=root, stderr=subprocess.DEVNULL, text=True,
        ).strip()
        if not top or Path(top).resolve() != root:
            return "skipped"
        # Only one completion checks this installation. Others can finish immediately.
        with (root / ".quest-version").open(encoding="ascii") as version:
            fcntl.flock(version, fcntl.LOCK_EX | fcntl.LOCK_NB)
            local = version.read().strip()
            if not re.fullmatch("[0-9a-f]{40}", local):
                return "skipped"
            return check_if_due(root, local, days)
    except (ImportError, OSError, ValueError, subprocess.SubprocessError):
        return "skipped"


def check_if_due(root: Path, local: str, days: int) -> str:
    stamp = root / ".quest-last-check"
    now = int(time.time())
    if stamp.is_symlink() or (stamp.exists() and now - int(stamp.read_text()) < days * 86400):
        return "skipped"

    ref = "refs/heads/main"
    try:
        remote = subprocess.check_output(
            ["git", "ls-remote", "https://github.com/KjellKod/quest.git", ref],
            cwd=root, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, text=True,
        ).split()
        if len(remote) != 2 or remote[1] != ref or not re.fullmatch("[0-9a-f]{40}", remote[0]):
            return "unavailable"
        stamp.write_text(f"{now}\n")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return "unavailable"
    return "current" if local == remote[0] else "available"


print(check())
PY
