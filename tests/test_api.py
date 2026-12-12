from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from letter_studio.app import create_app
from letter_studio.config import AppConfig, EnvSettings
from letter_studio.llm.base import LlmProvider


class _MockLlmProvider(LlmProvider):
    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model: str | None = None,
    ) -> dict[str, Any]:
        return {
            "language": "en",
            "company_name": "Example Corp",
            "job_title": "Backend Engineer",
            "recipient_lines": ["Example Corp", "Lausanne"],
            "subject": "Application - Backend Engineer",
            "salutation": "Dear Hiring Team,",
            "paragraphs": [
                "I am applying for the Backend Engineer position.",
                "My recent work with FastAPI, SQL, and Docker aligns with your stack.",
            ],
            "closing": "Sincerely,",
            "recommended_cv": "research_en",
            "recommended_cv_reason": "English Python/Docker backend role.",
            "fit_notes": ["Direct FastAPI match."],
        }


def test_api_auth_generate_download_and_delete(tmp_path: Path):
    settings = EnvSettings(
        _env_file=None,
        api_token="test-token-abc",
        knowledge_bank_path=Path("examples/knowledge_bank.example.yaml"),
        output_dir=tmp_path / "out",
    )
    app = create_app(settings=settings, app_config=AppConfig(), llm_provider=_MockLlmProvider())
    client = TestClient(app)

    # Health & UI shell load cleanly
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200

    # Protected endpoints fail closed without auth
    assert client.post("/api/generate", json={"job_text": "Python engineer"}).status_code == 401
    assert client.get("/api/letters").status_code == 401

    headers = {"Authorization": "Bearer test-token-abc"}
    gen = client.post(
        "/api/generate",
        headers=headers,
        json={"job_text": "Looking for a Python FastAPI backend engineer in Lausanne.", "enable_research": False},
    )
    assert gen.status_code == 200, gen.text
    payload = gen.json()
    lid = payload["letter_id"]
    assert payload["draft"]["recommended_cv"] == "research_en"
    assert payload["filename_base"] == "cover_letter_backend_engineer"

    # List & downloads work
    listed = client.get("/api/letters", headers=headers)
    assert listed.status_code == 200 and len(listed.json()) == 1

    docx_res = client.get(payload["docx_url"], headers=headers)
    assert docx_res.status_code == 200
    assert docx_res.content[:2] == b"PK"

    pdf_res = client.get(payload["pdf_url"], headers=headers)
    assert pdf_res.status_code == 200
    assert pdf_res.content[:5] == b"%PDF-"

    # Path traversal rejected
    assert client.get("/api/letters/not-a-valid-id/pdf", headers=headers).status_code == 400

    # Delete works
    assert client.delete(f"/api/letters/{lid}", headers=headers).status_code == 200
    assert client.get("/api/letters", headers=headers).json() == []


def test_api_with_company_research(tmp_path: Path, monkeypatch):
    from letter_studio.researcher import CompanyResearch

    captured_prompts: list[str] = []

    class _CapturingLlm(LlmProvider):
        async def generate(self, *, system_prompt: str, user_prompt: str, json_schema, model: str | None = None):
            captured_prompts.append(user_prompt)
            return {
                "language": "en",
                "company_name": "Nexthink",
                "job_title": "Backend Engineer",
                "recipient_lines": ["Nexthink", "Prilly"],
                "subject": "Application - Backend Engineer",
                "salutation": "Dear Hiring Team,",
                "paragraphs": [
                    "I am applying for the Backend Engineer position at Nexthink.",
                    "Nexthink's focus on digital employee experience aligns with my Python and Linux background.",
                ],
                "closing": "Sincerely,",
                "recommended_cv": "research_en",
                "recommended_cv_reason": "English Python/Linux backend role.",
                "fit_notes": ["Strong backend fit."],
            }

    async def fake_research(*args, **kwargs):
        return CompanyResearch(
            company_name="Nexthink",
            official_url="https://www.nexthink.com",
            sources_used=["wikipedia", "official_website"],
            summary_text="Wikipedia (en, Nexthink): Swiss software company specializing in digital employee experience (DEX).",
        )

    monkeypatch.setattr("letter_studio.service.research_company", fake_research)

    settings = EnvSettings(
        _env_file=None,
        api_token="test-token-abc",
        knowledge_bank_path=Path("examples/knowledge_bank.example.yaml"),
        output_dir=tmp_path / "out",
    )
    app = create_app(settings=settings, app_config=AppConfig(), llm_provider=_CapturingLlm())
    client = TestClient(app)

    res = client.post(
        "/api/generate",
        headers={"Authorization": "Bearer test-token-abc"},
        json={"job_text": "Backend Engineer @ Nexthink\nPython & Linux", "enable_research": True},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["company_research"]["company_name"] == "Nexthink"
    assert data["company_research"]["sources_used"] == ["wikipedia", "official_website"]
    assert "<untrusted_company_research>" in captured_prompts[0]
    assert "digital employee experience" in captured_prompts[0]
