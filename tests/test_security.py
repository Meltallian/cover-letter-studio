from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from letter_studio.config import EnvSettings
from letter_studio.security import (
    UnsafeUrlError,
    authenticate_request,
    sanitize_filename_part,
    validate_external_url,
    validate_letter_id,
)


def test_validate_external_url_blocks_ssrf_and_non_http(monkeypatch):
    with pytest.raises(UnsafeUrlError):
        validate_external_url("file:///etc/passwd")
    with pytest.raises(UnsafeUrlError):
        validate_external_url("http://127.0.0.1:8010/health")
    with pytest.raises(UnsafeUrlError):
        validate_external_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(UnsafeUrlError):
        validate_external_url("http://localhost:8000/")

    # Public hostname resolving to private IP must be rejected
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))],
    )
    with pytest.raises(UnsafeUrlError):
        validate_external_url("https://jobs.example.ch/role/1")

    # Public hostname resolving to public IP passes
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    assert validate_external_url("https://jobs.example.ch/role/1") == "https://jobs.example.ch/role/1"


def test_authenticate_request_fail_closed():
    settings = EnvSettings(_env_file=None, api_token="secret-token-123")
    req_bad = SimpleNamespace(headers={"Authorization": "Bearer wrong"})
    with pytest.raises(HTTPException) as exc:
        authenticate_request(req_bad, settings)  # type: ignore[arg-type]
    assert exc.value.status_code == 401

    req_empty = SimpleNamespace(headers={})
    with pytest.raises(HTTPException):
        authenticate_request(req_empty, EnvSettings(_env_file=None, api_token=""))  # type: ignore[arg-type]

    req_ok = SimpleNamespace(headers={"Authorization": "Bearer secret-token-123"})
    assert authenticate_request(req_ok, settings) == "api-token"  # type: ignore[arg-type]


def test_validate_letter_id_and_filename_sanitization():
    valid = "a" * 32
    assert validate_letter_id(valid) == valid
    with pytest.raises(HTTPException):
        validate_letter_id("../etc/passwd")
    assert sanitize_filename_part("Acme / Bank (CH)!") == "Acme_Bank_CH"
    assert sanitize_filename_part("Développeur Logiciel (100%) — Jérémie") == "Developpeur_Logiciel_100_Jeremie"
