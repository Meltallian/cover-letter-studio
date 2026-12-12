from __future__ import annotations

import socket

import httpx
import pytest
import respx

from letter_studio.fetcher import FetchedJob
from letter_studio.researcher import infer_company_target, research_company


def test_infer_company_target_variants():
    # 1. Explicit wins
    name, url = infer_company_target(
        url="https://www.jobup.ch/fr/emplois/detail/123/",
        explicit_company="Swissquote",
        explicit_company_url="https://www.swissquote.com",
    )
    assert name == "Swissquote"
    assert url == "https://www.swissquote.com"

    # 2. ATS slug extraction + aggregator URL excluded from official homepage
    name2, url2 = infer_company_target(
        url="https://jobs.smartrecruiters.com/Nexthink/744000166",
        job_text="Senior Backend Engineer",
    )
    assert name2 == "Nexthink"
    assert url2 is None

    # 3. Direct employer site uses fetched JSON-LD or root homepage
    name3, url3 = infer_company_target(
        url="https://careers.epfl.ch/job/Python-Engineer/123/",
        fetched=FetchedJob(url="https://careers.epfl.ch/job/1", title="Python", company="EPFL", text="..."),
    )
    assert name3 == "EPFL"
    assert url3 == "https://careers.epfl.ch/"

    # 4. Pasted text detection
    name4, url4 = infer_company_target(
        job_text="Backend Engineer @ Sonar\nGeneva, Switzerland\nJava & Python",
    )
    assert name4 == "Sonar"
    assert url4 is None


@pytest.mark.asyncio
async def test_research_company_wikipedia_wikidata_site_and_ddg(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    with respx.mock() as mock:
        mock.get(url__startswith="https://en.wikipedia.org/w/api.php").mock(
            return_value=httpx.Response(
                200,
                json={"query": {"search": [{"title": "Swissquote"}]}},
            )
        )
        mock.get("https://en.wikipedia.org/api/rest_v1/page/summary/Swissquote").mock(
            return_value=httpx.Response(
                200,
                json={"extract": "Swissquote Group Holding Ltd is a Swiss banking group specializing in online financial services in Gland."},
            )
        )
        mock.get(url__startswith="https://www.wikidata.org/w/api.php").mock(
            return_value=httpx.Response(
                200,
                json={"search": [{"id": "Q142437206", "label": "Swissquote"}]},
            )
        )
        mock.get("https://www.wikidata.org/wiki/Special:EntityData/Q142437206.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "entities": {
                        "Q142437206": {
                            "claims": {
                                "P856": [{"mainsnak": {"datavalue": {"value": "https://www.swissquote.com"}}}]
                            }
                        }
                    }
                },
            )
        )
        mock.get("https://www.swissquote.com").mock(
            return_value=httpx.Response(
                200,
                text=(
                    "<html><head><title>Swissquote | Online Trading & Banking</title>"
                    "<meta name='description' content='Swiss leader in online banking and trading platforms.'></head>"
                    "<body><p>Headquartered in Gland, Vaud, we build financial technology platforms.</p></body></html>"
                ),
            )
        )
        mock.post("https://html.duckduckgo.com/html/").mock(
            return_value=httpx.Response(
                200,
                text=(
                    "<div class='result'>"
                    "<a class='result__a' href='https://www.swissquote.com/about'>About Swissquote</a>"
                    "<a class='result__snippet'>Swissquote operates regulated online banking from Gland, Switzerland.</a>"
                    "</div>"
                ),
            )
        )

        async with httpx.AsyncClient() as client:
            res = await research_company(client, company_name="Swissquote", language_hint="en")

    assert res.company_name == "Swissquote"
    assert res.official_url == "https://www.swissquote.com"
    assert set(res.sources_used) == {"wikipedia", "official_website", "web_search"}
    assert "Gland" in res.summary_text


@pytest.mark.asyncio
async def test_research_company_rejects_unrelated_wiki_and_ssrf_url():
    with respx.mock() as mock:
        mock.get(url__startswith="https://en.wikipedia.org/w/api.php").mock(
            return_value=httpx.Response(200, json={"query": {"search": [{"title": "Unrelated Topic"}]}})
        )
        mock.get(url__startswith="https://fr.wikipedia.org/w/api.php").mock(
            return_value=httpx.Response(200, json={"query": {"search": []}})
        )
        mock.post("https://html.duckduckgo.com/html/").mock(return_value=httpx.Response(503))

        async with httpx.AsyncClient() as client:
            res = await research_company(
                client,
                company_name="Acme Micro Lab",
                company_url="http://127.0.0.1:8080/internal",
            )

    assert res.sources_used == []
    assert res.summary_text == ""
