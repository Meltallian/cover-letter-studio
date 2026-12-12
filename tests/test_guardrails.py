from __future__ import annotations

from pathlib import Path

import pytest

from letter_studio.config import load_knowledge_bank
from letter_studio.guardrails import GuardrailError, build_prompts, validate_draft
from letter_studio.llm.base import CoverLetterDraft


def _draft(**overrides) -> CoverLetterDraft:
    data = dict(
        language="en",
        company_name="Example Institute",
        job_title="Python Backend Engineer",
        recipient_lines=["Example Institute", "Lausanne"],
        subject="Application - Python Backend Engineer",
        salutation="Dear Hiring Committee,",
        paragraphs=[
            "I am writing to apply for the Python Backend Engineer position.",
            "In my recent contract, I built a FastAPI service replacing legacy local workflows.",
            "I am Swiss, available immediately, and look forward to discussing the role.",
        ],
        closing="Sincerely,",
        recommended_cv="research_en",
        recommended_cv_reason="Role focuses on Python, FastAPI, and Linux infrastructure.",
        fit_notes=["Strong FastAPI and Linux match."],
    )
    data.update(overrides)
    return CoverLetterDraft(**data)


def test_guardrails_reject_forbidden_claims_and_warn_on_hype():
    kb = load_knowledge_bank(Path("examples/knowledge_bank.example.yaml"))
    sys_p, usr_p = build_prompts(kb, "Python role in Lausanne", language_pref="en")
    assert "Alex Martin" in sys_p
    assert "<untrusted_job_posting>" in usr_p
    assert "YOU, ME, US" in sys_p.upper()
    assert "NO SELF-SABOTAGE" in sys_p
    assert "US (Nous" in sys_p
    _, usr_auto = build_prompts(kb, "Activités: développeur", language_pref="auto")
    sys_auto, _ = build_prompts(kb, "Activités: développeur", language_pref="auto")
    assert "ACTUAL JOB DESCRIPTION BODY" in sys_auto

    ok_warnings = validate_draft(_draft(), kb)
    assert ok_warnings == []

    bad = _draft(paragraphs=["I deployed clusters with Kubernetes and Docker.", "Second paragraph."])
    with pytest.raises(GuardrailError, match="Kubernetes"):
        validate_draft(bad, kb)

    hype = _draft(paragraphs=["I am thrilled to apply for this dream job.", "Second paragraph."])
    warnings = validate_draft(hype, kb)
    assert any("cliché" in w.lower() for w in warnings)
