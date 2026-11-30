"""Direct SA results scrape must not treat a redirect stub as success.

Nov-2026: ``tab4racing.com/results/*`` began 301-ing to tab.co.za and answers
a ~68-character stub. The sweep's only guard was ``len(r.text) > 200`` on the
raw HTML, so the stub passed, the sweep logged ``Direct SA fetch OK ... (68
chars)`` and returned a page with no results in it — every later source in the
list went untried, and the dividend lookup downstream found nothing.
"""
import asyncio
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from core_agent.skills.result_tracker import ResultTracker

_STUB = (
    "<html><head><title>Redirecting</title></head>"
    "<body>This page has moved. <a href='https://tab.co.za/'>Continue</a></body></html>"
)

_REAL = (
    "<html><body><h1>Kenilworth Results</h1>"
    + "".join(
        f"<tr><td>Race {i}</td><td>Horse Number {i}</td><td>1st</td>"
        f"<td>Won by {i} lengths</td></tr>"
        for i in range(1, 40)
    )
    + "</body></html>"
)


class _Resp:
    def __init__(self, status_code, text, url):
        self.status_code = status_code
        self.text = text
        self.url = url


class _Client:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    async def get(self, url, headers=None, allow_redirects=True):
        self.calls.append(url)
        return self.mapping[url]


@pytest.fixture()
def urls():
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    return {
        "tab4racing": f"https://www.tab4racing.com/results/{yesterday}",
        "tab": f"https://www.tab.co.za/tabs/horse/all/{yesterday}/XCP",
    }


def test_stub_page_is_rejected():
    assert ResultTracker._results_page_usable(_STUB) is False
    assert ResultTracker._results_page_usable("") is False
    assert ResultTracker._results_page_usable("<html></html>") is False


def test_challenge_page_is_rejected():
    challenge = (
        "<html><body><h1>Attention Required! | Cloudflare</h1>"
        "<p>" + ("Please wait while we check your browser. " * 40) + "</p>"
        "</body></html>"
    )
    assert ResultTracker._results_page_usable(challenge) is False


def test_real_results_page_is_accepted():
    assert ResultTracker._results_page_usable(_REAL) is True


def test_scrape_skips_a_stub_and_uses_the_next_source(urls):
    client = _Client({
        urls["tab4racing"]: _Resp(200, _STUB, "https://tab.co.za/"),
        urls["tab"]: _Resp(200, _REAL, urls["tab"]),
    })
    with patch("core_agent.core.http_client.get_async_client",
               return_value=client):
        out = asyncio.run(
            ResultTracker()._scrape_sa_results_direct("kenilworth", 2))

    assert out, "a usable later source must be returned"
    assert "Kenilworth Results" in out
    assert client.calls[:2] == [urls["tab4racing"], urls["tab"]]


def test_scrape_skips_a_non_200_without_aborting(urls):
    client = _Client({
        urls["tab4racing"]: _Resp(301, "", "https://tab.co.za/"),
        urls["tab"]: _Resp(200, _REAL, urls["tab"]),
    })
    with patch("core_agent.core.http_client.get_async_client",
               return_value=client):
        out = asyncio.run(
            ResultTracker()._scrape_sa_results_direct("kenilworth", 2))

    assert out and "Kenilworth Results" in out


def test_scrape_returns_none_when_every_source_is_a_stub(urls):
    client = _Client({
        urls["tab4racing"]: _Resp(200, _STUB, "https://tab.co.za/"),
        urls["tab"]: _Resp(200, _STUB, "https://tab.co.za/"),
    })
    with patch("core_agent.core.http_client.get_async_client",
               return_value=client):
        out = asyncio.run(
            ResultTracker()._scrape_sa_results_direct("kenilworth", 2))

    assert out is None
