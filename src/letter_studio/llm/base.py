from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, Field


class CoverLetterDraft(BaseModel):
    language: Literal["fr", "en"]
    company_name: str = Field(min_length=1, max_length=120)
    job_title: str = Field(min_length=1, max_length=160)
    recipient_lines: list[str] = Field(default_factory=list, max_length=5)
    subject: str = Field(min_length=3, max_length=220)
    salutation: str = Field(min_length=2, max_length=120)
    paragraphs: list[str] = Field(min_length=2, max_length=5)
    closing: str = Field(min_length=3, max_length=240)
    recommended_cv: Literal["research_fr", "research_en", "java_fr", "java_en"]
    recommended_cv_reason: str = Field(min_length=5, max_length=400)
    fit_notes: list[str] = Field(default_factory=list, max_length=6)


class LlmProviderError(RuntimeError):
    """Raised when the configured LLM backend fails or returns invalid output."""


class LlmProvider(ABC):
    """Pluggable LLM generation interface."""

    @abstractmethod
    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model: str | None = None,
    ) -> dict[str, Any]:
        """Generate structured JSON matching `json_schema`."""
