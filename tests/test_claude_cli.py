from __future__ import annotations

import json

import pytest

from letter_studio.llm.base import LlmProviderError
from letter_studio.llm.claude_cli import ClaudeCliProvider


class _FakeProc:
    def __init__(self, returncode: int, stdout: bytes, stderr: bytes = b"") -> None:
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr

    async def communicate(self, input: bytes | None = None):
        return self._stdout, self._stderr

    def kill(self) -> None:
        pass

    async def wait(self) -> int:
        return self.returncode


@pytest.mark.asyncio
async def test_claude_cli_provider_flags_and_structured_output(monkeypatch):
    captured: dict = {}

    async def fake_exec(*cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = kwargs
        envelope = {
            "is_error": False,
            "structured_output": {"company_name": "UNIL", "language": "fr"},
        }
        return _FakeProc(0, json.dumps(envelope).encode("utf-8"))

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)

    provider = ClaudeCliProvider(
        claude_bin="/usr/local/bin/claude",
        model="opus",
        oauth_token="tok-123",
    )
    out = await provider.generate(
        system_prompt="SYS",
        user_prompt="USER_PROMPT",
        json_schema={"type": "object"},
        model="sonnet",
    )
    assert out == {"company_name": "UNIL", "language": "fr"}

    cmd = captured["cmd"]
    assert "--tools" in cmd and cmd[cmd.index("--tools") + 1] == ""
    assert "--restricted" in cmd
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    assert "--strict-mcp-config" in cmd
    assert "--no-session-persistence" in cmd
    assert captured["kwargs"]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-123"


@pytest.mark.asyncio
async def test_claude_cli_provider_raises_on_error(monkeypatch):
    async def fake_exec(*cmd, **kwargs):
        return _FakeProc(1, b"", b"auth failed")

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)
    provider = ClaudeCliProvider(claude_bin="/usr/local/bin/claude")
    with pytest.raises(LlmProviderError, match="exited with code 1"):
        await provider.generate(system_prompt="S", user_prompt="U", json_schema={})
