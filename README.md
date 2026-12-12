# Cover Letter Studio

Self-hosted **FastAPI** web studio and API that turns a job posting **URL** (or pasted description) into a **Swiss-tone, fact-grounded cover letter** exported simultaneously as pixel-identical **`.docx`** and **`.pdf`**, paired with a static CV variant recommendation (`Research FR/EN` or `Java FR/EN`).

## Key Features & Security Model

- **Zero-Hallucination Knowledge Bank:** Prompts are grounded exclusively in a private gitignored `private/knowledge_bank.yaml` allow-list (`examples/knowledge_bank.example.yaml` provided as a template).
- **Swiss "You, Me, Us" (`Vous, Moi, Nous`) Structure & Post-Generation Guardrails:** Drafts follow a focused 3-part narrative (company context, matching paid proof, team fit) while blocking any forbidden/unverified technologies (`forbidden_claims`), enforces 1-page length awareness, and flags overly expressive marketing clichés.
- **Locked-Down Claude CLI Provider (`LlmProvider`):** Executes headless `claude -p --model opus` inside an isolated temporary directory with `--tools ""`, `--restricted`, `--strict-mcp-config`, `--disable-slash-commands`, `--no-session-persistence`, and strict JSON Schema output (`--json-schema`) so untrusted job postings cannot invoke tools or read host files.
- **Automatic Company Research Enrichment (`researcher.py`):** Infers the employer and official site from the posting URL/text (or optional overrides), gathers concise background from Wikipedia (EN/FR), Wikidata + SSRF-safe official website metadata, and web search snippets, and injects it inside `<untrusted_company_research>` tags so letters show concrete knowledge of the company.
- **SSRF-Safe URL Ingestion:** Validates `http`/`https` schemes and resolves DNS on every redirect hop to block loopback, RFC1918, and cloud metadata IPs. Gracefully prompts for pasted text when sites like Indeed/LinkedIn serve Cloudflare or login gates.
- **Identical DOCX + PDF Rendering:** Generates styled A4 Swiss business letters via `python-docx` and converts the exact `.docx` to `.pdf` using isolated headless LibreOffice (`soffice`).
- **Fail-Closed Auth:** Protects all generation/download endpoints with **Cloudflare Access JWT verification** (`Cf-Access-Jwt-Assertion`) and/or timing-safe **Bearer `API_TOKEN`** authentication.

## Local Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env
cp examples/knowledge_bank.example.yaml private/knowledge_bank.yaml
.venv/bin/pytest -v
.venv/bin/uvicorn letter_studio.app:create_app --factory --host 127.0.0.1 --port 8010
```

## API Endpoints

- `GET /` — Single-page Web UI
- `GET /health` — Readiness check (`claude_cli`, `libreoffice`, `knowledge_bank_loaded`)
- `GET /api/auth/me` — Auth status check (protected)
- `POST /api/generate` — Generate `.docx` + `.pdf` from `{url?, job_text?, language, extra_notes?}` (protected)
- `GET /api/letters` — List recent generated letters (protected)
- `GET /api/letters/{letter_id}/docx` & `/pdf` — Download generated artifacts (protected)
- `DELETE /api/letters/{letter_id}` — Remove stored letter artifacts (protected)

## Exposing Safely via Cloudflare Tunnel + Access

1. Keep the service bound strictly to `127.0.0.1:8010` (`deploy/cover-letter-studio.service`).
2. Add a public hostname in Cloudflare Zero Trust Tunnel pointing to `http://127.0.0.1:8010`.
3. Attach a **Cloudflare Access** Self-Hosted Application policy (Email OTP / GitHub login restricted to your email).
4. Set `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, and `ALLOWED_CF_EMAIL` in `.env` so FastAPI cryptographically verifies `Cf-Access-Jwt-Assertion` on every API request in addition to Cloudflare's edge gate.
