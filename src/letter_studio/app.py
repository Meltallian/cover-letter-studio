from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse

from letter_studio.config import AppConfig, EnvSettings, load_app_config, load_knowledge_bank
from letter_studio.fetcher import JobFetchError
from letter_studio.guardrails import GuardrailError
from letter_studio.llm.base import LlmProvider, LlmProviderError
from letter_studio.llm.claude_cli import ClaudeCliProvider
from letter_studio.renderer import RenderError
from letter_studio.security import UnsafeUrlError, authenticate_request
from letter_studio.service import GenerateRequest, LetterRecord, LetterService

_STATIC_DIR = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)


def create_app(
    *,
    settings: EnvSettings | None = None,
    app_config: AppConfig | None = None,
    llm_provider: LlmProvider | None = None,
) -> FastAPI:
    env = settings or EnvSettings()
    cfg = app_config or load_app_config(env.config_path)

    logging.basicConfig(
        level=getattr(logging, env.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    provider = llm_provider or ClaudeCliProvider(
        claude_bin=env.claude_bin,
        model=env.effective_model(cfg),
        oauth_token=env.oauth_token_value,
        timeout_seconds=float(cfg.llm.timeout_seconds),
        max_concurrent=cfg.llm.max_concurrent,
    )
    service = LetterService(settings=env, app_config=cfg, llm_provider=provider)

    app = FastAPI(
        title="Cover Letter Studio",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )

    def auth_dep(request: Request) -> str:
        return authenticate_request(request, env)

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        html_path = _STATIC_DIR / "index.html"
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @app.get("/health")
    async def health() -> dict[str, object]:
        kb_ok = False
        try:
            load_knowledge_bank(env.knowledge_bank_path)
            kb_ok = True
        except Exception:
            kb_ok = False
        return {
            "status": "ok",
            "model": env.effective_model(cfg),
            "claude_cli": Path(env.claude_bin).exists() or shutil.which("claude") is not None,
            "libreoffice": shutil.which(cfg.renderer.libreoffice_bin) is not None,
            "knowledge_bank_loaded": kb_ok,
            "cf_access_enabled": env.cf_access_enabled,
        }

    @app.get("/api/auth/me")
    async def auth_me(principal: str = Depends(auth_dep)) -> dict[str, str]:
        return {"principal": principal}

    @app.post("/api/generate", response_model=LetterRecord)
    async def generate(
        req: GenerateRequest,
        _principal: str = Depends(auth_dep),
    ) -> LetterRecord:
        try:
            return await service.generate_letter(req)
        except (ValueError, UnsafeUrlError, JobFetchError, GuardrailError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except (LlmProviderError, RenderError) as exc:
            logger.error("Generation pipeline error: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=str(exc),
            ) from exc

    @app.get("/api/letters", response_model=list[LetterRecord])
    async def list_letters(_principal: str = Depends(auth_dep)) -> list[LetterRecord]:
        return service.list_letters()

    @app.get("/api/letters/{letter_id}/{fmt}")
    async def download_letter(
        letter_id: str,
        fmt: Literal["docx", "pdf"],
        _principal: str = Depends(auth_dep),
    ) -> FileResponse:
        try:
            path, filename = service.get_letter_file(letter_id, fmt)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        media_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if fmt == "docx"
            else "application/pdf"
        )
        return FileResponse(path=path, filename=filename, media_type=media_type)

    @app.delete("/api/letters/{letter_id}")
    async def delete_letter(
        letter_id: str,
        _principal: str = Depends(auth_dep),
    ) -> dict[str, bool]:
        deleted = service.delete_letter(letter_id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Letter not found")
        return {"deleted": True}

    return app


def run_cli() -> None:
    env = EnvSettings()
    uvicorn.run(
        "letter_studio.app:create_app",
        factory=True,
        host=env.host,
        port=env.port,
        log_level=env.log_level.lower(),
    )
