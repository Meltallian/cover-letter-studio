# Agent Handoff (`cover-letter-studio`)

> **Created:** 2026-12-12
> **GitHub:** `https://github.com/Meltallian/cover-letter-studio`
> **VM Path:** `/home/ubuntu/cover-letter-studio` (`systemd`: `cover-letter-studio.service`, bound to `127.0.0.1:8010`)

## Architecture

- `src/letter_studio/config.py`: `KnowledgeBank`, `AppConfig`, `EnvSettings`
- `src/letter_studio/security.py`: SSRF IP/DNS validation (`validate_external_url`), Bearer + Cloudflare Access RS256 JWT auth (`authenticate_request`)
- `src/letter_studio/researcher.py`: Best-effort, SSRF-safe company research across Wikipedia, Wikidata/official website, and DuckDuckGo HTML snippets (`infer_company_target`, `research_company`)
- `src/letter_studio/fetcher.py`: Redirect-hop-checked HTTP fetcher + JSON-LD `JobPosting` / HTML extraction + bot-block detection
- `src/letter_studio/llm/base.py` & `claude_cli.py`: Pluggable `LlmProvider` + locked-down `claude -p --model opus` subprocess runner
- `src/letter_studio/guardrails.py`: Grounded Swiss "You, Me, Us" (`Vous, Moi, Nous`) prompt builder + `forbidden_claims` & hype cliché checks
- `src/letter_studio/renderer.py`: A4 Swiss `python-docx` builder + isolated headless `soffice --convert-to pdf`
- `src/letter_studio/service.py` & `app.py` & `static/index.html`: Orchestration, FastAPI routes, and zero-dependency single-page UI

## Operational Notes

- `.env` and `private/knowledge_bank.yaml` live **only on the VM** (`chmod 600`, gitignored).
- `CLAUDE_CODE_OAUTH_TOKEN` can be set in `.env` (or falls back to `~/.claude` OAuth session).
- Test suite: `cd ~/cover-letter-studio && .venv/bin/pytest -v`
