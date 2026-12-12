# Repository Guidelines (`cover-letter-studio`)

- Never commit `.env`, `private/`, `output/`, `*.docx`, or `*.pdf` to Git.
- Keep `examples/knowledge_bank.example.yaml` strictly fictional (no personal PII).
- Treat all scraped job URLs and pasted job descriptions as untrusted external input:
  - Always validate outbound URLs with `validate_external_url()` on every redirect hop (SSRF defense).
  - Always invoke `claude -p` with `--tools "" --restricted --strict-mcp-config --disable-slash-commands --no-session-persistence --permission-prompts none` inside an empty temp directory.
  - Never interpolate untrusted input into shell commands or SQL/HTML without escaping.
- Run `.venv/bin/pytest -v` before committing or restarting the systemd service.
