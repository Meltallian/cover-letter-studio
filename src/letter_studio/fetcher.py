from __future__ import annotations

import html
import json
import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel

from letter_studio.security import UnsafeUrlError, validate_external_url

_WS_RE = re.compile(r"\s+")
_TAG_RE = re.compile(r"<[^>]+>")
_BOT_BLOCK_RE = re.compile(
    r"(?:just a moment|cf-browser-verification|enable javascript and cookies|"
    r"attention required!\s*\|\s*cloudflare|captcha|access denied|robot check)",
    re.IGNORECASE,
)


class JobFetchError(RuntimeError):
    """Raised when a job URL cannot be fetched or parsed cleanly."""


class FetchedJob(BaseModel):
    url: str
    title: str = ""
    company: str = ""
    company_url: str | None = None
    location: str = ""
    text: str


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    return _WS_RE.sub(" ", html.unescape(raw)).strip()


def _strip_html(raw_html: str | None) -> str:
    if not raw_html:
        return ""
    return _clean_text(_TAG_RE.sub(" ", raw_html))


def parse_job_html(url: str, body_html: str) -> FetchedJob:
    if _BOT_BLOCK_RE.search(body_html[:8000]):
        raise JobFetchError(
            "Target site returned an anti-bot/Cloudflare challenge. "
            "Please paste the job description text directly."
        )

    soup = BeautifulSoup(body_html, "html.parser")

    for script in soup.select("script[type=\"application/ld+json\"]"):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        objs = data if isinstance(data, list) else [data]
        for obj in objs:
            if not isinstance(obj, dict):
                continue
            if obj.get("@type") == "JobPosting":
                title = _clean_text(str(obj.get("title") or ""))
                org = obj.get("hiringOrganization")
                company = _clean_text(org.get("name") if isinstance(org, dict) else str(org or ""))
                company_url: str | None = None
                if isinstance(org, dict):
                    same_as = org.get("sameAs") or org.get("url")
                    if isinstance(same_as, list) and same_as:
                        same_as = same_as[0]
                    if isinstance(same_as, str) and same_as.strip().startswith(("http://", "https://")):
                        company_url = same_as.strip()
                loc_obj = obj.get("jobLocation")
                location = ""
                if isinstance(loc_obj, dict):
                    addr = loc_obj.get("address") or {}
                    if isinstance(addr, dict):
                        location = _clean_text(
                            " ".join(
                                str(x)
                                for x in (addr.get("postalCode"), addr.get("addressLocality"))
                                if x
                            )
                        )
                desc = _strip_html(str(obj.get("description") or ""))
                if len(desc) >= 80:
                    parts = [
                        p
                        for p in (
                            f"Title: {title}" if title else "",
                            f"Company: {company}" if company else "",
                            f"Location: {location}" if location else "",
                            desc,
                        )
                        if p
                    ]
                    return FetchedJob(
                        url=url,
                        title=title,
                        company=company,
                        company_url=company_url,
                        location=location,
                        text="\n".join(parts)[:12000],
                    )

    for tag in soup.select("script, style, noscript, nav, footer, header, svg"):
        tag.decompose()

    title_el = soup.find("h1") or soup.find("title")
    title = _clean_text(title_el.get_text(" ", strip=True) if title_el else "")
    main = soup.find("main") or soup.find("article") or soup.find("body") or soup
    text = _clean_text(main.get_text(" ", strip=True))

    if len(text) < 120:
        raise JobFetchError(
            "Could not extract enough job text from this URL (likely JS-rendered or gated). "
            "Please paste the job description text directly."
        )

    return FetchedJob(
        url=url,
        title=title,
        text=(f"Page title: {title}\n{text}" if title else text)[:12000],
    )


async def fetch_job_from_url(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int = 2_097_152,
    max_redirects: int = 3,
) -> FetchedJob:
    current_url = validate_external_url(url)

    for _ in range(max_redirects + 1):
        try:
            resp = await client.get(current_url, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise JobFetchError(
                f"Failed to fetch job URL ({type(exc).__name__}). Please paste the job text instead."
            ) from exc

        if resp.status_code in {301, 302, 303, 307, 308}:
            location = resp.headers.get("location")
            if not location:
                raise JobFetchError("Redirect missing location header.")
            next_url = urljoin(current_url, location)
            try:
                current_url = validate_external_url(next_url)
            except UnsafeUrlError as exc:
                raise JobFetchError(f"Blocked redirect URL: {exc}") from exc
            continue

        if resp.status_code in {401, 403, 429, 503}:
            raise JobFetchError(
                f"Target site returned HTTP {resp.status_code} (likely bot protection or login wall). "
                "Please paste the job description text directly."
            )
        if resp.status_code >= 400:
            raise JobFetchError(
                f"Target site returned HTTP {resp.status_code}. Please verify the URL or paste the job text."
            )
        if len(resp.content) > max_bytes:
            raise JobFetchError("Target page exceeded size limit; please paste the job text directly.")

        return parse_job_html(current_url, resp.text)

    raise JobFetchError("Too many redirects while fetching job URL.")
