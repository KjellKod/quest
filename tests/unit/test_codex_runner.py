"""Exercise the runner through an executable boundary, never a model call."""

import json
import os
import runpy
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from quest_runtime.build_approval import prepare_build_approval, record_build_answer

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts/quest_codex_runner.py"


@pytest.fixture
def cli(tmp_path, monkeypatch):
    executable = tmp_path / "bin" / "codex"
    executable.parent.mkdir()
    executable.write_text("#!" + sys.executable + "\n" + r"""
import hashlib, json, os, pathlib, signal, subprocess, sys, time
a = sys.argv[1:]
if a == ["exec", "--help"]:
    print("--json --cd --sandbox --model --config --add-dir --output-last-message --skip-git-repo-check")
elif a == ["login", "status"]:
    pathlib.Path(os.environ["CALLS"]).write_text("login")
    print(os.environ.get("LOGIN", "Logged in using ChatGPT"))
    sys.exit(1 if os.environ.get("LOGIN") == "none" else 0)
elif a == ["mcp", "list", "--json"]:
    print(os.environ.get("INVENTORY", "[]"))
else:
    p = sys.stdin.read()
    with pathlib.Path(os.environ["CALLS"]).with_suffix(".exec").open("a") as log:
        log.write("exec\n")
    pathlib.Path(os.environ["CAPTURE"]).write_text(json.dumps({
        "args": a, "prompt": p, "key": os.environ.get("CODEX_API_KEY"),
        "openai_key": os.environ.get("OPENAI_API_KEY"), "pid": os.getpid()}))
    mode = os.environ.get("MODE", "ok")
    print(os.environ.get("DIAGNOSTIC", ""), file=sys.stderr)
    if mode == "orphan":
        child_code = "import os,pathlib,signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); pathlib.Path(os.environ['CHILD']).write_text(str(os.getpid())); time.sleep(60)"
        subprocess.Popen([sys.executable, "-c", child_code])
        while not pathlib.Path(os.environ["CHILD"]).exists(): time.sleep(0.01)
    if os.environ.get("REVIEW_INPUT"):
        prose = pathlib.Path(os.environ["REVIEW_INPUT"]).read_text()
        pathlib.Path(os.environ["REVIEW_CAPTURE"]).write_text(prose)
        if not prose: sys.exit(8)
    if mode in ("timeout", "silent", "ignore_term"):
        if mode == "ignore_term": signal.signal(signal.SIGTERM, signal.SIG_IGN)
        child_code = "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)" if mode == "ignore_term" else "import time; time.sleep(60)"
        child = subprocess.Popen([sys.executable, "-c", child_code])
        pathlib.Path(os.environ["CHILD"]).write_text(str(child.pid))
        time.sleep(0.15 if mode == "silent" else 60)
        child.terminate(); child.wait()
    if mode in ("auth_failed", "model_rejected", "rate_limited"):
        print(json.dumps({"type":"turn.failed", "error":{"code": mode, "message": mode}}))
        sys.exit(1)
    if mode == "config_conflict":
        print(json.dumps({"type":"error", "message":"Authentication configuration conflicts with forced_login_method"}))
        sys.exit(1)
    if mode == "nonzero": sys.exit(7)
    if mode == "malformed": print("bad-json"); sys.exit(0)
    print(json.dumps({"type":"thread.started", "thread_id":"fixture-thread"}))
    print(json.dumps({"type":"turn.completed", "usage":{"input_tokens":1,"output_tokens":1}}))
    if mode != "empty_final": pathlib.Path(a[a.index("-o")+1]).write_text("done\n")
    if mode == "receipt_denied": (pathlib.Path(a[a.index("-o")+1]).parent / "receipt.json").mkdir()
    if os.environ.get("ROLE_OUTPUTS") and mode != "missing":
        for name, text in json.loads(os.environ["ROLE_OUTPUTS"]).items():
            pathlib.Path(name).write_text(text)
""")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(executable.parent) + os.pathsep + os.environ["PATH"])
    for key in ("CAPTURE", "CALLS", "CHILD"):
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return tmp_path


def invoke(cli, *args, prompt="hello"):
    result = subprocess.run(
        [sys.executable, str(RUNNER), *args, "--cwd", str(cli)],
        input=prompt,
        capture_output=True,
        text=True,
    )
    assert result.stdout, result.stderr
    return json.loads(result.stdout)


def task(cli, *args, prompt="hello"):
    return invoke(
        cli,
        "task",
        "--allow-non-git",
        "--output-dir",
        str(cli / "external outputs"),
        *args,
        prompt=prompt,
    )


def test_claude_dispatch_requires_runner():
    from quest_runtime.claude_runner import select_role_runtime

    result = select_role_runtime(orchestrator="claude", target_runtime="codex")
    assert result.runtime == "blocked"


@pytest.mark.parametrize("controls,match", [(False, True), (True, False)])
def test_native_codex_cannot_fall_back_to_cli(controls, match):
    from quest_runtime.claude_runner import select_role_runtime

    result = select_role_runtime(
        orchestrator="codex",
        target_runtime="codex",
        native_codex_available=controls,
        native_codex_settings_match=match,
        codex_runner_available=True,
    )
    assert result.runtime == "blocked" and result.entrypoint == ""


def role_fixture(cli, monkeypatch, agent="builder", phase="building"):
    from quest_runtime.artifacts import expected_artifacts_for_role

    quest = cli.with_name(cli.name + " quest artifacts")
    quest.mkdir(exist_ok=True)
    (quest / "orchestration.json").write_text(
        json.dumps(
            {
                "models": {agent: "gpt-saved"},
                "effort": {agent: "high"},
                "codex_auth_mode": "api-key",
            }
        )
    )
    (quest / "state.json").write_text(json.dumps({"phase": phase, "plan_iteration": 1}))
    if agent == "builder":

        (quest / "phase_01_plan").mkdir(exist_ok=True)
        (quest / "phase_01_plan/plan.md").write_text("Reviewed scope.\n")
        prepare_build_approval(quest, expected_phase=phase)
        record_build_answer(
            quest, answer="approve", source="build_gate", expected_phase=phase
        )
    paths = expected_artifacts_for_role(quest, phase, agent)
    next_role = {
        "builder": "code_review",
        "planner": "plan_review",
        "plan-reviewer-a": "arbiter",
        "plan-reviewer-b": "arbiter",
        "arbiter": "builder",
    }.get(agent)
    handoff = {
        "status": "complete",
        "next": next_role,
        "artifacts": [str(p) for p in paths if not p.name.startswith("handoff")],
        "summary": "Fixture result",
        "plan_iteration": 1,
        "user_replan_generation": None,
    }
    outputs = {
        str(path): (
            json.dumps(handoff)
            if path.name.startswith("handoff")
            else "[]" if "findings" in path.name else "artifact\n"
        )
        for path in paths
    }
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    monkeypatch.setenv("CODEX_API_KEY", "fixture-key")
    return quest, paths, outputs


def run_role(cli, quest, agent="builder", phase="building", *extra):
    return invoke(
        cli,
        "role",
        "--allow-non-git",
        "--quest-dir",
        str(quest),
        "--phase",
        phase,
        "--agent",
        agent,
        "--iter",
        "1",
        *extra,
    )


def test_role_forwards_saved_per_role_effort(cli, monkeypatch):
    quest, _, _ = role_fixture(cli, monkeypatch)
    path = quest / "orchestration.json"
    saved = json.loads(path.read_text())
    saved.pop("codex_reasoning_effort", None)
    saved["effort"] = {"builder": "low"}
    path.write_text(json.dumps(saved))
    result = run_role(cli, quest)
    assert result["result_kind"] == "complete"
    capture = json.loads((cli / "CAPTURE").read_text())
    assert 'model_reasoning_effort="low"' in capture["args"]


def test_role_model_rejection_preserves_saved_pin_and_auth_without_retry(
    cli, monkeypatch
):
    quest, _, _ = role_fixture(cli, monkeypatch)
    monkeypatch.setenv("MODE", "model_rejected")
    config = quest / "orchestration.json"
    before = config.read_bytes()

    result = run_role(cli, quest)

    assert result["result_kind"] == "model_rejected"
    assert result["retry_eligible"] is False
    assert result["auth_mode"] == "api-key"
    assert result["requested_model"] == "gpt-saved"
    assert result["requested_effort"] == "high"
    assert result["effective_model"] is None
    assert result["effective_effort"] is None
    capture = json.loads((cli / "CAPTURE").read_text())
    assert capture["args"][capture["args"].index("-m") + 1] == "gpt-saved"
    assert 'model_reasoning_effort="high"' in capture["args"]
    assert capture["key"] == "fixture-key"
    assert (cli / "CALLS.exec").read_text() == "exec\n"
    assert not (cli / "CALLS").exists()
    assert config.read_bytes() == before


def test_role_requires_current_valid_outputs(cli, monkeypatch):
    quest, paths, outputs = role_fixture(cli, monkeypatch)
    result = run_role(cli, quest)
    assert result["result_kind"] == "complete"
    assert result["auth_mode"] == "api-key"
    capture = json.loads((cli / "CAPTURE").read_text())
    assert capture["args"][capture["args"].index("-m") + 1] == "gpt-saved"
    assert 'model_reasoning_effort="high"' in capture["args"]
    assert str(quest) in capture["args"]
    monkeypatch.setenv("MODE", "missing")
    assert run_role(cli, quest)["result_kind"] == "artifact_missing"
    assert all(p.read_text() == "" for p in paths)
    monkeypatch.setenv("MODE", "ok")
    handoff_path = next(p for p in paths if p.name.startswith("handoff"))
    handoff = json.loads(outputs[str(handoff_path)])
    for change in ({"status": "needs_human"}, {"next": "builder"}, {"artifacts": []}):
        updated = dict(handoff, **change)
        monkeypatch.setenv(
            "ROLE_OUTPUTS",
            json.dumps(dict(outputs, **{str(handoff_path): json.dumps(updated)})),
        )
        assert run_role(cli, quest)["result_kind"] == "malformed_output"
    monkeypatch.setenv(
        "ROLE_OUTPUTS",
        json.dumps(
            dict(
                outputs,
                **{str(handoff_path): json.dumps(dict(handoff, status="blocked"))},
            )
        ),
    )
    assert run_role(cli, quest)["result_kind"] == "blocked"


@pytest.mark.parametrize("agent", ["code-reviewer-a", "code-reviewer-b"])
def test_initial_reviewer_iteration_zero_validates_fresh_outputs_and_logs(
    cli, monkeypatch, agent
):
    quest, paths, outputs = role_fixture(cli, monkeypatch, agent, "code_review")
    state = json.loads((quest / "state.json").read_text())
    state["fix_iteration"] = 0
    (quest / "state.json").write_text(json.dumps(state))
    for path in paths:
        path.parent.mkdir(exist_ok=True)
        path.write_text("stale output")
    result = run_role(cli, quest, agent, "code_review", "--iter", "0")
    assert result["result_kind"] == "complete"
    assert result["exit_code"] == 0 and result["cleanup"] == "complete"
    assert all(path.read_text() == outputs[str(path)] for path in paths)
    attempt = Path(result["attempt_dir"])
    assert attempt.parent.name == "iter-0"
    receipt = json.loads((attempt / "receipt.json").read_text())
    assert receipt["result_kind"] == "complete"
    assert receipt["attempt_dir"] == str(attempt)
    assert " | iter=0 | " in (quest / "logs/context_health.log").read_text()
    monkeypatch.setenv("MODE", "missing")
    failed = run_role(cli, quest, agent, "code_review", "--iter", "0")
    assert failed["result_kind"] == "artifact_missing"
    assert failed["attempt_dir"] != result["attempt_dir"]
    assert all(path.read_text() == "" for path in paths)


def test_negative_reviewer_iteration_rejected_before_dispatch(cli, monkeypatch):
    quest, _, _ = role_fixture(cli, monkeypatch, "code-reviewer-a", "code_review")
    result = run_role(cli, quest, "code-reviewer-a", "code_review", "--iter=-1")
    assert result["result_kind"] == "precondition_failed"
    assert result["exit_code"] == 1
    assert not (cli / "CAPTURE").exists()


def test_planner_predecessor_prevents_truncation_and_dispatch(cli, monkeypatch):
    quest, paths, outputs = role_fixture(cli, monkeypatch, "planner", "plan")
    for path in paths:
        path.parent.mkdir(exist_ok=True)
        path.write_text("preserved")
    (quest / "state.json").write_text(
        json.dumps({"phase": "plan", "plan_iteration": 2})
    )
    result = run_role(cli, quest, "planner", "plan")
    assert result["result_kind"] == "precondition_failed"
    assert all(path.read_text() == "preserved" for path in paths)
    assert not (cli / "CAPTURE").exists()


def test_plan_identity_and_findings_schema_are_validated(cli, monkeypatch):
    quest, paths, outputs = role_fixture(cli, monkeypatch, "arbiter", "plan_review")
    handoff_path = next(p for p in paths if p.name.startswith("handoff"))
    handoff = json.loads(outputs[str(handoff_path)])
    outputs[str(handoff_path)] = json.dumps(dict(handoff, plan_iteration=99))
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    assert (
        run_role(cli, quest, "arbiter", "plan_review")["result_kind"]
        == "malformed_output"
    )
    outputs[str(handoff_path)] = json.dumps(handoff)
    outputs[str(next(p for p in paths if "findings" in p.name))] = (
        '[{"kind":"invented"}]'
    )
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    assert (
        run_role(cli, quest, "arbiter", "plan_review")["result_kind"]
        == "malformed_output"
    )


def test_findings_retry_preserves_canonical_inputs(cli, monkeypatch):
    from quest_runtime.artifacts import expected_artifacts_for_role

    quest, ordinary, _ = role_fixture(cli, monkeypatch, "arbiter", "plan_review")
    for path in ordinary:
        path.parent.mkdir(exist_ok=True)
        path.write_text("canonical input")
    paths = expected_artifacts_for_role(
        quest, "plan_review", "arbiter", artifact_subset="findings-only"
    )
    handoff = {
        "status": "complete",
        "next": "builder",
        "artifacts": [str(paths[0])],
        "summary": "Repaired findings",
        "plan_iteration": 1,
        "user_replan_generation": None,
    }
    monkeypatch.setenv(
        "ROLE_OUTPUTS",
        json.dumps({str(paths[0]): "[]", str(paths[1]): json.dumps(handoff)}),
    )
    result = run_role(
        cli, quest, "arbiter", "plan_review", "--artifact-subset", "findings-only"
    )
    assert result["result_kind"] == "complete"
    assert all(path.read_text() == "canonical input" for path in ordinary)


def test_planner_runs_against_valid_sealed_predecessor(cli, monkeypatch):
    from quest_runtime.plan_iterations import snapshot_plan_iteration
    from test_plan_iteration_lifecycle import _write_completed_iteration

    quest, paths, outputs = role_fixture(cli, monkeypatch, "planner", "plan")
    phase = _write_completed_iteration(quest, decision="planner")
    snapshot = snapshot_plan_iteration(quest, 1)
    before = {p.name: p.read_bytes() for p in snapshot.iterdir() if p.is_file()}
    (quest / "state.json").write_text(
        json.dumps({"phase": "plan", "plan_iteration": 2, "quest_mode": "workflow"})
    )
    binding = json.loads((phase / "refinement_binding.json").read_text())
    handoff_path = next(p for p in paths if p.name.startswith("handoff"))
    handoff = json.loads(outputs[str(handoff_path)])
    handoff.update(
        plan_iteration=2,
        refinement_source_plan_iteration=1,
        refinement_verdict_sha256=binding["verdict_sha256"],
    )
    outputs[str(handoff_path)] = json.dumps(handoff)
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    assert run_role(cli, quest, "planner", "plan")["result_kind"] == "complete"
    assert before == {p.name: p.read_bytes() for p in snapshot.iterdir() if p.is_file()}


def test_cancellation_reaps_descendants(cli, monkeypatch):
    monkeypatch.setenv("MODE", "timeout")
    process = subprocess.Popen(
        [
            sys.executable,
            str(RUNNER),
            "task",
            "--allow-non-git",
            "--cwd",
            str(cli),
            "--output-dir",
            str(cli / "out"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    process.stdin.write("hello")
    process.stdin.close()
    deadline = time.monotonic() + 5
    while not (cli / "CHILD").exists() and time.monotonic() < deadline:
        time.sleep(0.03)
    assert (cli / "CHILD").exists()
    process.terminate()
    process.wait(timeout=5)
    result = json.loads(process.stdout.read())
    assert result["result_kind"] == "cancelled"
    assert result["cleanup"] == "complete"
    check = subprocess.run(
        ["ps", "-o", "stat=", "-p", (cli / "CHILD").read_text()],
        capture_output=True,
        text=True,
    )
    assert not check.stdout.strip() or check.stdout.strip().startswith("Z")


def test_parallel_review_roles_use_separate_attempts(cli, monkeypatch):
    quest, paths_a, outputs_a = role_fixture(
        cli, monkeypatch, "plan-reviewer-a", "plan_review"
    )
    _, paths_b, outputs_b = role_fixture(
        cli, monkeypatch, "plan-reviewer-b", "plan_review"
    )
    saved = json.loads((quest / "orchestration.json").read_text())
    saved["models"]["plan-reviewer-a"] = "gpt-saved"
    saved["effort"]["plan-reviewer-a"] = "high"
    (quest / "orchestration.json").write_text(json.dumps(saved))
    processes = []
    for agent, outputs in (
        ("plan-reviewer-a", outputs_a),
        ("plan-reviewer-b", outputs_b),
    ):
        env = dict(os.environ, ROLE_OUTPUTS=json.dumps(outputs))
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    str(RUNNER),
                    "role",
                    "--cwd",
                    str(cli),
                    "--quest-dir",
                    str(quest),
                    "--agent",
                    agent,
                    "--phase",
                    "plan_review",
                    "--iter",
                    "1",
                    "--allow-non-git",
                ],
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
    results = [json.loads(p.communicate("review", timeout=5)[0]) for p in processes]
    assert all(r["result_kind"] == "complete" for r in results)
    assert results[0]["attempt_dir"] != results[1]["attempt_dir"]
    assert all(
        p.read_text() == (outputs_a | outputs_b)[str(p)] for p in paths_a + paths_b
    )


def test_api_only_preflight_selection_is_persisted_and_dispatched(cli, monkeypatch):
    from quest_runtime.orchestration import (
        DEFAULT_MODELS,
        migrate_from_snapshot,
        write_default_from_allowlist,
    )

    quest, _, _ = role_fixture(cli, monkeypatch)
    monkeypatch.setenv("LOGIN", "none")
    monkeypatch.setenv("CODEX_API_KEY", "fixture-key")
    (cli / ".ai").mkdir()
    (cli / ".ai/allowlist.json").write_text(json.dumps({"codex_auth_mode": "api-key"}))
    cp = subprocess.run(
        [
            "bash",
            str(ROOT / "scripts/quest_preflight.sh"),
            "--orchestrator",
            "claude",
        ],
        cwd=cli,
        capture_output=True,
        text=True,
    )
    assert cp.returncode == 0, cp.stderr
    probe = json.loads(cp.stdout)
    assert probe["available"] is True
    selected = probe["checks"]["codex_auth_mode"]
    write_default_from_allowlist(
        quest / "orchestration.json",
        DEFAULT_MODELS,
        effort=dict.fromkeys(DEFAULT_MODELS, "medium"),
        orchestrator="claude",
        codex_available=probe["available"],
        codex_auth_mode=selected,
    )
    assert migrate_from_snapshot(quest) is False
    result = run_role(cli, quest)
    assert result["result_kind"] == "complete"
    assert result["auth_mode"] == selected == "api-key"
    assert not (cli / "CALLS").exists()
    saved = json.loads((quest / "orchestration.json").read_text())
    saved["codex_auth_mode"] = "accidental-billing"
    (quest / "orchestration.json").write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="codex_auth_mode"):
        migrate_from_snapshot(quest)


def test_missing_credentials_and_cli_are_distinct(cli, monkeypatch):
    assert task(cli, "--auth", "api-key")["result_kind"] == "auth_failed"
    monkeypatch.setenv("LOGIN", "none")
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-key")
    assert task(cli)["result_kind"] == "auth_failed"
    monkeypatch.setenv("PATH", str(cli / "empty-bin"))
    assert task(cli)["result_kind"] == "missing_cli"


def test_conflicting_auth_configuration_blocks_without_mutation_or_fallback(
    cli, monkeypatch
):
    config = cli / "config.toml"
    config.write_text('model_provider="custom-provider"\n')
    before = config.read_bytes()
    monkeypatch.setenv("MODE", "config_conflict")
    result = task(cli)
    assert result["result_kind"] == "auth_failed"
    assert result["auth_mode"] == "cached" and result["auth_kind"] == "chatgpt"
    assert result["retry_eligible"] is False
    assert config.read_bytes() == before
    assert len(list((cli / "external outputs/task/iter-1").iterdir())) == 1
    args = json.loads((cli / "CAPTURE").read_text())["args"]
    assert not any("model_provider=" in arg for arg in args)
    assert 'forced_login_method="chatgpt"' in args


def test_saved_api_identity_and_openai_key_mapping_are_explicit(cli, monkeypatch):
    monkeypatch.setenv("LOGIN", "Logged in using an API key")
    result = task(cli)
    assert result["result_kind"] == "complete"
    assert result["auth_mode"] == "cached" and result["auth_kind"] == "api-key"
    assert (
        'forced_login_method="api"' in json.loads((cli / "CAPTURE").read_text())["args"]
    )
    monkeypatch.setenv("OPENAI_API_KEY", "openai-boundary-key")
    assert task(cli, "--auth", "api-key")["result_kind"] == "complete"
    capture = json.loads((cli / "CAPTURE").read_text())
    assert capture["key"] == "openai-boundary-key" and capture["openai_key"] is None


def cleanup_fixture_process_group(cli):
    capture = cli / "CAPTURE"
    if capture.exists():
        try:
            os.killpg(json.loads(capture.read_text())["pid"], signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_term_resistant_parent_and_child_are_killed_and_reaped(cli, monkeypatch):
    monkeypatch.setenv("MODE", "ignore_term")
    try:
        result = task(cli, "--timeout", "0.3")
        assert result["result_kind"] == "timeout" and result["cleanup"] == "complete"
        parent = json.loads((cli / "CAPTURE").read_text())["pid"]
        child = int((cli / "CHILD").read_text())
        for pid in (parent, child):
            check = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
            )
            assert not check.stdout.strip() or check.stdout.strip().startswith("Z")
        assert result["retry_eligible"] is False
    finally:
        cleanup_fixture_process_group(cli)


def test_unverifiable_cleanup_blocks_retry(cli, monkeypatch):
    # Simulate an unavailable OS process-inventory boundary, after still doing
    # real TERM/KILL and reaping. Unknown survivors must never permit retry.
    ps = cli / "bin/ps"
    ps.write_text("#!" + sys.executable + "\nimport sys; sys.exit(1)\n")
    ps.chmod(0o755)
    monkeypatch.setenv("MODE", "ignore_term")
    try:
        result = task(cli, "--timeout", "0.3")
        assert result["result_kind"] == "teardown_failed"
        assert result["cleanup"] == "failed" and result["retry_eligible"] is False
        parent = json.loads((cli / "CAPTURE").read_text())["pid"]
        child = int((cli / "CHILD").read_text())
        for pid in (parent, child):
            check = subprocess.run(
                ["/bin/ps", "-o", "stat=", "-p", str(pid)],
                capture_output=True,
                text=True,
            )
            assert not check.stdout.strip() or check.stdout.strip().startswith("Z")
    finally:
        cleanup_fixture_process_group(cli)


def test_auth_mode_selects_only_requested_credentials(cli, monkeypatch):
    monkeypatch.setenv("CODEX_API_KEY", "boundary-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "other-secret")
    result = task(cli)
    assert result["result_kind"] == "complete"
    capture = json.loads((cli / "CAPTURE").read_text())
    assert capture["key"] is None and capture["openai_key"] is None
    assert 'forced_login_method="chatgpt"' in capture["args"]
    (cli / "CALLS").unlink()
    monkeypatch.setenv("LOGIN", "none")
    result = task(cli, "--auth", "api-key")
    assert result["result_kind"] == "complete"
    assert not (cli / "CALLS").exists()
    capture = json.loads((cli / "CAPTURE").read_text())
    assert capture["key"] == "boundary-secret"
    assert "boundary-secret" not in json.dumps(result)
    assert "boundary-secret" not in json.dumps(capture["args"])


def test_exec_propagates_settings_and_stdin(cli):
    prompt = "long unicode λ\n" * 20000
    result = task(
        cli,
        "--model",
        "gpt-fixture",
        "--effort",
        "high",
        "--sandbox",
        "workspace-write",
        prompt=prompt,
    )
    assert result["result_kind"] == "complete"
    capture = json.loads((cli / "CAPTURE").read_text())
    assert capture["prompt"] == prompt
    args = capture["args"]
    for flag, expected in [
        ("--cd", str(cli)),
        ("-m", "gpt-fixture"),
        ("--sandbox", "workspace-write"),
    ]:
        assert args[args.index(flag) + 1] == expected
    assert 'model_reasoning_effort="high"' in args
    assert args[-1] == "-" and prompt not in args
    assert "--ignore-user-config" not in args
    assert result["effective_model"] is None
    result = invoke(cli, "task", "--output-dir", str(cli / "out"))
    assert result["result_kind"] == "precondition_failed"


@pytest.mark.parametrize(
    "mode,kind",
    [
        ("nonzero", "invocation_error"),
        ("auth_failed", "auth_failed"),
        ("model_rejected", "model_rejected"),
        ("rate_limited", "rate_limited"),
        ("malformed", "malformed_output"),
        ("empty_final", "malformed_output"),
    ],
)
def test_failure_kinds_are_classified_distinctly(cli, monkeypatch, mode, kind):
    monkeypatch.setenv("MODE", mode)
    result = task(cli)
    assert result["result_kind"] == kind
    assert result["retry_eligible"] == (kind == "malformed_output")


def test_known_self_servers_are_disabled_without_changing_other_tools(cli, monkeypatch):
    monkeypatch.setenv(
        "INVENTORY",
        json.dumps(
            [
                {
                    "name": "odd.name",
                    "transport": {
                        "type": "stdio",
                        "command": "npx",
                        "args": ["-y", "codex-mcp-server"],
                    },
                },
                {
                    "name": "codex-cli",
                    "transport": {
                        "type": "stdio",
                        "command": "other",
                        "args": [],
                        "env": {"TOKEN": "secret"},
                    },
                },
            ]
        ),
    )
    result = task(cli)
    assert result["result_kind"] == "complete"
    assert result["disabled_self_servers"] == ["odd.name"]
    args = json.loads((cli / "CAPTURE").read_text())["args"]
    assert 'mcp_servers={"odd.name"={enabled=false}}' in args
    assert not any('"codex-cli"' in arg for arg in args)
    assert "secret" not in " ".join(args)
    monkeypatch.setenv("INVENTORY", "invalid")
    assert task(cli)["result_kind"] == "precondition_failed"


def test_timeout_and_silence_reap_descendants(cli, monkeypatch):
    monkeypatch.setenv("MODE", "timeout")
    result = task(cli, "--timeout", "0.2")
    assert result["result_kind"] == "timeout"
    assert result["cleanup"] == "complete"
    child = int((cli / "CHILD").read_text())
    check = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True
    )
    assert not check.stdout.strip() or check.stdout.strip().startswith("Z")
    monkeypatch.setenv("MODE", "silent")
    assert task(cli, "--timeout", "2")["result_kind"] == "complete"


def test_recovered_stderr_does_not_reject_valid_role(cli, monkeypatch):
    quest, _, _ = role_fixture(cli, monkeypatch)
    monkeypatch.setenv(
        "DIAGNOSTIC", "WARN stream error: rate limit reached; retrying after 2s"
    )
    result = run_role(cli, quest)
    assert result["result_kind"] == "complete"
    assert result["exit_code"] == 0


@pytest.mark.parametrize("timeout", ["invalid", "nan", "inf", "-inf", "0", "-1"])
def test_invalid_login_timeout_returns_structured_probe_failure(
    cli, monkeypatch, timeout
):
    monkeypatch.setenv("QUEST_CODEX_LOGIN_TIMEOUT_SECONDS", timeout)
    result = invoke(cli, "probe")
    assert result["available"] is False
    assert "finite positive" in " ".join(result["warnings"])
    assert not (cli / "CALLS").exists()


@pytest.mark.parametrize("timeout", ["nan", "inf", "-inf", "0"])
@pytest.mark.parametrize("operation", ["task", "role"])
def test_invalid_execution_timeout_blocks_dispatch(
    cli, monkeypatch, timeout, operation
):
    if operation == "task":
        result = task(cli, "--timeout=" + timeout)
    else:
        quest, _, _ = role_fixture(cli, monkeypatch)
        result = run_role(cli, quest, "builder", "building", "--timeout=" + timeout)
    assert result["result_kind"] == "precondition_failed"
    assert not (cli / "CAPTURE").exists()


@pytest.mark.parametrize("operation", ["task", "role"])
def test_receipt_write_failure_retains_execution_metadata(cli, monkeypatch, operation):
    monkeypatch.setenv("MODE", "receipt_denied")
    if operation == "task":
        monkeypatch.setenv("CODEX_API_KEY", "fixture-key")
        result = task(
            cli, "--auth", "api-key", "--model", "gpt-saved", "--effort", "high"
        )
    else:
        quest, _, _ = role_fixture(cli, monkeypatch)
        result = run_role(cli, quest)
    assert result["result_kind"] == "invocation_error"
    assert result["auth_mode"] == "api-key"
    assert result["auth_kind"] == "api-key"
    assert result["requested_model"] == "gpt-saved"
    assert result["requested_effort"] == "high"
    assert result["effective_model"] is None
    assert result["cleanup"] == "complete"
    assert result["session_id"] == "fixture-thread"
    assert result["attempt_dir"]
    assert "receipt" in result["message"].lower()
    assert "prompt" not in result["message"].lower()
    assert result["exit_code"] == 1 and result["retry_eligible"] is False


def test_wrapper_runtime_error_preserves_selected_task_settings(
    cli, monkeypatch, capsys
):
    main = runpy.run_path(str(RUNNER))["main"]
    prompt = cli / "prompt.txt"
    prompt.write_text("already loaded")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(RUNNER),
            "task",
            "--auth",
            "api-key",
            "--model",
            "gpt-saved",
            "--effort",
            "high",
            "--prompt-file",
            str(prompt),
            "--output-dir",
            str(cli / "out"),
        ],
    )

    def fail(**kwargs):
        raise OSError("private error detail")

    monkeypatch.setitem(main.__globals__, "run_codex", fail)
    assert main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["result_kind"] == "invocation_error"
    assert result["auth_mode"] == "api-key"
    assert result["requested_model"] == "gpt-saved"
    assert result["requested_effort"] == "high"
    assert "prompt" not in result["message"].lower()
    assert "private error" not in result["message"]


def test_whitespace_model_rejected_without_dispatch(cli):
    result = task(cli, "--model", " gpt-saved ")
    assert result["result_kind"] == "precondition_failed"
    assert not (cli / "CAPTURE").exists()


def test_role_log_write_failure_retains_execution_metadata(cli, monkeypatch):
    from quest_runtime.codex_runner import run_codex_role

    quest, _, _ = role_fixture(cli, monkeypatch)
    original_open = Path.open

    def fail_log_open(path, *args, **kwargs):
        if path.name == "context_health.log":
            raise PermissionError("private log detail")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_log_open)
    result = run_codex_role(
        cwd=cli,
        quest_dir=quest,
        phase="building",
        agent="builder",
        iteration=1,
        prompt="hello",
        allow_non_git=True,
    )
    assert result.result_kind == "invocation_error"
    assert result.auth_mode == "api-key" and result.auth_kind == "api-key"
    assert result.requested_model == "gpt-saved"
    assert result.requested_effort == "high"
    assert result.session_id == "fixture-thread"
    assert result.cleanup == "complete" and result.attempt_dir
    assert result.exit_code == 1 and result.retry_eligible is False
    assert "private log detail" not in result.message
    assert "log" in result.message.lower()


@pytest.mark.parametrize(
    "diagnostic,expected",
    [
        ("request id 401429 could not connect", "invocation_error"),
        ("HTTP 401 Unauthorized", "auth_failed"),
        ("unexpected status 429", "rate_limited"),
    ],
)
def test_failed_attempt_classifies_http_status_in_context(
    cli, monkeypatch, diagnostic, expected
):
    monkeypatch.setenv("MODE", "nonzero")
    monkeypatch.setenv("DIAGNOSTIC", diagnostic)
    assert task(cli)["result_kind"] == expected


@pytest.mark.parametrize("inventory", ["missing", "timeout"])
def test_inventory_exception_blocks_success_and_kills_resistant_child(
    cli, monkeypatch, inventory
):
    quest, _, _ = role_fixture(cli, monkeypatch)
    monkeypatch.setenv("MODE", "orphan")
    if inventory == "timeout":
        ps = cli / "bin/ps"
        ps.write_text("#!" + sys.executable + "\nimport time; time.sleep(60)\n")
        ps.chmod(0o755)
    monkeypatch.setenv("PATH", str(cli / "bin"))
    try:
        result = run_role(cli, quest)
        child = int((cli / "CHILD").read_text())
        check = subprocess.run(
            ["/bin/ps", "-o", "stat=", "-p", str(child)],
            capture_output=True,
            text=True,
        )
        assert result["result_kind"] == "teardown_failed"
        assert result["cleanup"] == "failed"
        assert result["exit_code"] != 0
        assert result["retry_eligible"] is False
        assert not check.stdout.strip() or check.stdout.strip().startswith("Z")
    finally:
        # A failing regression must not leak the real resistant subprocess.
        if (cli / "CHILD").exists():
            try:
                os.kill(int((cli / "CHILD").read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_external_quest_accepts_quest_relative_artifact_declarations(cli, monkeypatch):
    quest, paths, outputs = role_fixture(cli, monkeypatch)
    handoff_path = next(p for p in paths if p.name.startswith("handoff"))
    handoff = json.loads(outputs[str(handoff_path)])
    handoff["artifacts"] = [
        str(p.relative_to(quest)) for p in paths if p != handoff_path
    ]
    outputs[str(handoff_path)] = json.dumps(handoff)
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    result = run_role(cli, quest)
    assert result["result_kind"] == "complete"
    assert result["exit_code"] == 0


@pytest.mark.parametrize("agent", ["code-reviewer-a", "code-reviewer-b"])
@pytest.mark.parametrize("prior_findings", [None, "{broken"])
def test_reviewer_findings_repair_preserves_prose_and_requires_new_outputs(
    cli, monkeypatch, agent, prior_findings
):
    quest, paths, outputs = role_fixture(cli, monkeypatch, agent, "code_review")
    prose = next(p for p in paths if p.suffix == ".md")
    findings = next(p for p in paths if "findings" in p.name)
    prose.parent.mkdir(parents=True)
    original = b"Review complete: no correctness findings.\n"
    prose.write_bytes(original)
    if prior_findings is not None:
        findings.write_text(prior_findings)
    outputs.pop(str(prose))
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    monkeypatch.setenv("REVIEW_INPUT", str(prose))
    monkeypatch.setenv("REVIEW_CAPTURE", str(cli / "read-prose"))
    result = run_role(
        cli, quest, agent, "code_review", "--artifact-subset", "findings-only"
    )
    assert result["result_kind"] == "complete"
    assert prose.read_bytes() == original
    assert (cli / "read-prose").read_bytes() == original
    assert findings.read_text() == "[]"
    monkeypatch.setenv("MODE", "missing")
    result = run_role(
        cli, quest, agent, "code_review", "--artifact-subset", "findings-only"
    )
    assert result["result_kind"] == "artifact_missing"
    assert prose.read_bytes() == original


@pytest.mark.parametrize("effort", [None, {}, {"builder": "typo"}])
def test_role_invalid_effort_does_not_launch(cli, monkeypatch, effort):
    quest, _, _ = role_fixture(cli, monkeypatch)
    path = quest / "orchestration.json"
    saved = json.loads(path.read_text())
    saved["effort"] = effort
    path.write_text(json.dumps(saved))
    result = run_role(cli, quest)
    assert result["result_kind"] == "precondition_failed"
    assert "Reconfigure" in result["message"]
    assert not (cli / "CAPTURE").exists()


def test_role_uses_starting_installation_from_another_workspace(cli, monkeypatch):
    quest, _, _ = role_fixture(cli, monkeypatch)
    other = cli / ".skills/quest/agents/builder.md"
    other.parent.mkdir(parents=True)
    other.write_text("Other installation")
    assert run_role(cli, quest)["result_kind"] == "complete"
    prompt = json.loads((cli / "CAPTURE").read_text())["prompt"]
    assert str(ROOT / ".skills/quest/agents/builder.md") in prompt
    assert str(quest) in prompt


def test_role_rejects_runner_from_other_installation(cli, monkeypatch):
    quest, _, _ = role_fixture(cli, monkeypatch)
    state = quest / "state.json"
    state.write_text(
        json.dumps(dict(json.loads(state.read_text()), installation_root=str(cli)))
    )
    assert run_role(cli, quest)["result_kind"] == "precondition_failed"
    assert not (cli / "CAPTURE").exists()


@pytest.mark.parametrize(
    "mode,decision,accepted",
    [
        ("solo", "planner", True),
        ("solo", "builder", True),
        ("solo", "arbiter", True),
        ("workflow", "arbiter", True),
        ("workflow", "planner", False),
        ("workflow", "builder", False),
    ],
)
def test_plan_reviewer_routes_on_both_hosts(cli, monkeypatch, mode, decision, accepted):
    from quest_runtime.claude_runner import run_claude_role

    role = "plan-reviewer-a"
    quest, paths, outputs = role_fixture(cli, monkeypatch, role, "plan_review")
    (quest / "state.json").write_text(
        json.dumps(dict(phase="plan", quest_mode=mode, plan_iteration=1))
    )
    handoff = next(p for p in paths if p.name.startswith("handoff"))
    payload = dict(json.loads(outputs[str(handoff)]), next=decision)
    outputs[str(handoff)] = json.dumps(payload)
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    result = run_role(cli, quest, role, "plan_review")
    assert result["result_kind"] == ("complete" if accepted else "malformed_output")

    bridge = quest / "bridge.py"
    bridge.write_text(
        "import os,json,pathlib\n"
        "for p,data in json.loads(os.environ['ROLE_OUTPUTS']).items():\n"
        "    pathlib.Path(p).write_text(data)\n"
        f"print('---HANDOFF---\\nSTATUS: complete\\nNEXT: {decision}')\n"
    )
    prompt = quest / "prompt"
    prompt.write_text("Review the plan.")
    result = run_claude_role(
        cwd=quest,
        quest_dir=quest,
        phase="plan_review",
        agent=role,
        iteration=1,
        prompt_file=prompt,
        handoff_file=handoff,
        bridge_script=bridge,
        model="opus",
        timeout=5,
        permission_mode="bypassPermissions",
        poll_interval=0.01,
        artifact_paths=paths,
        allow_text_fallback=True,
    )
    assert result.result_kind == ("handoff_json" if accepted else "malformed_output")


def test_solo_resume_from_sealed_rejection_advances_once(cli, monkeypatch):
    from quest_runtime.plan_iterations import snapshot_plan_iteration, cleanup_current
    from test_plan_iteration_lifecycle import _write_completed_iteration

    quest, paths, outputs = role_fixture(cli, monkeypatch, "planner", "plan")
    phase = _write_completed_iteration(quest, mode="solo", decision="planner")
    (phase / "review_plan-reviewer-a.md").write_text("Revise the migration.")
    snapshot = snapshot_plan_iteration(quest, 1)
    cleanup_current(quest, 1)
    cmd = [
        sys.executable,
        ROOT / "scripts/quest_plan_iteration.py",
        "advance-solo",
        "--quest-dir",
        quest,
        "--iteration",
        "1",
    ]
    subprocess.run(cmd, check=True)
    assert subprocess.run(cmd).returncode != 0
    assert json.loads((quest / "state.json").read_text())["plan_iteration"] == 2
    handoff = next(str(p) for p in paths if p.name.startswith("handoff"))
    outputs[handoff] = json.dumps(dict(json.loads(outputs[handoff]), plan_iteration=2))
    monkeypatch.setenv("ROLE_OUTPUTS", json.dumps(outputs))
    assert run_role(cli, quest, "planner", "plan")["result_kind"] == "complete"
    assert (
        snapshot / "review_plan-reviewer-a.md"
    ).read_text() == "Revise the migration."
