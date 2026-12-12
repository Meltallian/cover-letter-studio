from __future__ import annotations

import socket

import httpx
import pytest
import respx

from letter_studio.fetcher import JobFetchError, fetch_job_from_url, parse_job_html


def test_parse_job_html_json_ld_and_bot_block():
    html = """
    <html><head>
    <script type="application/ld+json">
    {"@type": "JobPosting", "title": "Python Backend Engineer",
     "hiringOrganization": {"name": "UNIL"},
     "jobLocation": {"address": {"postalCode": "1015", "addressLocality": "Lausanne"}},
     "description": "<p>Build reliable FastAPI, Pydantic, and PostgreSQL backend services for scientific data pipelines and containerized deployments on Linux.</p>"}
    </script></head><body></body></html>
    """
    job = parse_job_html("https://jobs.example.ch/1", html)
    assert job.title == "Python Backend Engineer"
    assert job.company == "UNIL"
    assert "FastAPI" in job.text

    with pytest.raises(JobFetchError, match="anti-bot"):
        parse_job_html("https://ch.indeed.com/viewjob", "<html><title>Just a moment...</title></html>")


@pytest.mark.asyncio
async def test_fetch_job_blocks_private_redirect(monkeypatch):
    def fake_getaddrinfo(host, *args, **kwargs):
        ip = "127.0.0.1" if host == "internal.example" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with respx.mock() as mock:
        mock.get("https://public.example.ch/job").mock(
            return_value=httpx.Response(302, headers={"location": "https://internal.example/admin"})
        )
        async with httpx.AsyncClient() as client:
            with pytest.raises(JobFetchError, match="Blocked redirect"):
                await fetch_job_from_url(client, "https://public.example.ch/job")
