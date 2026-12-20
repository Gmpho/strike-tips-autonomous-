"""Unit tests for Formbook-ported query simplification and RSS search fallbacks."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from core_agent.skills import search_service as ss


_SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Search Results</title>
    <item>
      <title>Kenilworth &lt;b&gt;Going&lt;/b&gt; Update</title>
      <link>https://www.tab4racing.com/news/kenilworth-going</link>
      <description>&lt;p&gt;Good to soft ahead of Saturday's card.&lt;/p&gt;</description>
    </item>
    <item>
      <title>Blocked Social Link</title>
      <link>https://www.facebook.com/racing-group/post/123</link>
      <description>Should be skipped by _blocked.</description>
    </item>
    <item>
      <title>Raceform Preview</title>
      <link>https://www.raceform.co.za/preview-123</link>
      <description>Top tips and jockey bookings.</description>
    </item>
  </channel>
</rss>"""


def test_simplify_search_query_strips_noise_and_caps_tokens():
    noisy = (
        "Please check the latest odds for Kenilworth's Race 4 "
        "(https://example.com/card) on 2026-12-19 tomorrow in December "
        "trainer jockey going form results tips extra1 extra2"
    )
    out = ss.simplify_search_query(noisy)
    tokens = out.split()
    assert len(tokens) <= 7
    assert "please" not in tokens
    assert "december" not in tokens
    assert "2026-12-19" not in out
    assert "http" not in out
    assert "kenilworth" in tokens
    assert "odds" in tokens


def test_parse_rss_items_filters_blocked_and_strips_html():
    items = ss.parse_rss_items(_SAMPLE_RSS, limit=5)
    assert len(items) == 2
    assert items[0]["title"] == "Kenilworth Going Update"
    assert items[0]["snippet"] == "Good to soft ahead of Saturday's card."
    assert items[0]["url"] == "https://www.tab4racing.com/news/kenilworth-going"
    assert items[1]["url"] == "https://www.raceform.co.za/preview-123"


def test_parse_rss_items_handles_invalid_xml():
    assert ss.parse_rss_items("<rss><broken", limit=3) == []
    assert ss.parse_rss_items("", limit=3) == []


def test_rss_search_falls_back_from_bing_to_google_news():
    bing_empty = MagicMock(status_code=200, text="<rss><channel></channel></rss>")
    gnews_hit = MagicMock(status_code=200, text=_SAMPLE_RSS)
    client = MagicMock()
    client.get = AsyncMock(side_effect=[bing_empty, gnews_hit])

    with patch.object(ss, "get_async_client", return_value=client):
        items, provider = asyncio.run(ss._rss_search("Kenilworth going today", limit=2))

    assert provider == "google_news_rss"
    assert len(items) == 2
    assert client.get.call_count == 2
    assert "bing.com/search?format=rss" in client.get.call_args_list[0].args[0]
    assert "news.google.com/rss/search" in client.get.call_args_list[1].args[0]
