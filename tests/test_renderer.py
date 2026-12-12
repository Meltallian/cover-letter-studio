from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from docx import Document

from letter_studio.config import load_knowledge_bank
from letter_studio.llm.base import CoverLetterDraft
from letter_studio.renderer import convert_docx_to_pdf, format_swiss_date, render_docx


def test_format_swiss_date():
    dt = datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("Europe/Zurich"))
    assert format_swiss_date("fr", now=dt) == "Renens, le 1er décembre 2026"
    assert format_swiss_date("en", now=dt) == "Renens, 1 December 2026"


@pytest.mark.asyncio
async def test_render_docx_and_convert_pdf(tmp_path: Path):
    kb = load_knowledge_bank(Path("examples/knowledge_bank.example.yaml"))
    draft = CoverLetterDraft(
        language="fr",
        company_name="Université de Lausanne",
        job_title="Développeur Python",
        recipient_lines=["Université de Lausanne", "1015 Lausanne"],
        subject="Objet : Candidature - Développeur Python",
        salutation="Madame, Monsieur,",
        paragraphs=[
            "Je vous soumets ma candidature au poste de développeur Python.",
            "Mon expérience récente sur FastAPI et Podman correspond aux besoins techniques décrits.",
        ],
        closing="Je reste à disposition pour un entretien.\n\nAlex Martin",
        recommended_cv="research_fr",
        recommended_cv_reason="Poste Python / recherche en français.",
        fit_notes=["Bon alignement Python et Linux."],
    )

    docx_path = tmp_path / "letter.docx"
    render_docx(docx_path, kb.identity, draft)
    assert docx_path.exists()

    doc = Document(str(docx_path))
    full = "\n".join(p.text for p in doc.paragraphs)
    assert "Alex Martin" in full
    assert "Objet : Candidature - Développeur Python" in full
    # Appears once in header + once in signature (duplicate trailing signature stripped)
    assert full.count("Alex Martin") == 2

    if shutil.which("soffice"):
        pdf_path = tmp_path / "letter.pdf"
        await convert_docx_to_pdf(docx_path, pdf_path)
        assert pdf_path.exists()
        assert pdf_path.read_bytes()[:5] == b"%PDF-"
