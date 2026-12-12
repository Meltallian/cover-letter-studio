from __future__ import annotations

import asyncio
import json
import os
import tempfile
from typing import Any

from letter_studio.llm.base import LlmProvider, LlmProviderError


class ClaudeCliProvider(LlmProvider):
    """Invoke locked-down headless Claude Code CLI (`claude -p`) with zero tools."""

    def __init__(
        self,
        *,
        claude_bin: str = "/home/ubuntu/.local/bin/claude",
        model: str = "opus",
        oauth_token: str = "",
        timeout_seconds: float = 90.0,
        max_concurrent: int = 2,
    ) -> None:
        self.claude_bin = claude_bin
        self.model = model
        self.oauth_token = oauth_token
        self.timeout_seconds = timeout_seconds
        self._semaphore = asyncio.Semaphore(max_concurrent)

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model: str | None = None,
    ) -> dict[str, Any]:
        cmd = [
            self.claude_bin,
            "-p",
            "--model",
            (model or self.model),
            "--tools",
            "",
            "--restricted",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--permission-prompts",
            "none",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(json_schema),
            "--system-prompt",
            system_prompt,
        ]

        env = os.environ.copy()
        if self.oauth_token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = self.oauth_token

        async with self._semaphore:
            with tempfile.TemporaryDirectory(prefix="claude_sandbox_") as tmpdir:
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        cwd=tmpdir,
                        env=env,
                    )
                except FileNotFoundError as exc:
                    raise LlmProviderError(
                        f"Claude CLI binary not found at {self.claude_bin!r}."
                    ) from exc

                try:
                    stdout_b, stderr_b = await asyncio.wait_for(
                        proc.communicate(input=user_prompt.encode("utf-8")),
                        timeout=self.timeout_seconds,
                    )
                except TimeoutError as exc:
                    proc.kill()
                    await proc.wait()
                    raise LlmProviderError(
                        f"Claude CLI timed out after {self.timeout_seconds}s."
                    ) from exc

        stdout_txt = stdout_b.decode("utf-8", errors="replace").strip()
        stderr_txt = stderr_b.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            raise LlmProviderError(
                f"Claude CLI exited with code {proc.returncode}: {(stderr_txt or stdout_txt)[:300]}"
            )

        try:
            envelope = json.loads(stdout_txt)
        except json.JSONDecodeError as exc:
            raise LlmProviderError(
                f"Claude CLI returned non-JSON stdout: {stdout_txt[:200]}"
            ) from exc

        if not isinstance(envelope, dict) or envelope.get("is_error"):
            err_detail = envelope.get("result") if isinstance(envelope, dict) else stdout_txt
            raise LlmProviderError(f"Claude CLI reported an error: {str(err_detail)[:300]}")

        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return structured

        raw_result = envelope.get("result")
        if isinstance(raw_result, str):
            try:
                parsed = json.loads(raw_result)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError as exc:
                raise LlmProviderError("Claude CLI result was not valid JSON.") from exc

        raise LlmProviderError("Claude CLI did not return structured JSON output.")
