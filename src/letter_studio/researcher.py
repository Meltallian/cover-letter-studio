from __future__ import annotations

import asyncio
import html
import re
import unicodedata
from urllib.parse import quote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from letter_studio.fetcher import FetchedJob
from letter_studio.security import UnsafeUrlError, validate_external_url

_WS_RE = re.compile(r"\s+")
_WIKIMEDIA_HEADERS = {
    "User-Agent": "CoverLetterStudio/0.1 (https://github.com/Meltallian/cover-letter-studio)"
}
_BOT_RE = re.compile(
    r"(?:just a moment|cf-browser-verification|captcha|access denied|anomaly|unusual traffic)",
    re.IGNORECASE,
)

_AGGREGATOR_HOSTS = (
    "jobup.ch",
    "jobs.ch",
    "job-room.ch",
    "swissdevjobs.ch",
    "linkedin.com",
    "indeed.",
    "glassdoor.",
    "smartrecruiters.com",
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workday.",
    "myworkdayjobs.com",
    "myscience.ch",
    "refline.ch",
    "ictjobs.ch",
    "eth-gethired.ch",
)

_ATS_SLUG_RE = re.compile(
    r"(?:jobs\.smartrecruiters\.com|jobs\.lever\.co|(?:boards|job-boards(?:\.eu)?)\.greenhouse\.io)/([^/?#]+)",
    re.IGNORECASE,
)


class CompanyResearch(BaseModel):
    company_name: str = ""
    official_url: str | None = None
    sources_used: list[str] = Field(default_factory=list)
    summary_text: str = ""


def _clean(raw: str | None) -> str:
    if not raw:
        return ""
    return _WS_RE.sub(" ", html.unescape(raw)).strip()


def _norm_tokens(text: str) -> set[str]:
    s = unicodedata.normalize("NFKD", text)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(
        r"\b(?:sa|sarl|sàrl|ag|gmbh|inc|ltd|llc|group|holding|switzerland|suisse|schweiz|bank|de|du|des|la|le|les|the|and|of)\b",
        " ",
        s,
    )
    return {tok for tok in re.findall(r"[a-z0-9]{2,}", s)}


def _is_aggregator_host(host: str) -> bool:
    h = host.lower().removeprefix("www.")
    return any(agg in h for agg in _AGGREGATOR_HOSTS)


def _titles_match(company_name: str, candidate_title: str) -> bool:
    c_toks = _norm_tokens(company_name)
    t_toks = _norm_tokens(candidate_title)
    if not c_toks or not t_toks:
        return False
    if c_toks & t_toks:
        return True
    c_joined = "".join(sorted(c_toks))
    t_joined = "".join(sorted(t_toks))
    return len(c_joined) >= 4 and (c_joined in t_joined or t_joined in c_joined)


def infer_company_target(
    *,
    url: str | None = None,
    job_text: str = "",
    fetched: FetchedJob | None = None,
    explicit_company: str | None = None,
    explicit_company_url: str | None = None,
) -> tuple[str, str | None]:
    """Infer (company_name, official_company_url) from user input, fetched metadata, URL, and text."""
    company_name = _clean(explicit_company) or (fetched.company if fetched else "")

    if not company_name and url:
        m_ats = _ATS_SLUG_RE.search(url)
        if m_ats:
            slug = m_ats.group(1).replace("-", " ").replace("_", " ").strip()
            if slug:
                company_name = slug.title()

    if not company_name and job_text:
        head_lines = [line.strip() for line in job_text.splitlines() if line.strip()][:6]
        for line in head_lines:
            m_lbl = re.match(
                r"^(?:company|entreprise|employer|employeur|organization|organisation)\s*[:\-]\s*(.+)$",
                line,
                re.IGNORECASE,
            )
            if m_lbl:
                company_name = _clean(m_lbl.group(1))[:100]
                break
            m_at = re.search(r"@\s*([A-ZÀ-Ÿ][^|()\n]{1,60})", line)
            if m_at:
                company_name = _clean(m_at.group(1))[:100]
                break
            m_dash = re.match(
                r"^([A-ZÀ-Ÿ0-9][^—–\-]{1,50}?)\s+[—–\-]\s+.{5,}$",
                line,
            )
            if m_dash and len(m_dash.group(1).split()) <= 5:
                company_name = _clean(m_dash.group(1))[:100]
                break

    if not company_name and url:
        host = (urlparse(url).hostname or "").lower()
        if host and not _is_aggregator_host(host):
            parts = [p for p in host.split(".") if p not in {"www", "jobs", "careers", "career", "apply", "recrutement"}]
            if parts:
                company_name = parts[0].upper() if len(parts[0]) <= 4 else parts[0].title()

    company_url = _clean(explicit_company_url) or (fetched.company_url if fetched else None)
    if not company_url and url:
        parsed = urlparse(url)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not _is_aggregator_host(parsed.hostname):
            company_url = f"{parsed.scheme}://{parsed.netloc}/"

    return company_name, (company_url or None)


async def _fetch_wikipedia_summary(
    client: httpx.AsyncClient,
    company_name: str,
    *,
    language_hint: str = "en",
) -> str | None:
    langs = ("fr", "en") if language_hint == "fr" else ("en", "fr")
    for lang in langs:
        try:
            r = await client.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                headers=_WIKIMEDIA_HEADERS,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": company_name,
                    "srlimit": 2,
                    "format": "json",
                },
            )
            if r.status_code != 200:
                continue
            hits = (r.json().get("query") or {}).get("search") or []
            for hit in hits:
                title = str(hit.get("title") or "").strip()
                if not title or not _titles_match(company_name, title):
                    continue
                sum_r = await client.get(
                    f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}",
                    headers=_WIKIMEDIA_HEADERS,
                )
                if sum_r.status_code != 200:
                    continue
                extract = _clean(sum_r.json().get("extract"))
                if len(extract) >= 60:
                    return f"Wikipedia ({lang}, {title}): {extract[:900]}"
        except Exception:
            continue
    return None


async def _discover_wikidata_website(client: httpx.AsyncClient, company_name: str) -> str | None:
    try:
        r = await client.get(
            "https://www.wikidata.org/w/api.php",
            headers=_WIKIMEDIA_HEADERS,
            params={
                "action": "wbsearchentities",
                "search": company_name,
                "language": "en",
                "limit": 2,
                "format": "json",
            },
        )
        if r.status_code != 200:
            return None
        items = r.json().get("search") or []
        for item in items:
            label = str(item.get("label") or "")
            qid = str(item.get("id") or "")
            if not qid or not _titles_match(company_name, label):
                continue
            ent_r = await client.get(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json", headers=_WIKIMEDIA_HEADERS)
            if ent_r.status_code != 200:
                continue
            claims = ((ent_r.json().get("entities") or {}).get(qid) or {}).get("claims") or {}
            p856 = claims.get("P856") or []
            if p856:
                val = ((p856[0].get("mainsnak") or {}).get("datavalue") or {}).get("value")
                if isinstance(val, str) and val.startswith(("http://", "https://")):
                    return val
    except Exception:
        return None
    return None


async def _fetch_official_site_summary(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int = 524_288,
    max_redirects: int = 3,
) -> tuple[str | None, str | None]:
    try:
        current = validate_external_url(url)
    except UnsafeUrlError:
        return None, None

    for _ in range(max_redirects + 1):
        try:
            resp = await client.get(current, follow_redirects=False)
        except Exception:
            return None, None

        if resp.status_code in {301, 302, 303, 307, 308}:
            loc = resp.headers.get("location")
            if not loc:
                return None, None
            try:
                current = validate_external_url(urljoin(current, loc))
            except UnsafeUrlError:
                return None, None
            continue

        if resp.status_code >= 400 or len(resp.content) > max_bytes:
            return None, None
        if _BOT_RE.search(resp.text[:6000]):
            return None, None

        soup = BeautifulSoup(resp.text, "html.parser")
        title_tag = soup.find("title")
        page_title = _clean(title_tag.get_text(" ", strip=True) if title_tag else "")
        meta_desc = ""
        meta = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
        if meta and meta.get("content"):
            meta_desc = _clean(str(meta["content"]))

        for tag in soup.select("script, style, noscript, nav, footer, header, svg"):
            tag.decompose()
        paras = [
            _clean(p.get_text(" ", strip=True))
            for p in soup.find_all(["p", "h1", "h2"])
        ]
        body_snippet = " ".join(p for p in paras if len(p) >= 40)[:750]
        parts = [p for p in (page_title, meta_desc, body_snippet) if p]
        if not parts:
            return current, None
        return current, f"Official website ({current}): " + " | ".join(parts)[:1000]

    return None, None


async def _fetch_ddg_snippets(client: httpx.AsyncClient, company_name: str) -> str | None:
    try:
        resp = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": f'"{company_name}" Switzerland'},
        )
        if resp.status_code != 200 or _BOT_RE.search(resp.text[:4000]):
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        lines: list[str] = []
        for res in soup.select(".result"):
            a = res.select_one(".result__a")
            snip = res.select_one(".result__snippet")
            title = _clean(a.get_text(" ", strip=True) if a else "")
            href = str(a.get("href") or "") if a else ""
            snippet = _clean(snip.get_text(" ", strip=True) if snip else "")
            if not snippet or any(b in href.lower() for b in ("linkedin.com", "indeed.", "jobup.ch", "jobs.ch", "glassdoor.")):
                continue
            lines.append(f"- {title}: {snippet}")
            if len(lines) >= 4:
                break
        if lines:
            return "Web search snippets:\n" + "\n".join(lines)[:900]
    except Exception:
        return None
    return None


async def research_company(
    client: httpx.AsyncClient,
    *,
    company_name: str,
    company_url: str | None = None,
    language_hint: str = "en",
) -> CompanyResearch:
    """Best-effort, SSRF-safe lookup across Wikipedia, Wikidata/official site, and web snippets."""
    name = _clean(company_name)
    if not name:
        return CompanyResearch()

    target_url = company_url
    wiki_task = _fetch_wikipedia_summary(client, name, language_hint=language_hint)
    ddg_task = _fetch_ddg_snippets(client, name)
    site_discovery_task = (
        asyncio.sleep(0, result=target_url)
        if target_url
        else _discover_wikidata_website(client, name)
    )

    wiki_res, ddg_res, resolved_url = await asyncio.gather(
        wiki_task, ddg_task, site_discovery_task
    )

    site_final_url: str | None = resolved_url
    site_res: str | None = None
    if resolved_url:
        site_final_url, site_res = await _fetch_official_site_summary(client, resolved_url)

    sources_used: list[str] = []
    sections: list[str] = []
    if wiki_res:
        sources_used.append("wikipedia")
        sections.append(wiki_res)
    if site_res:
        sources_used.append("official_website")
        sections.append(site_res)
    if ddg_res:
        sources_used.append("web_search")
        sections.append(ddg_res)

    return CompanyResearch(
        company_name=name,
        official_url=site_final_url,
        sources_used=sources_used,
        summary_text="\n\n".join(sections)[:2800],
    )
