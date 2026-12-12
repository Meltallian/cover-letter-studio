from __future__ import annotations

import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel

from letter_studio.config import AppConfig, EnvSettings, load_knowledge_bank
from letter_studio.fetcher import FetchedJob, fetch_job_from_url
from letter_studio.guardrails import build_prompts, validate_draft
from letter_studio.llm.base import CoverLetterDraft, LlmProvider
from letter_studio.renderer import convert_docx_to_pdf, render_docx
from letter_studio.researcher import CompanyResearch, infer_company_target, research_company
from letter_studio.security import sanitize_filename_part, validate_letter_id


class GenerateRequest(BaseModel):
    url: str | None = None
    job_text: str | None = None
    company_name: str | None = None
    company_url: str | None = None
    enable_research: bool = True
    language: Literal["auto", "fr", "en"] = "auto"
    model: Literal["opus", "sonnet", "fable"] | None = None
    extra_notes: str = ""


class LetterRecord(BaseModel):
    letter_id: str
    created_at: str
    source_url: str | None = None
    filename_base: str
    draft: CoverLetterDraft
    warnings: list[str]
    company_research: CompanyResearch | None = None
    docx_url: str
    pdf_url: str


class LetterService:
    """Coordinates job ingestion, company research, grounded LLM drafting, DOCX/PDF rendering, and storage."""

    def __init__(
        self,
        *,
        settings: EnvSettings,
        app_config: AppConfig,
        llm_provider: LlmProvider,
    ) -> None:
        self.settings = settings
        self.app_config = app_config
        self.llm_provider = llm_provider

    async def generate_letter(self, req: GenerateRequest) -> LetterRecord:
        knowledge = load_knowledge_bank(self.settings.knowledge_bank_path)

        raw_url = (req.url or "").strip() or None
        raw_text = (req.job_text or "").strip()
        fetched: FetchedJob | None = None

        http_headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "fr-CH,fr;q=0.9,en;q=0.8",
        }

        if not raw_text:
            if not raw_url:
                raise ValueError("Provide either a job posting URL or pasted job description text.")
            timeout = httpx.Timeout(float(self.app_config.fetcher.timeout_seconds))
            async with httpx.AsyncClient(timeout=timeout, verify=True, headers=http_headers) as client:
                fetched = await fetch_job_from_url(
                    client,
                    raw_url,
                    max_bytes=self.app_config.fetcher.max_bytes,
                )
            job_text = fetched.text
        else:
            job_text = raw_text[:12000]

        company_research: CompanyResearch | None = None
        if req.enable_research and self.app_config.research.enabled:
            comp_name, comp_url = infer_company_target(
                url=raw_url,
                job_text=job_text,
                fetched=fetched,
                explicit_company=req.company_name,
                explicit_company_url=req.company_url,
            )
            if comp_name or comp_url:
                res_timeout = httpx.Timeout(float(self.app_config.research.timeout_seconds))
                async with httpx.AsyncClient(timeout=res_timeout, verify=True, headers=http_headers) as rclient:
                    res = await research_company(
                        rclient,
                        company_name=comp_name,
                        company_url=comp_url,
                        language_hint="fr" if req.language == "fr" else "en",
                    )
                if res.summary_text or res.sources_used or res.company_name:
                    company_research = res

        sys_prompt, user_prompt = build_prompts(
            knowledge,
            job_text,
            source_url=raw_url,
            language_pref=req.language,
            extra_notes=req.extra_notes,
            company_research=company_research,
        )

        raw_draft = await self.llm_provider.generate(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            json_schema=CoverLetterDraft.model_json_schema(),
            model=req.model,
        )
        draft = CoverLetterDraft.model_validate(raw_draft)
        warnings = validate_draft(draft, knowledge)

        letter_id = uuid.uuid4().hex
        letter_dir = self.settings.output_dir / letter_id
        letter_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(letter_dir, 0o700)

        company_slug = sanitize_filename_part(draft.company_name, "Company")
        name_slug = sanitize_filename_part(knowledge.identity.full_name, "Candidate")
        filename_base = f"Cover_Letter_{name_slug}_{company_slug}_{draft.language.upper()}"

        docx_path = letter_dir / f"{filename_base}.docx"
        pdf_path = letter_dir / f"{filename_base}.pdf"

        render_docx(
            docx_path,
            knowledge.identity,
            draft,
            font_name=self.app_config.renderer.font_name,
        )
        await convert_docx_to_pdf(
            docx_path,
            pdf_path,
            libreoffice_bin=self.app_config.renderer.libreoffice_bin,
            timeout=float(self.app_config.renderer.pdf_timeout_seconds),
        )
        os.chmod(docx_path, 0o600)
        os.chmod(pdf_path, 0o600)

        record = LetterRecord(
            letter_id=letter_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            source_url=raw_url,
            filename_base=filename_base,
            draft=draft,
            warnings=warnings,
            company_research=company_research,
            docx_url=f"/api/letters/{letter_id}/docx",
            pdf_url=f"/api/letters/{letter_id}/pdf",
        )
        meta_path = letter_dir / "meta.json"
        meta_path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        os.chmod(meta_path, 0o600)
        return record

    def list_letters(self, *, limit: int = 30) -> list[LetterRecord]:
        out_root = self.settings.output_dir
        if not out_root.exists():
            return []
        records: list[LetterRecord] = []
        for meta_path in out_root.glob("*/meta.json"):
            try:
                rec = LetterRecord.model_validate_json(meta_path.read_text(encoding="utf-8"))
                records.append(rec)
            except Exception:
                continue
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records[:limit]

    def get_letter_file(self, letter_id: str, fmt: Literal["docx", "pdf"]) -> tuple[Path, str]:
        safe_id = validate_letter_id(letter_id)
        letter_dir = self.settings.output_dir / safe_id
        meta_path = letter_dir / "meta.json"
        if not meta_path.exists():
            raise FileNotFoundError(f"Letter {safe_id} not found")
        rec = LetterRecord.model_validate_json(meta_path.read_text(encoding="utf-8"))
        file_path = letter_dir / f"{rec.filename_base}.{fmt}"
        if not file_path.exists():
            raise FileNotFoundError(f"Artifact {file_path.name} not found")
        return file_path, f"{rec.filename_base}.{fmt}"

    def delete_letter(self, letter_id: str) -> bool:
        safe_id = validate_letter_id(letter_id)
        letter_dir = self.settings.output_dir / safe_id
        if not letter_dir.exists():
            return False
        shutil.rmtree(letter_dir)
        return True
