"""Verify the quest brief template includes a Router Classification section."""

from __future__ import annotations

from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_quest_brief_template_has_router_classification_section() -> None:
    template_path = _repo_root() / ".ai/templates/quest_brief.md"
    template = template_path.read_text(encoding="utf-8")
    assert "Router Classification" in template or "router_classification" in template, (
        f"{template_path} must include a Router Classification section so downstream agents "
        f"can find ui_work and ui_work_evidence"
    )


def test_quest_brief_template_documents_boolean_ui_work_contract() -> None:
    template = (_repo_root() / ".ai/templates/quest_brief.md").read_text(
        encoding="utf-8"
    )

    assert "parsed JSON value is the boolean `true`" in template
    assert 'placeholder strings, and `"true"` string values are false' in template
    assert '"confidence": 0.0' in template
    assert '"ui_work": false' in template
    assert '"ui_work": "<true|false>"' not in template
