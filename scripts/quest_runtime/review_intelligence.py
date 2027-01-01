"""Canonical review-finding helpers for Quest review-intelligence workflows."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_FINDING_FIELDS: tuple[str, ...] = (
    "finding_id",
    "source",
    "kind",
    "severity",
    "confidence",
    "path",
    "line",
    "summary",
    "why_it_matters",
    "evidence",
    "action",
    "needs_test",
    "write_scope",
    "related_acceptance_criteria",
)

ALLOWED_SEVERITIES = ("critical", "high", "medium", "low", "info")
MINOR_SEVERITIES = ("low", "info")
ALLOWED_CONFIDENCE = ("high", "medium", "low")
ALLOWED_KINDS = (
    "code",
    "plan",
    "ux",
    "regression-risk",
    "review_comment",
    "ci",
    "correctness",
    "plan_review",
    "edge-case",
    "test_failure",
    "build_failure",
    "shared_infrastructure",
    "cross_cutting",
)
ALLOWED_DECISIONS = (
    "fix_now",
    "verify_first",
    "defer",
    "drop",
    "needs_human_decision",
)
_UX_PRINCIPLE_ID_RE = re.compile(r"^ux-guidebook§\d+(?:\.\d+)?$")
# Search form (used inside synthesize_findings_from_review_markdown to detect a
# citation embedded in a markdown bullet, anchored neither at start nor end):
_UX_CITATION_IN_TEXT_RE = re.compile(r"ux-guidebook§(\d+(?:\.\d+)?)")

_SEVERITY_RANK = {name: index for index, name in enumerate(ALLOWED_SEVERITIES)}
_CONFIDENCE_RANK = {name: index for index, name in enumerate(ALLOWED_CONFIDENCE)}
ALLOWED_BACKLOG_PHASES = ("plan", "review")
_REVIEW_LOCAL_INDEX_RE = re.compile(
    r"^(?:\[(?P<bracket>[1-9]\d*)\]|(?P<dot>[1-9]\d*)\.)\s+"
)


def utc_now_iso() -> str:
    """Return a UTC ISO-8601 timestamp with a trailing Z."""

    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _normalize_summary(value: str) -> str:
    return " ".join(value.lower().split())


def _is_string_list(value: Any) -> bool:
    if not isinstance(value, list):
        return False
    return all(isinstance(item, str) for item in value)


def _severity_rank(value: str) -> int:
    return _SEVERITY_RANK.get(value, -1)


def _confidence_rank(value: str) -> int:
    return _CONFIDENCE_RANK.get(value, -1)


def review_local_index_from_value(value: Any) -> int | None:
    """Return a positive integer review-local index, or None for all other values."""

    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _dedupe_key(finding: dict[str, Any]) -> tuple[str, str, str, str, str]:
    line_value = finding.get("line")
    line_part = "" if line_value is None else str(line_value)
    kind = str(finding.get("kind", ""))
    principle_part = str(finding.get("principle_id", "")) if kind == "ux" else ""
    return (
        str(finding.get("path", "")),
        line_part,
        kind,
        principle_part,
        _normalize_summary(str(finding.get("summary", ""))),
    )


def _unique_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def validate_finding(finding: dict[str, Any]) -> list[str]:
    """Validate one canonical finding and return deterministic error strings."""

    errors: list[str] = []
    if not isinstance(finding, dict):
        return ["finding must be an object"]

    for field in REQUIRED_FINDING_FIELDS:
        if field not in finding:
            errors.append(f"missing required field '{field}'")

    if errors:
        return errors

    string_fields = (
        "finding_id",
        "source",
        "kind",
        "severity",
        "confidence",
        "path",
        "summary",
        "why_it_matters",
        "action",
    )
    for field in string_fields:
        value = finding.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"field '{field}' must be a non-empty string")

    kind_value = finding.get("kind")
    if kind_value not in ALLOWED_KINDS:
        errors.append(f"field 'kind' must be one of {', '.join(ALLOWED_KINDS)}")
    if kind_value == "ux":
        principle_id = finding.get("principle_id")
        if not isinstance(principle_id, str) or not _UX_PRINCIPLE_ID_RE.match(
            principle_id
        ):
            errors.append(
                "field 'principle_id' is required for UX findings and must match ux-guidebook§<section_number>"
            )

    line_value = finding.get("line")
    if line_value is not None and (
        isinstance(line_value, bool)
        or not isinstance(line_value, int)
        or line_value < 1
    ):
        errors.append("field 'line' must be null or an integer >= 1")

    if (
        "review_local_index" in finding
        and review_local_index_from_value(finding.get("review_local_index")) is None
    ):
        errors.append("field 'review_local_index' must be a positive integer")

    if not isinstance(finding.get("needs_test"), bool):
        errors.append("field 'needs_test' must be a boolean")

    list_fields = ("evidence", "write_scope", "related_acceptance_criteria")
    for field in list_fields:
        value = finding.get(field)
        if not _is_string_list(value):
            errors.append(f"field '{field}' must be a list[str]")

    severity_value = finding.get("severity")
    if severity_value not in ALLOWED_SEVERITIES:
        errors.append(
            f"field 'severity' must be one of {', '.join(ALLOWED_SEVERITIES)}"
        )

    confidence_value = finding.get("confidence")
    if confidence_value not in ALLOWED_CONFIDENCE:
        errors.append(
            f"field 'confidence' must be one of {', '.join(ALLOWED_CONFIDENCE)}"
        )

    return errors


def validate_findings(
    findings: list[dict[str, Any]], *, quest_review: bool = False
) -> list[str]:
    """Validate a list of canonical findings and return indexed errors."""

    if not isinstance(findings, list):
        return ["findings must be a list"]

    errors: list[str] = []
    for index, finding in enumerate(findings):
        for error in validate_finding(finding):
            errors.append(f"[{index}] {error}")
        if (
            quest_review
            and isinstance(finding, dict)
            and finding.get("kind") == "correctness"
            and finding.get("severity") in MINOR_SEVERITIES
        ):
            errors.append(
                f"[{index}] correctness risks require at least medium severity"
            )
    return errors


def merge_and_dedupe(
    findings_by_source: list[list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Merge findings from multiple reviewers and dedupe by canonical key."""

    flattened: list[dict[str, Any]] = []
    for source_findings in findings_by_source:
        if not source_findings:
            continue
        flattened.extend(copy.deepcopy(source_findings))

    validation_errors = validate_findings(flattened)
    if validation_errors:
        raise ValueError("; ".join(validation_errors))

    merged_by_key: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for finding in flattened:
        key = _dedupe_key(finding)
        existing = merged_by_key.get(key)
        if existing is None:
            candidate = copy.deepcopy(finding)
            candidate["source_lineage"] = [candidate["source"]]
            candidate["finding_id_lineage"] = [candidate["finding_id"]]
            merged_by_key[key] = candidate
            continue

        if _severity_rank(finding["severity"]) < _severity_rank(existing["severity"]):
            existing["severity"] = finding["severity"]

        if _confidence_rank(finding["confidence"]) < _confidence_rank(
            existing["confidence"]
        ):
            existing["confidence"] = finding["confidence"]

        existing["needs_test"] = bool(existing["needs_test"] or finding["needs_test"])

        existing["evidence"] = _unique_strings(
            list(existing["evidence"]) + list(finding["evidence"])
        )
        existing["write_scope"] = _unique_strings(
            list(existing["write_scope"]) + list(finding["write_scope"])
        )
        existing["related_acceptance_criteria"] = _unique_strings(
            list(existing["related_acceptance_criteria"])
            + list(finding["related_acceptance_criteria"])
        )

        source_lineage = list(existing.get("source_lineage", []))
        source_lineage.append(finding["source"])
        existing["source_lineage"] = _unique_strings(source_lineage)

        finding_id_lineage = list(existing.get("finding_id_lineage", []))
        finding_id_lineage.append(finding["finding_id"])
        existing["finding_id_lineage"] = _unique_strings(finding_id_lineage)

        if len(existing["source_lineage"]) > 1:
            existing["source"] = "+".join(existing["source_lineage"])

    return list(merged_by_key.values())


def _owner_from_finding(finding: dict[str, Any]) -> str:
    if isinstance(finding.get("write_scope"), list) and finding["write_scope"]:
        first_scope = sorted(finding["write_scope"])[0]
        return first_scope.split("/", 1)[0] or "builder_agent"
    return "builder_agent"


def _batch_from_finding(finding: dict[str, Any]) -> str:
    if isinstance(finding.get("write_scope"), list) and finding["write_scope"]:
        return sorted(finding["write_scope"])[0]
    if isinstance(finding.get("path"), str) and finding["path"]:
        return finding["path"]
    return "misc"


def _slugify(value: str, *, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or fallback


def _path_group_from_finding(finding: dict[str, Any]) -> str:
    candidate = ""
    write_scope = finding.get("write_scope")
    if isinstance(write_scope, list):
        scopes = sorted(
            item for item in write_scope if isinstance(item, str) and item.strip()
        )
        if scopes:
            candidate = scopes[0]
    if not candidate:
        path = finding.get("path")
        if isinstance(path, str):
            candidate = path

    normalized = candidate.strip()
    if not normalized:
        return "root"
    normalized = normalized.strip("/")
    if "/" not in normalized:
        return "root"

    first_segment = normalized.split("/", 1)[0]
    if first_segment in {"", ".", ".."}:
        return "root"
    return _slugify(first_segment, fallback="root")


def select_decision(finding: dict[str, Any], *, at_loop_cap: bool) -> dict[str, Any]:
    """Select a deterministic backlog decision for one finding."""

    errors = validate_finding(finding)
    if errors:
        raise ValueError("; ".join(errors))

    severity = finding["severity"]
    confidence = finding["confidence"]
    evidence_count = len(finding["evidence"])

    if at_loop_cap:
        if severity in {"critical", "high"} and confidence == "high":
            decision = "needs_human_decision"
            reason = "Loop cap reached with high-severity/high-confidence risk."
        else:
            decision = "defer"
            reason = "Loop cap reached; deferred with accepted debt rationale."
    else:
        if severity in {"critical", "high"} and confidence == "high":
            decision = "fix_now"
            reason = "High-severity and high-confidence finding."
        elif severity in {"critical", "high"}:
            decision = "verify_first"
            reason = "High-severity finding needs verification before fixing."
        elif confidence == "low" or evidence_count <= 1:
            decision = "verify_first"
            reason = "Evidence or confidence is limited and needs verification."
        elif severity == "medium":
            decision = "verify_first"
            reason = "Medium severity should be reproduced before code changes."
        elif severity in {"low", "info"} and confidence == "high":
            decision = "drop"
            reason = "Low-risk finding with low expected value for immediate work."
        else:
            decision = "defer"
            reason = "Non-urgent finding deferred for later follow-up."

    decision_confidence = confidence
    needs_validation: list[str] = []
    if finding["needs_test"]:
        needs_validation.append("unit_test")
    if decision in {"fix_now", "verify_first"}:
        needs_validation.append("typecheck")
        needs_validation.append("lint")

    return {
        "decision": decision,
        "decision_confidence": decision_confidence,
        "reason": reason,
        "needs_validation": needs_validation,
        "owner": _owner_from_finding(finding),
        "batch": _batch_from_finding(finding),
    }


def _plan_phase_decision(finding: dict[str, Any]) -> dict[str, Any]:
    """Return deterministic plan-phase backlog defaults."""

    errors = validate_finding(finding)
    if errors:
        raise ValueError("; ".join(errors))

    kind = _slugify(str(finding.get("kind") or "finding"), fallback="finding")
    path_group = _path_group_from_finding(finding)
    needs_validation: list[str] = []
    if finding["needs_test"]:
        needs_validation.append("unit_test")
    needs_validation.extend(["typecheck", "lint"])

    return {
        "decision": "fix_now",
        "decision_confidence": finding["confidence"],
        "reason": "Plan-phase canonical default: builder implements this finding now.",
        "needs_validation": needs_validation,
        "owner": "builder",
        "batch": f"{kind}-{path_group}",
    }


def build_review_backlog(
    findings: list[dict[str, Any]],
    *,
    at_loop_cap: bool,
    phase: str = "review",
    quest_review: bool = False,
) -> dict[str, Any]:
    """Build canonical review backlog entries from findings."""

    if phase not in ALLOWED_BACKLOG_PHASES:
        raise ValueError(f"phase must be one of: {', '.join(ALLOWED_BACKLOG_PHASES)}")

    if quest_review:
        errors = validate_findings(findings, quest_review=True)
        if errors:
            raise ValueError("; ".join(errors))
    merged = merge_and_dedupe([findings])
    items: list[dict[str, Any]] = []
    counts = {decision: 0 for decision in ALLOWED_DECISIONS}

    for finding in merged:
        if phase == "plan":
            decision_data = _plan_phase_decision(finding)
        else:
            decision_data = select_decision(finding, at_loop_cap=at_loop_cap)
            if (
                quest_review
                and not at_loop_cap
                and finding["severity"] in MINOR_SEVERITIES
            ):
                confirmed = finding["confidence"] != "low" and any(
                    e.strip() for e in finding["evidence"]
                )
                group = "minor" if confirmed else "unconfirmed"
                decision_data.update(
                    decision="defer",
                    defer_group=group,
                    reason=f"Deferred {group} review finding.",
                    needs_validation=[],
                )
        item = copy.deepcopy(finding)
        item.update(decision_data)
        items.append(item)
        counts[decision_data["decision"]] += 1

    return {
        "version": 1,
        "generated_at": utc_now_iso(),
        "at_loop_cap": at_loop_cap,
        "phase": phase,
        "allowed_decisions": list(ALLOWED_DECISIONS),
        "counts": counts,
        "items": items,
    }


def validate_review_backlog(backlog: Any) -> list[str]:
    """Validate canonical backlog object shape and decision fields."""

    if not isinstance(backlog, dict):
        return ["backlog must be a JSON object"]

    items = backlog.get("items")
    if not isinstance(items, list):
        return ["backlog JSON object must contain an 'items' list"]

    errors: list[str] = []

    # Baseline phase enforcement: the top-level 'phase' field must be present
    # and one of the allowed values. --expected-phase is the stricter equality
    # check layered on top; this is the catch-all for typos/corruption/missing.
    phase = backlog.get("phase")
    if "phase" not in backlog:
        errors.append("backlog must include a top-level 'phase' field")
    elif not isinstance(phase, str) or phase not in ALLOWED_BACKLOG_PHASES:
        errors.append(
            "backlog 'phase' must be one of "
            f"{', '.join(ALLOWED_BACKLOG_PHASES)}, got {phase!r}"
        )

    required_decision_fields = (
        "decision",
        "decision_confidence",
        "reason",
        "needs_validation",
        "owner",
        "batch",
    )
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"[{index}] backlog item must be an object")
            continue

        for error in validate_finding(item):
            errors.append(f"[{index}] {error}")

        for field in required_decision_fields:
            if field not in item:
                errors.append(f"[{index}] missing required field '{field}'")

        decision = item.get("decision")
        if decision not in ALLOWED_DECISIONS:
            errors.append(f"[{index}] field 'decision' has invalid value")

        decision_confidence = item.get("decision_confidence")
        if decision_confidence not in ALLOWED_CONFIDENCE:
            errors.append(f"[{index}] field 'decision_confidence' has invalid value")

        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"[{index}] field 'reason' must be a non-empty string")

        owner = item.get("owner")
        if not isinstance(owner, str) or not owner.strip():
            errors.append(f"[{index}] field 'owner' must be a non-empty string")

        batch = item.get("batch")
        if not isinstance(batch, str) or not batch.strip():
            errors.append(f"[{index}] field 'batch' must be a non-empty string")

        needs_validation = item.get("needs_validation")
        if not _is_string_list(needs_validation):
            errors.append(f"[{index}] field 'needs_validation' must be a list[str]")

    return errors


def validate_plan_phase_defaults(backlog: Any) -> list[str]:
    """Validate plan-phase backlog items match canonical builder defaults."""

    if not isinstance(backlog, dict):
        return ["backlog must be a JSON object"]

    errors: list[str] = []
    phase = backlog.get("phase")
    if phase != "plan":
        errors.append(f"strict plan defaults require phase='plan', got {phase!r}")

    items = backlog.get("items")
    if not isinstance(items, list):
        return errors + ["backlog JSON object must contain an 'items' list"]

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        try:
            expected = _plan_phase_decision(item)
        except ValueError:
            # validate_review_backlog reports the malformed finding fields.
            continue
        for field in ("decision", "owner", "batch"):
            actual = item.get(field)
            if actual != expected[field]:
                errors.append(
                    f"[{index}] plan-phase field '{field}' must be "
                    f"{expected[field]!r}, got {actual!r}"
                )

    return errors


def _read_review_json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError(f"Missing or invalid review evidence: {path.name}") from exc


def _review_findings(path: Path) -> list[dict[str, Any]]:
    findings = _read_review_json(path)
    errors = validate_findings(findings, quest_review=True)
    if errors:
        raise ValueError(f"{path.name}: {'; '.join(errors)}")
    return findings


def _review_requests_fix(directory: Path, role: str) -> bool:
    handoff = _read_review_json(directory / f"handoff_{role}.json")
    if (
        not isinstance(handoff, dict)
        or handoff.get("status") != "complete"
        or "next" not in handoff
        or handoff["next"] not in (None, "fixer")
    ):
        raise ValueError(f"Invalid {role} handoff")
    return handoff["next"] == "fixer"


def _severity_map(findings: list[dict[str, Any]]) -> dict[tuple[str, ...], str]:
    # A second merge can collapse lineage IDs. Only the strongest severity
    # per canonical deduplication key represents the actual work.
    return {_dedupe_key(f): f["severity"] for f in merge_and_dedupe([findings])}


def _findings_digest(findings: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(findings, sort_keys=True).encode()).hexdigest()


def review_round(
    root: Path,
    state: dict[str, Any],
    *,
    publish: bool = False,
    complete: bool = False,
    at_loop_cap: bool = False,
) -> dict[str, Any]:
    """Publish a new Quest round or verify the saved pair without reclassifying it."""
    if state.get("phase") != "reviewing":
        raise ValueError("Expected reviewing phase")
    directory = root / "phase_03_review"
    canonical = directory / "review_findings.json"
    saved = directory / "review_backlog.json"
    full = state.get("quest_mode", "workflow") != "solo"
    roles = ["code-reviewer-a"] + (["code-reviewer-b"] if full else [])
    requests = {role: _review_requests_fix(directory, role) for role in roles}
    arbitrated = full and (directory / "handoff_review-arbiter.json").exists()
    if arbitrated:
        requests = {"review-arbiter": _review_requests_fix(directory, "review-arbiter")}
    authority = "arbiter" if arbitrated else "reviewers"
    token = state.get("review_round")
    # Validate both slots before adjudication can supersede their decisions.
    # Older adjudicated rounds may only have the canonical findings.
    sources: dict[str, list[dict[str, Any]]] = {}
    if token or not arbitrated:
        for role in roles:
            sources[role] = _review_findings(directory / f"review_findings_{role}.json")
    if not arbitrated:
        merged = merge_and_dedupe(list(sources.values()))

    if publish:
        if not token:
            raise ValueError(
                "A saved review must be checked without rebuilding its backlog"
            )
        previous = _read_review_json(saved) if saved.exists() else {}
        if not isinstance(previous, dict):
            raise ValueError(
                "Invalid prior backlog. Preserve it separately before retrying"
            )
        if previous.get("review_round") == token:
            raise ValueError(
                "Round already published. Check the saved decisions instead"
            )
        findings = (
            _review_findings(directory / "review_findings.json.next")
            if arbitrated
            else merged
        )
        backlog = build_review_backlog(
            findings, at_loop_cap=at_loop_cap, quest_review=True
        )
        backlog.update(
            review_round=token,
            review_authority=authority,
            findings_sha256=_findings_digest(findings),
        )
    else:
        findings = _review_findings(canonical)
        backlog = _read_review_json(saved)
    errors = validate_review_backlog(backlog)
    if errors:
        raise ValueError("Invalid review backlog: " + "; ".join(errors))
    if backlog["phase"] != "review":
        raise ValueError("Expected code review backlog")
    if backlog.get("review_round") != token or (
        token
        and (
            backlog.get("review_authority") != authority
            or backlog.get("findings_sha256") != _findings_digest(findings)
        )
    ):
        raise ValueError("Review evidence is stale or incomplete")
    items = backlog["items"]
    expected = _severity_map(findings)
    if expected != _severity_map(items) or len(items) != len(expected):
        raise ValueError(
            "Canonical findings and backlog disagree on findings or severity"
        )
    if arbitrated:
        sources["review-arbiter"] = findings
    elif expected != _severity_map(merged):
        raise ValueError("Reviewer findings disagree with canonical findings")
    actionable = any(item["decision"] in ("fix_now", "verify_first") for item in items)
    if not publish and not actionable:
        # Capped material work must reach manual triage. Deferral alone
        # cannot override an outstanding fix request at completion.
        manual_triage = backlog.get("at_loop_cap") is True and not complete
        for role, requested in requests.items():
            if not requested:
                continue
            if not sources[role]:
                raise ValueError(f"{role} requested fixes without findings")
            if not manual_triage and any(
                f["severity"] not in MINOR_SEVERITIES for f in sources[role]
            ):
                raise ValueError(f"{role} still requests material fixes")
    if complete and (
        actionable or any(item["decision"] == "needs_human_decision" for item in items)
    ):
        raise ValueError("Review still has actionable findings or needs_human_decision")
    if publish:
        from .state import _atomic_write_bytes

        for path, data in ((canonical, findings), (saved, backlog)):
            _atomic_write_bytes(path, (json.dumps(data, indent=2) + "\n").encode())
    return backlog


def _deferred_key(record: dict[str, Any]) -> tuple[str, ...]:
    quest = str(record["deferred_by_quest"]).strip()
    # Independent reviewers can reuse an ID for different findings.
    if record.get("defer_group") in ("minor", "unconfirmed"):
        return (quest, *_dedupe_key(record))
    return (quest, str(record["finding_id"]).strip())


def append_deferred_findings(
    jsonl_path: Path,
    findings: list[dict[str, Any]],
    lineage: dict[str, Any],
) -> int:
    """Append deferred findings with lineage to an append-only JSONL backlog.

    Appends are idempotent per quest and finding so a retry
    after a later backlog-write failure does not duplicate deferred history.
    """

    required_lineage = (
        "deferred_by_quest",
        "deferred_at",
        "defer_reason",
        "proposed_followup",
    )
    missing = [field for field in required_lineage if field not in lineage]
    if missing:
        raise ValueError(f"lineage missing required fields: {', '.join(missing)}")

    validation_errors = validate_findings(findings)
    if validation_errors:
        raise ValueError("; ".join(validation_errors))

    target = Path(jsonl_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    existing_keys: set[tuple[str, ...]] = set()
    if target.exists():
        for raw_line in target.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            finding_id = str(record.get("finding_id") or "").strip()
            deferred_by_quest = str(record.get("deferred_by_quest") or "").strip()
            if finding_id and deferred_by_quest:
                existing_keys.add(_deferred_key(record))

    written = 0
    with target.open("a", encoding="utf-8") as handle:
        for finding in findings:
            record = copy.deepcopy(finding)
            for field in required_lineage:
                record[field] = lineage[field]
            record_key = _deferred_key(record)
            if record_key in existing_keys:
                continue
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            existing_keys.add(record_key)
            written += 1
    return written


def scan_deferred_backlog(
    jsonl_path: Path,
    candidate_paths: set[str],
) -> list[dict[str, Any]]:
    """Return deferred backlog entries whose write_scope intersects candidate paths."""

    target = Path(jsonl_path)
    if not target.exists():
        return []

    normalized_paths = {
        path.strip() for path in candidate_paths if path and path.strip()
    }
    if not normalized_paths:
        return []

    matches: list[dict[str, Any]] = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            # Valid JSON but not an object (e.g. a bare list/string line):
            # skip it rather than crashing the whole scan.
            continue

        write_scope = record.get("write_scope", [])
        if isinstance(write_scope, str):
            scope_values = [write_scope]
        elif isinstance(write_scope, list):
            scope_values = [value for value in write_scope if isinstance(value, str)]
        else:
            scope_values = []

        if any(scope in normalized_paths for scope in scope_values):
            matches.append(record)
    return matches


_SEVERITY_RE = re.compile(r"\b(critical|high|medium|low|info)\b", flags=re.IGNORECASE)
# P-marker severity used by UX plan-review embeds (per ux-review/SKILL.md
# Step 6 + plan-reviewer.md). P-markers take priority over the English
# severity word above when both appear; this lets a plan-reviewer write
# `[1] P0 - ...` and have the synthesized finding land as `critical`
# instead of falling back to `medium`.
_P_SEVERITY_RE = re.compile(r"\bP([0-3])\b")
_P_SEVERITY_MAP = {"0": "critical", "1": "high", "2": "medium", "3": "low"}
_PATH_RE = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)(?::(\d+))?"
)


def _strip_list_marker(value: str) -> str:
    return re.sub(r"^[-*]\s+", "", value, count=1).strip()


def _extract_review_local_index(value: str) -> tuple[int | None, str]:
    markerless = _strip_list_marker(value)
    match = _REVIEW_LOCAL_INDEX_RE.match(markerless)
    if not match:
        return None, markerless
    token = match.group("bracket") or match.group("dot")
    return int(token), markerless[match.end() :].strip()


def synthesize_findings_from_review_markdown(
    review_markdown: str,
    *,
    source: str,
    default_path: str = "phase_01_plan/plan.md",
) -> list[dict[str, Any]]:
    """Heuristically map review markdown bullets into canonical findings."""

    findings: list[dict[str, Any]] = []
    for line in review_markdown.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not (
            stripped.startswith("- ")
            or stripped.startswith("* ")
            or re.match(r"^\[[1-9]\d*\]\s+", stripped)
            or re.match(r"^\d+\.\s+", stripped)
        ):
            continue

        review_local_index, normalized = _extract_review_local_index(stripped)
        if len(normalized) < 8:
            continue

        # Severity: P-marker (P0/P1/P2/P3) wins if present, mapped per the
        # canonical UX severity table in ux-review/SKILL.md; otherwise fall
        # back to the English word and finally to `medium`.
        p_severity_match = _P_SEVERITY_RE.search(normalized)
        if p_severity_match:
            severity = _P_SEVERITY_MAP[p_severity_match.group(1)]
        else:
            severity_match = _SEVERITY_RE.search(normalized)
            severity = severity_match.group(1).lower() if severity_match else "medium"

        path_match = _PATH_RE.search(normalized)
        finding_path = default_path
        line_number: int | None = None
        write_scope = [default_path]
        if path_match:
            finding_path = path_match.group(1)
            line_token = path_match.group(2)
            line_number = int(line_token) if line_token else None
            write_scope = [finding_path]

        # Detect UX citation embedded in the markdown bullet. Plan-reviewers emit
        # `ux-guidebook§<section>` inline (per plan-reviewer.md + ux-review/SKILL.md
        # Step 6), so we extract that citation, retag the finding as `kind: "ux"`,
        # and preserve `principle_id` in canonical form. Without this, plan-phase
        # UX findings would silently land in the backlog as plain `plan_review`
        # entries, dropping the audit hook the integration was built around.
        ux_citation_match = _UX_CITATION_IN_TEXT_RE.search(normalized)
        if ux_citation_match:
            kind = "ux"
            principle_id: str | None = f"ux-guidebook§{ux_citation_match.group(1)}"
        else:
            kind = "plan_review"
            principle_id = None

        index = len(findings) + 1
        finding: dict[str, Any] = {
            "finding_id": f"{source}-{index:03d}",
            "source": source,
            "kind": kind,
            "severity": severity,
            "confidence": "medium",
            "path": finding_path,
            "line": line_number,
            "summary": normalized,
            "why_it_matters": "Potential issue surfaced during plan review.",
            "evidence": [normalized],
            "action": "Confirm and adjust the plan if required.",
            "needs_test": False,
            "write_scope": write_scope,
            "related_acceptance_criteria": [],
        }
        if principle_id is not None:
            finding["principle_id"] = principle_id
        if review_local_index is not None:
            finding["review_local_index"] = review_local_index
        findings.append(finding)
    return findings


def synthesize_plan_review_findings(
    review_a_markdown: str,
    review_b_markdown: str,
) -> list[dict[str, Any]]:
    """Synthesize canonical plan findings from dual reviewer markdown inputs."""

    findings_a = synthesize_findings_from_review_markdown(
        review_a_markdown,
        source="plan-reviewer-a",
    )
    findings_b = synthesize_findings_from_review_markdown(
        review_b_markdown,
        source="plan-reviewer-b",
    )
    return merge_and_dedupe([findings_a, findings_b])
