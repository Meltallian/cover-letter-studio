from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class CandidateIdentity(BaseModel):
    full_name: str
    location: str
    email: str
    phone: str = ""
    github: str = ""
    linkedin: str = ""


class ExperienceEntry(BaseModel):
    role: str
    company: str
    period: str
    location: str = ""
    category: str = "paid"
    highlights: list[str] = Field(default_factory=list)


class EducationEntry(BaseModel):
    degree: str
    institution: str
    period: str
    highlights: list[str] = Field(default_factory=list)


class SideProjectEntry(BaseModel):
    name: str
    summary: str
    stack: list[str] = Field(default_factory=list)
    url: str = ""


class CvVariant(BaseModel):
    id: str
    label: str
    when_to_use: str


class KnowledgeBank(BaseModel):
    identity: CandidateIdentity
    languages: list[str] = Field(default_factory=list)
    availability: str = ""
    nationality: str = ""
    narrative: str = ""
    tone_rules: list[str] = Field(default_factory=list)
    forbidden_claims: list[str] = Field(default_factory=list)
    allowed_skills: list[str] = Field(default_factory=list)
    experiences: list[ExperienceEntry] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)
    side_projects: list[SideProjectEntry] = Field(default_factory=list)
    cv_variants: list[CvVariant] = Field(default_factory=list)


class LlmConfig(BaseModel):
    provider: str = "claude_cli"
    model: str = "opus"
    timeout_seconds: int = Field(default=90, ge=10, le=300)
    max_concurrent: int = Field(default=2, ge=1, le=8)


class RendererConfig(BaseModel):
    libreoffice_bin: str = "soffice"
    font_name: str = "Liberation Sans"
    pdf_timeout_seconds: int = Field(default=45, ge=10, le=180)


class FetcherConfig(BaseModel):
    timeout_seconds: int = Field(default=12, ge=3, le=60)
    max_bytes: int = Field(default=2_097_152, ge=65_536, le=10_485_760)


class ResearchConfig(BaseModel):
    enabled: bool = True
    timeout_seconds: int = Field(default=8, ge=3, le=30)


class AppConfig(BaseModel):
    llm: LlmConfig = Field(default_factory=LlmConfig)
    renderer: RendererConfig = Field(default_factory=RendererConfig)
    fetcher: FetcherConfig = Field(default_factory=FetcherConfig)
    research: ResearchConfig = Field(default_factory=ResearchConfig)


class EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    api_token: SecretStr | None = None
    claude_code_oauth_token: SecretStr | None = None
    claude_model: str | None = None
    claude_bin: str = "/home/ubuntu/.local/bin/claude"

    cf_access_team_domain: str | None = None
    cf_access_aud: str | None = None
    allowed_cf_email: str | None = None

    knowledge_bank_path: Path = Path("private/knowledge_bank.yaml")
    config_path: Path = Path("config.yaml")
    output_dir: Path = Path("output")
    host: str = "127.0.0.1"
    port: int = 8010
    log_level: str = "INFO"

    @property
    def api_token_value(self) -> str:
        return self.api_token.get_secret_value().strip() if self.api_token else ""

    @property
    def oauth_token_value(self) -> str:
        return (
            self.claude_code_oauth_token.get_secret_value().strip()
            if self.claude_code_oauth_token
            else ""
        )

    @property
    def cf_access_enabled(self) -> bool:
        return bool(
            self.cf_access_team_domain
            and self.cf_access_team_domain.strip()
            and self.cf_access_aud
            and self.cf_access_aud.strip()
        )

    def effective_model(self, app_config: AppConfig) -> str:
        if self.claude_model and self.claude_model.strip():
            return self.claude_model.strip()
        return app_config.llm.model

    def redacted_summary(self) -> dict[str, Any]:
        return {
            "api_token": "***" if self.api_token_value else "(unset)",
            "claude_code_oauth_token": "***" if self.oauth_token_value else "(unset)",
            "claude_bin": self.claude_bin,
            "cf_access_enabled": self.cf_access_enabled,
            "knowledge_bank_path": str(self.knowledge_bank_path),
            "output_dir": str(self.output_dir),
        }


def load_app_config(path: Path) -> AppConfig:
    if not path.exists():
        return AppConfig()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return AppConfig.model_validate(data)


def load_knowledge_bank(path: Path) -> KnowledgeBank:
    if not path.exists():
        raise FileNotFoundError(
            f"Knowledge bank file not found at {path}. "
            "Copy examples/knowledge_bank.example.yaml to private/knowledge_bank.yaml."
        )
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return KnowledgeBank.model_validate(data)
