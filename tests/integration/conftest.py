"""Shared real installer fixture with a local upstream."""

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
InstalledCandidate = tuple[Path, dict[str, str], list[str]]


def stage_distribution(snapshot: Path, revision: str | None = None) -> None:
    """Stage current files or a real historical distribution for the installer."""
    if revision is not None:
        archive = subprocess.run(
            ["git", "archive", revision], cwd=ROOT, capture_output=True, check=True
        )
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as files:
            if hasattr(tarfile, "data_filter"):
                files.extractall(snapshot, filter="data")
            else:
                # Only trusted repository archives reach this compatibility path.
                files.extractall(snapshot)
        return
    entries = (ROOT / ".quest-manifest").read_text().splitlines()
    for entry in entries:
        source = ROOT / entry
        if entry and not entry.startswith(("#", "[")) and source.is_file():
            dest = snapshot / entry
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
    shutil.copy2(ROOT / ".quest-manifest", snapshot / ".quest-manifest")
    shutil.copy2(ROOT / "scripts/quest_installer.sh", snapshot / "scripts")


@pytest.fixture
def installed_candidate(
    tmp_path: Path, request: pytest.FixtureRequest
) -> InstalledCandidate:
    """Run the real installer, replacing only remote git/curl boundaries."""
    snapshot = tmp_path / "candidate snapshot"
    snapshot.mkdir()
    stage_distribution(snapshot, getattr(request, "param", None))
    revision = "a" * 40
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real_git = shutil.which("git")
    git = bin_dir / "git"
    git.write_text(
        "#!/usr/bin/env python3\nimport os,sys\n"
        "if sys.argv[1] == 'ls-remote':\n"
        f" print('{revision}\\trefs/heads/quest/codex-cli-dispatch')\n"
        f"else: os.execv({real_git!r}, [{real_git!r}, *sys.argv[1:]])\n"
    )
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/usr/bin/env python3\nimport pathlib,sys\n"
        "args=sys.argv[1:]\nurl=next(a for a in args if a.startswith('https://'))\n"
        f"prefix='https://raw.githubusercontent.com/KjellKod/quest/{revision}/'\n"
        "assert url.startswith(prefix), url\n"
        f"path=pathlib.Path({str(snapshot)!r}) / url[len(prefix):]\n"
        "if not path.is_file(): sys.exit(22)\n"
        "if '-o' in args: pathlib.Path(args[args.index('-o')+1]).write_bytes(path.read_bytes())\n"
        "else: sys.stdout.buffer.write(path.read_bytes())\n"
    )
    for tool in (git, curl):
        tool.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    consumer = tmp_path / "installed consumer"
    consumer.mkdir()
    subprocess.run([real_git, "init", "-q", str(consumer)], check=True)
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PYTHONPATH": "",
    }
    command = [
        "bash",
        str(snapshot / "scripts/quest_installer.sh"),
        "--force",
        "--skip-self-update",
        "--branch",
        "quest/codex-cli-dispatch",
    ]
    result = subprocess.run(
        command, cwd=consumer, env=env, text=True, capture_output=True, timeout=180
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (consumer / ".quest-version").read_text().strip() == revision
    return consumer, env, command
