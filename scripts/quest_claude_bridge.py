#!/usr/bin/env python3
"""Thin bridge: Codex context -> Claude CLI (`claude --print`).

This script shells out to Claude CLI and returns either plain text or
structured JSON for non-interactive orchestration flows.

Quest defaults to the background-agent runner (`claude --bg`). The bridge
requires explicit opt-in and works in daemonless contexts such as CI and
containers. It can be API-metered depending on credentials. Selection lives in
`.ai/allowlist.json` `claude_role_transport` + scripts/quest_preflight.sh.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

EXIT_EFFORT_REJECTED = 3
EXIT_MODEL_REJECTED = 9
_MODEL_REJECTION_STDOUT_TAIL_CHARS = 4096
_MODEL_REJECTED_RE = re.compile(
    r"(?:(?:there(?:'s| is)\s+an\s+)?(?:issue|problem)\s+with\s+the\s+selected\s+model"
    r"|(?:invalid|unknown|unsupported)\s+selected\s+model)"
    r"(?:\s*(?:\(|:)\s*([A-Za-z0-9._:/-]+))?",
    re.IGNORECASE,
)
_EFFORT_REJECTED_RE = re.compile(
    r"^error: (?:option ['\"]--effort(?: <[^>\r\n]+>)?['\"] argument [^\r\n]+? is invalid\b"
    r"|unknown option ['\"]--effort['\"]"
    r"|invalid value for --effort(?=[:= \t\r\n]|$))[^\r\n]*",
    re.IGNORECASE | re.MULTILINE,
)


def _classify_model_rejection(stdout: str, stderr: str) -> str | None:
    """Return the rejected model parsed from narrow CLI evidence, or "".

    Stderr is CLI-owned. Stdout is the full agent response, so only its bounded
    tail is eligible: scanning earlier prose would misclassify an agent that
    merely discussed model-selection errors before failing for another reason.
    None means no rejection; an empty string means rejection with no model name.
    """
    evidence = "\n".join(
        part for part in (stderr, stdout[-_MODEL_REJECTION_STDOUT_TAIL_CHARS:]) if part
    )
    match = _MODEL_REJECTED_RE.search(evidence)
    if match is None:
        return None
    return (match.group(1) or "").strip(").,;: ")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Call Claude CLI from a Codex-driven shell workflow."
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--prompt", help="Prompt text")
    source.add_argument(
        "--prompt-file", help="Read prompt from file (or '-' for stdin)"
    )

    parser.add_argument(
        "--output-format",
        choices=["text", "json"],
        default="json",
        help="Claude output format (default: json)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=1800.0,
        help="Command timeout seconds (default: 1800)",
    )
    parser.add_argument(
        "--model",
        default="",
        help="Optional Claude model override (passed through if provided)",
    )
    parser.add_argument("--agents", help="Session agent definitions as JSON")
    parser.add_argument("--agent", default="", help="Optional Claude session persona")
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument(
        "--system-prompt",
        default="",
        help="Optional system prompt passed through to Claude CLI.",
    )
    parser.add_argument(
        "--append-system-prompt",
        default="",
        help="Optional appended system prompt passed through to Claude CLI.",
    )
    parser.add_argument(
        "--permission-mode",
        choices=[
            "acceptEdits",
            "bypassPermissions",
            "default",
            "dontAsk",
            "plan",
            "auto",
        ],
        default="default",
        help="Claude CLI permission mode (default: default).",
    )
    parser.add_argument(
        "--max-budget-usd",
        type=float,
        default=None,
        help="Optional Claude CLI max budget for the call.",
    )
    parser.add_argument(
        "--add-dir",
        action="append",
        default=[],
        help="Additional directories to allow tool access to. Repeatable.",
    )
    parser.add_argument(
        "--allowed-tools",
        default="",
        help="Optional allowed tools list passed through to Claude CLI.",
    )
    parser.add_argument(
        "--disallowed-tools",
        default="",
        help="Optional disallowed tools list passed through to Claude CLI.",
    )
    parser.add_argument(
        "--json-wrap",
        action="store_true",
        help="Wrap result in a stable JSON envelope",
    )
    return parser.parse_args(argv)


def read_prompt(args: argparse.Namespace) -> str:
    if args.prompt is not None:
        prompt = args.prompt
    elif args.prompt_file:
        if args.prompt_file == "-":
            prompt = sys.stdin.read()
        else:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    else:
        if sys.stdin.isatty():
            raise ValueError("No prompt provided. Use --prompt/--prompt-file or stdin.")
        prompt = sys.stdin.read()

    if not prompt.strip():
        raise ValueError("Prompt is empty.")
    return prompt


def run_claude(
    prompt: str,
    output_format: str,
    timeout: float,
    model: str,
    system_prompt: str,
    append_system_prompt: str,
    permission_mode: str,
    max_budget_usd: float | None,
    add_dirs: list[str],
    allowed_tools: str,
    disallowed_tools: str,
    effort: str | None = None,
    persona: str | None = None,
    agents: str | None = None,
) -> dict[str, Any]:
    cmd = ["claude", "--print", prompt, "--output-format", output_format]
    # `claude` is the runtime-family sentinel meaning account-default model —
    # never a CLI model name (defense-in-depth mirroring the bg runner; the
    # quest layer normalizes it away, but direct callers reach here unfiltered).
    child_env = os.environ.copy()
    if model and model != "claude":
        cmd.extend(["--model", model])
        child_env["CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK"] = "1"
    if effort:
        cmd.extend(["--effort", effort])
        child_env["CLAUDE_CODE_EFFORT_LEVEL"] = effort
    if agents:
        cmd.extend(["--agents", agents])
    if persona:
        cmd.extend(["--agent", persona])
    if system_prompt:
        cmd.extend(["--system-prompt", system_prompt])
    if append_system_prompt:
        cmd.extend(["--append-system-prompt", append_system_prompt])
    if permission_mode != "default":
        cmd.extend(["--permission-mode", permission_mode])
    if max_budget_usd is not None:
        cmd.extend(["--max-budget-usd", str(max_budget_usd)])
    for add_dir in add_dirs:
        cmd.extend(["--add-dir", add_dir])
    if allowed_tools:
        cmd.extend(["--allowed-tools", allowed_tools])
    if disallowed_tools:
        cmd.extend(["--disallowed-tools", disallowed_tools])

    try:
        cp = subprocess.run(
            cmd,
            env=child_env,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        result = {
            "status": "ok" if cp.returncode == 0 else "error",
            "exit_code": cp.returncode,
            "stdout": cp.stdout,
            "stderr": cp.stderr,
            "command": cmd,
        }
        # Only a completed, non-zero Claude process is eligible. CLI-missing
        # and TimeoutExpired have their own stable 127/124 contracts below.
        if cp.returncode != 0:
            # In print mode stdout belongs to the agent response.
            if effort and _EFFORT_REJECTED_RE.search(cp.stderr):
                result["status"] = "effort_rejected"
                return result
            parsed_rejected_model = _classify_model_rejection(cp.stdout, cp.stderr)
            if parsed_rejected_model is not None:
                result["status"] = "model_rejected"
                if model == "claude":
                    result["rejected_model"] = None
                else:
                    result["rejected_model"] = model or parsed_rejected_model or None
        return result
    except FileNotFoundError:
        return {
            "status": "error",
            "exit_code": 127,
            "stdout": "",
            "stderr": "claude CLI not found in PATH",
            "command": cmd,
        }
    except subprocess.TimeoutExpired as err:
        return {
            "status": "timeout",
            "exit_code": 124,
            "stdout": (err.stdout or ""),
            "stderr": f"Timed out after {timeout}s",
            "command": cmd,
        }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        prompt = read_prompt(args)
    except (ValueError, OSError) as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    result = run_claude(
        prompt=prompt,
        output_format=args.output_format,
        timeout=args.timeout,
        model=args.model,
        effort=args.effort,
        persona=args.agent,
        agents=args.agents,
        system_prompt=args.system_prompt,
        append_system_prompt=args.append_system_prompt,
        permission_mode=args.permission_mode,
        max_budget_usd=args.max_budget_usd,
        add_dirs=args.add_dir,
        allowed_tools=args.allowed_tools,
        disallowed_tools=args.disallowed_tools,
    )

    if args.json_wrap:
        payload = {
            "status": result["status"],
            "exit_code": result["exit_code"],
            "stderr": result["stderr"].strip(),
            "response": result["stdout"].strip(),
        }
        print(json.dumps(payload, ensure_ascii=True))
    else:
        if result["stdout"]:
            print(result["stdout"], end="")
        if result["status"] != "ok":
            msg = result["stderr"].strip() or f"claude exited {result['exit_code']}"
            print(msg, file=sys.stderr)

    if result["status"] == "ok":
        return 0
    if result["status"] == "effort_rejected":
        return EXIT_EFFORT_REJECTED
    if result["status"] == "model_rejected":
        return EXIT_MODEL_REJECTED
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
