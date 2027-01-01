"""Bind Build consent to one reviewed plan, independently of builder outputs."""

from __future__ import annotations

import fcntl
import hashlib
import json
from pathlib import Path

from .layout import quest_owner, read_settings
from .plan_iterations import PlanIterationError, verify_plan_iteration_snapshot
from .review_intelligence import validate_plan_phase_defaults, validate_review_backlog
from .state import (
    PhaseMismatchError,
    _atomic_write_bytes,
    _atomic_write_state,
    _lock_file,
    load_state,
    utc_now_iso,
)


class BuildApprovalError(Exception):
    """A stable Build gate failure requiring presentation or renewed review."""

    def __init__(self, category: str) -> None:
        super().__init__(f"build_approval_error[{category}]")


PRESENTATION_PHASES = frozenset(
    {"plan_reviewed", "presenting", "presentation_complete", "building"}
)
ANSWERS = frozenset({"approve", "refuse", "unclear"})
SOURCES = frozenset({"build_choice", "build_gate", "automation"})


def _iteration(state: dict[str, object]) -> int:
    iteration = state.get("plan_iteration")
    if not isinstance(iteration, int) or isinstance(iteration, bool) or iteration < 1:
        raise BuildApprovalError("iteration_invalid")
    return iteration


def _plan_bytes(path: Path) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise BuildApprovalError("plan_missing") from exc
    if not data.strip():
        raise BuildApprovalError("plan_empty")
    return data


def _replan_lifecycle(state: dict[str, object]) -> str | None:
    request = state.get("user_replan")
    if request is None:
        return None
    if not isinstance(request, dict):
        raise BuildApprovalError("replan_malformed")
    lifecycle = request.get("lifecycle")
    if not isinstance(lifecycle, str) or lifecycle not in {
        "recording",
        "recorded",
        "planning",
        "reviewed",
        "presented",
        "presentation_approved",
    }:
        raise BuildApprovalError("replan_malformed")
    return lifecycle


def _pending_replan(state: dict[str, object]) -> bool:
    return _replan_lifecycle(state) in {
        "recording",
        "recorded",
        "planning",
    }


def _review_inputs(root: Path, state: dict[str, object]) -> dict[str, str]:
    """Bind published files to a completed decision from this plan round."""
    phase = root / "phase_01_plan"
    solo = state.get("quest_mode") == "solo"
    lifecycle = _replan_lifecycle(state)
    request = state.get("user_replan")
    generation = None
    if isinstance(request, dict):
        generation = request.get("generation")
        if type(generation) is not int or generation < 1:
            raise BuildApprovalError("replan_malformed")
        if lifecycle in {"recording", "recorded"}:
            raise BuildApprovalError("replan_pending")
    routes = (
        {"plan-reviewer-a": ("builder", "arbiter")}
        if solo
        else {
            "plan-reviewer-a": ("arbiter",),
            "plan-reviewer-b": ("arbiter",),
            "arbiter": ("builder",),
        }
    )
    names = (
        ("review_plan-reviewer-a.md",)
        if solo
        else ("review_backlog.json", "arbiter_verdict.md")
    )
    hashes = {}
    snapshot = root / "history/plan" / f"iteration-{_iteration(state):04d}"
    try:
        sealed = snapshot.exists()
        if sealed:
            verify_plan_iteration_snapshot(root, _iteration(state))
        # Both live and sealed decisions must authorize this round. Solo's
        # legacy "arbiter" route and "builder" are equivalent approvals.
        for directory in (phase, snapshot) if sealed else (phase,):
            for role, allowed in routes.items():
                handoff = json.loads((directory / f"handoff_{role}.json").read_bytes())
                if (
                    not isinstance(handoff, dict)
                    or handoff.get("status") != "complete"
                    or handoff.get("next") not in allowed
                    or handoff.get("plan_iteration") != _iteration(state)
                    or handoff.get("user_replan_generation") != generation
                ):
                    raise BuildApprovalError("findings_decision_invalid")
        for name in names:
            path = phase / name
            data = path.read_bytes()
            if path.resolve() != path or not data.decode().strip():
                raise BuildApprovalError("findings_invalid")
            if sealed and (snapshot / name).read_bytes() != data:
                raise BuildApprovalError("findings_snapshot_mismatch")
            if name == "review_backlog.json":
                backlog = json.loads(data)
                if validate_review_backlog(backlog) or validate_plan_phase_defaults(
                    backlog
                ):
                    raise BuildApprovalError("findings_backlog_invalid")
            hashes[name] = hashlib.sha256(data).hexdigest()
    except (OSError, ValueError, PlanIterationError) as exc:
        raise BuildApprovalError("findings_missing_or_invalid") from exc
    return hashes


def verify_build_approval(
    root: Path, state: dict[str, object], *, require_approved: bool = True
) -> Path:
    """Verify state and both copies, also used while the state lock is held."""
    record = state.get("build_approval")
    if not isinstance(record, dict):
        raise BuildApprovalError("approval_missing")
    iteration = _iteration(state)
    if record.get("plan_iteration") != iteration:
        raise BuildApprovalError("iteration_changed")
    if _pending_replan(state):
        raise BuildApprovalError("replan_pending")
    raw_path = record.get("plan_path")
    if not isinstance(raw_path, str) or not Path(raw_path).is_absolute():
        raise BuildApprovalError("approval_malformed")
    path = Path(raw_path)
    allowed = {
        root / "approval" / f"plan-{iteration:04d}.md",
        root / "history/plan" / f"iteration-{iteration:04d}" / "plan.md",
    }
    if path not in allowed or path.resolve() != path:
        raise BuildApprovalError("approval_path_invalid")
    frozen = _plan_bytes(path)
    live = _plan_bytes(root / "phase_01_plan/plan.md")
    digest = record.get("plan_sha256")
    if digest != hashlib.sha256(frozen).hexdigest():
        raise BuildApprovalError("frozen_plan_changed")
    if digest != hashlib.sha256(live).hexdigest():
        raise BuildApprovalError("live_plan_changed")
    if "findings_sha256" in record and record["findings_sha256"] != _review_inputs(
        root, state
    ):
        raise BuildApprovalError("findings_changed")
    if require_approved:
        if record.get("answer") != "approve":
            raise BuildApprovalError("approval_required")
        if record.get("source") not in SOURCES or not record.get("recorded_at"):
            raise BuildApprovalError("approval_malformed")
        if state.get("approval_invalidated") is True:
            raise BuildApprovalError("approval_invalidated")
        if (
            record.get("source") == "automation"
            and record.get("requires_explicit") is not False
        ):
            raise BuildApprovalError("explicit_approval_required")
    return path


def freeze_reviewed_plan(
    root: Path, state: dict[str, object], *, legacy: bool = False
) -> None:
    """Freeze under the caller's state lock, without granting Build consent."""
    iteration = _iteration(state)
    previous = state.get("build_approval")
    if isinstance(previous, dict) and previous.get("plan_iteration") == iteration:
        verify_build_approval(root, state, require_approved=False)
        return
    live = _plan_bytes(root / "phase_01_plan/plan.md")
    snapshot = root / "history/plan" / f"iteration-{iteration:04d}"
    inputs = {} if legacy else {"findings_sha256": _review_inputs(root, state)}
    if snapshot.exists():
        try:
            if legacy:
                verify_plan_iteration_snapshot(root, iteration)
        except PlanIterationError as exc:
            raise BuildApprovalError("reviewed_snapshot_invalid") from exc
        path = snapshot / "plan.md"
        if _plan_bytes(path) != live:
            raise BuildApprovalError("live_plan_changed")
    else:
        path = root / "approval" / f"plan-{iteration:04d}.md"
        if path.exists():
            if _plan_bytes(path) != live:
                raise BuildApprovalError("live_plan_changed")
        else:
            _atomic_write_bytes(path, live)
    state["build_approval"] = {
        **inputs,
        "plan_iteration": iteration,
        "plan_sha256": hashlib.sha256(live).hexdigest(),
        "plan_path": str(path),
        "answer": "pending",
        "source": "presentation",
        "recorded_at": utc_now_iso(),
        "requires_explicit": legacy
        or previous is not None
        or state.get("approval_invalidated") is True,
    }


def prepare_build_approval(
    quest_dir: str | Path, *, expected_phase: str
) -> dict[str, object]:
    root = Path(quest_dir).resolve()
    with _lock_file(root / "state.json") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = load_state(root)
        if state.get("phase") != expected_phase:
            raise PhaseMismatchError(expected_phase, state.get("phase"))
        if expected_phase not in PRESENTATION_PHASES or _pending_replan(state):
            raise BuildApprovalError("phase_forbidden")
        freeze_reviewed_plan(root, state, legacy=True)
        state["updated_at"] = utc_now_iso()
        _atomic_write_state(root / "state.json", state)
        return state


def record_build_answer(
    quest_dir: str | Path, *, answer: str, source: str, expected_phase: str
) -> dict[str, object]:
    if answer not in ANSWERS or source not in SOURCES:
        raise BuildApprovalError("answer_invalid")
    root = Path(quest_dir).resolve()
    with _lock_file(root / "state.json") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = load_state(root)
        if state.get("phase") != expected_phase:
            raise PhaseMismatchError(expected_phase, state.get("phase"))
        if expected_phase not in PRESENTATION_PHASES:
            raise BuildApprovalError("phase_forbidden")
        verify_build_approval(root, state, require_approved=False)
        record = state["build_approval"]
        if source == "automation":
            settings = read_settings(quest_owner(root) / ".ai/allowlist.json") or {}
            permitted = (
                settings.get("auto_approve_phases", {}).get("implementation") is True
            )
            if not permitted:
                raise BuildApprovalError("automation_not_permitted")
            if (
                answer != "approve"
                or record.get("answer") in {"refuse", "unclear"}
                or record.get("requires_explicit") is not False
            ):
                raise BuildApprovalError("explicit_approval_required")
        if answer == "approve" and record.get("answer") == "approve":
            verify_build_approval(root, state)
            return state
        record.update(answer=answer, source=source, recorded_at=utc_now_iso())
        if answer != "approve":
            record["requires_explicit"] = True
        else:
            state["approval_invalidated"] = False
            request = state.get("user_replan")
            if isinstance(request, dict) and request.get("lifecycle") in {
                "reviewed",
                "presented",
            }:
                request["lifecycle"] = "presentation_approved"
                request["approved_at"] = utc_now_iso()
        state["updated_at"] = utc_now_iso()
        _atomic_write_state(root / "state.json", state)
        return state


def approved_plan(quest_dir: str | Path, *, dispatch: bool = False) -> Path:
    root = Path(quest_dir).resolve()
    with _lock_file(root / "state.json") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = load_state(root)
        if dispatch and state.get("phase") != "building":
            raise BuildApprovalError("phase_forbidden")
        return verify_build_approval(root, state)


def builder_plan_instruction(quest_dir: str | Path, *, review: bool = False) -> str:
    """Give both roles the same verified inputs, never grant consent on resume."""
    root = Path(quest_dir).resolve()
    with _lock_file(root / "state.json") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = load_state(root)
        if state.get("phase") != ("reviewing" if review else "building"):
            raise BuildApprovalError("phase_forbidden")
        prefix = ""
        # A completed pre-approval Build may already be in code review.
        if not review or "build_approval" in state:
            path = verify_build_approval(root, state)
            if not review:
                prefix = (
                    f"Approved Build plan: {path}\n"
                    "Read and implement this verified frozen plan. "
                    "Use this plan path instead of the live phase_01_plan/plan.md.\n"
                )
        inputs = state.get("build_approval", {}).get("findings_sha256")
        if inputs is None:
            # Older approvals predate the binding. Never guess from filenames.
            try:
                inputs = _review_inputs(root, state)
            except BuildApprovalError:
                return (
                    prefix
                    + "Legacy plan findings unavailable. Disclose this gap and continue without them.\n"
                )
        paths = "\n".join(str(root / "phase_01_plan" / name) for name in inputs)
        return prefix + f"Approved plan review inputs (open findings only):\n{paths}\n"
