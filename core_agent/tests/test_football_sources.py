"""Regression tests for real football data source fallbacks (no mock data).

Covers the December 2026 incident where Modal/cloud egress was blocked (403)
by both Betway ZA and Betway Global, leaving the HUD with zero fixtures.
"""

from __future__ import annotations

import base64
import unittest
from unittest.mock import patch

import httpx

import core_agent.skills.football.sources as sources
from core_agent.skills.football.models import FootballLeague


def _decode_proxy_u(encoded: str) -> str:
    padded = encoded + "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(padded.encode()).decode()


def _espn_event(
    event_id: str,
    home: str,
    away: str,
    kickoff: str = "2026-12-21T20:00:00Z",
    status_name: str = "STATUS_SCHEDULED",
    status_state: str = "pre",
) -> dict:
    return {
        "id": event_id,
        "date": kickoff,
        "competitions": [
            {
                "status": {"type": {"name": status_name, "state": status_state}},
                "competitors": [
                    {
                        "homeAway": "home",
                        "team": {"displayName": home, "shortDisplayName": home},
                        "score": "0",
                    },
                    {
                        "homeAway": "away",
                        "team": {"displayName": away, "shortDisplayName": away},
                        "score": "0",
                    },
                ],
            }
        ],
    }


class TestFootballSourceFallbacks(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        sources._CACHE.clear()

    def tearDown(self) -> None:
        sources._CACHE.clear()

    async def test_espn_fixture_fallback_when_betway_blocked(self) -> None:
        """Both Betway hosts returning 403 must still yield real ESPN fixtures."""
        scoreboard_calls: list[str] = []

        async def fake_get(client, url, *, params=None):
            if "betwayafrica" in url or "workers.dev" in url:
                raise RuntimeError("403 blocked")
            if "standings" in url:
                return {"children": []}
            if "scoreboard" in url:
                scoreboard_calls.append(str((params or {}).get("dates")))
                return {"events": [_espn_event("401", "Chelsea", "Aston Villa")]}
            raise AssertionError(f"unexpected GET {url}")

        async def fake_post(client, url, payload):
            raise RuntimeError("403 blocked")

        async with httpx.AsyncClient() as client:
            with patch.object(sources, "_get_json", fake_get), patch.object(
                sources, "_post_json", fake_post
            ):
                snap = await sources.fetch_league_snapshot(
                    client, FootballLeague.EPL, include_prices=False
                )

        self.assertEqual(snap["source"], "espn_fixtures")
        self.assertEqual(snap["count"], 1)
        fixture = snap["fixtures"][0]
        self.assertEqual(fixture["home"]["name"], "Chelsea")
        self.assertEqual(fixture["away"]["name"], "Aston Villa")
        self.assertEqual(fixture["status"], "scheduled")
        self.assertEqual(fixture["source"], "espn")
        self.assertIsNone(fixture["markets"]["home"]["current"])
        self.assertGreaterEqual(len(scoreboard_calls), sources._ESPN_FIXTURE_DAYS_AHEAD + 1)

    async def test_global_outrights_are_filtered_and_fall_back_to_espn(self) -> None:
        """Futures/outrights must never render as 'Home vs Away' placeholders."""
        async def fake_post(client, url, payload):
            return {
                "EventSummaries": [
                    {
                        "EventId": 999,
                        "IsOutright": True,
                        "StartTime": "2027-05-22T19:00:38",
                    }
                ]
            }

        async def fake_get(client, url, *, params=None):
            if "betwayafrica" in url or "workers.dev" in url:
                raise RuntimeError("403 blocked")
            if "standings" in url:
                return {"children": []}
            if "scoreboard" in url:
                return {
                    "events": [
                        _espn_event("501", "Borussia Dortmund", "Mainz", "2027-01-08T19:30:00Z")
                    ]
                }
            raise AssertionError(f"unexpected GET {url}")

        async with httpx.AsyncClient() as client:
            with patch.object(sources, "_get_json", fake_get), patch.object(
                sources, "_post_json", fake_post
            ):
                snap = await sources.fetch_league_snapshot(
                    client, FootballLeague.BUNDESLIGA, include_prices=False
                )

        self.assertEqual(snap["source"], "espn_fixtures")
        self.assertEqual(snap["count"], 1)
        for fixture in snap["fixtures"]:
            self.assertNotIn(fixture["home"]["name"], {"", "Home"})
            self.assertNotIn(fixture["away"]["name"], {"", "Away"})
        self.assertEqual(snap["fixtures"][0]["home"]["name"], "Borussia Dortmund")

    async def test_global_prices_parsed_and_outright_event_ids_not_requested(self) -> None:
        requested_event_ids: list[int] = []

        async def fake_post(client, url, payload):
            if "getGroup" in url:
                return {
                    "EventSummaries": [
                        {"EventId": 999, "IsOutright": True},
                        {"EventId": 101, "IsOutright": False},
                    ]
                }
            requested_event_ids.extend(
                payload["EventMarketSets"][0]["EventIds"]
            )
            return {
                "Events": [
                    {
                        "Id": 101,
                        "HomeTeamName": "Chelsea",
                        "AwayTeamName": "Aston Villa",
                        "Milliseconds": 1797883200000,
                        "IsOutright": False,
                    }
                ],
                "Markets": [
                    {
                        "Id": 11,
                        "EventId": 101,
                        "MarketCName": "win-draw-win",
                        "Title": "Win/Draw/Win",
                        "Handicap": 0.0,
                        "Outcomes": [],
                    },
                    {
                        "Id": 12,
                        "EventId": 101,
                        "MarketCName": "both-teams-to-score",
                        "Title": "Both Teams To Score",
                        "Handicap": 0.0,
                        "Outcomes": [],
                    },
                ],
                "Outcomes": [
                    {"Id": 1, "MarketId": 11, "EventId": 101, "BetName": "1", "OddsDecimal": 2.05, "IsActive": True, "IsDisplay": True},
                    {"Id": 2, "MarketId": 11, "EventId": 101, "BetName": "X", "OddsDecimal": 3.6, "IsActive": True, "IsDisplay": True},
                    {"Id": 3, "MarketId": 11, "EventId": 101, "BetName": "2", "OddsDecimal": 3.3, "IsActive": True, "IsDisplay": True},
                    {"Id": 4, "MarketId": 12, "EventId": 101, "BetName": "Yes", "OddsDecimal": 1.475, "IsActive": True, "IsDisplay": True},
                    {"Id": 5, "MarketId": 12, "EventId": 101, "BetName": "No", "OddsDecimal": 2.6, "IsActive": True, "IsDisplay": True},
                ],
                "Scoreboards": [],
            }

        async with httpx.AsyncClient() as client:
            with patch.object(sources, "_post_json", fake_post):
                snap = await sources.fetch_global_league_snapshot(
                    client, FootballLeague.EPL, {}
                )

        self.assertEqual(requested_event_ids, [101])
        self.assertEqual(snap["count"], 1)
        fixture = snap["fixtures"][0]
        self.assertEqual(fixture["markets"]["home"]["current"], 2.05)
        self.assertEqual(fixture["markets"]["draw"]["current"], 3.6)
        self.assertEqual(fixture["markets"]["away"]["current"], 3.3)
        self.assertEqual(fixture["markets"]["bttsYes"]["current"], 1.475)
        self.assertEqual(fixture["markets"]["bttsNo"]["current"], 2.6)

    async def test_global_subset_merges_with_espn_fixtures_and_keeps_odds(self) -> None:
        """Global's featured subset must not shrink the fuller ESPN fixture list.

        Regression: after the Dec-2026 deploy, Global replaced ESPN for five
        leagues and returned 1+24+18+10+10=63 fixtures instead of 156.
        """
        global_events = {
            101: {
                "Id": 101,
                "EventId": 101,
                "HomeTeamName": "Chelsea",
                "AwayTeamName": "Aston Villa",
                "StartTime": "2026-12-21T20:00:00",
                "IsOutright": False,
            },
            102: {
                "Id": 102,
                "EventId": 102,
                "HomeTeamName": "Manchester Utd",
                "AwayTeamName": "Bournemouth",
                "StartTime": "2026-12-26T15:00:00",
                "IsOutright": False,
            },
            103: {
                "Id": 103,
                "EventId": 103,
                "HomeTeamName": "Leeds United",
                "AwayTeamName": "Liverpool",
                "StartTime": "2026-12-26T17:30:00",
                "IsOutright": False,
            },
        }

        async def fake_post(client, url, payload):
            if url.endswith("/getGroup"):
                return {
                    "EventSummaries": [
                        {"EventId": eid, "IsOutright": False}
                        for eid in global_events
                    ]
                }
            ids = payload["EventMarketSets"][0]["EventIds"]
            events = []
            markets = []
            outcomes = []
            for idx, eid in enumerate(ids):
                events.append(global_events[eid])
                market_id = 1000 + eid
                markets.append(
                    {
                        "Id": market_id,
                        "EventId": eid,
                        "MarketCName": "win-draw-win",
                        "Title": "Win/Draw/Win",
                        "Outcomes": [],
                    }
                )
                base_odds = 2.0 + idx
                for outcome_id, name, odds in (
                    (1, "1", base_odds),
                    (2, "X", 3.4),
                    (3, "2", 3.2),
                ):
                    outcomes.append(
                        {
                            "Id": market_id * 10 + outcome_id,
                            "MarketId": market_id,
                            "EventId": eid,
                            "BetName": name,
                            "OddsDecimal": odds,
                            "IsActive": True,
                            "IsDisplay": True,
                        }
                    )
            return {
                "Events": events,
                "Markets": markets,
                "Outcomes": outcomes,
                "Scoreboards": [],
            }

        async def fake_get(client, url, *, params=None):
            if "betwayafrica" in url or "workers.dev" in url:
                raise RuntimeError("403 blocked")
            if "standings" in url:
                return {"children": []}
            if "scoreboard" in url:
                return {
                    "events": [
                        _espn_event("esp-1", "Chelsea", "Aston Villa", "2026-12-21T20:00:00Z"),
                        _espn_event(
                            "esp-2",
                            "Manchester United",
                            "AFC Bournemouth",
                            "2026-12-26T15:00:00Z",
                        ),
                        _espn_event(
                            "esp-3",
                            "Arsenal",
                            "Ipswich Town",
                            "2026-12-27T15:00:00Z",
                        ),
                    ]
                }
            raise AssertionError(f"unexpected GET {url}")

        async with httpx.AsyncClient() as client:
            with patch.object(sources, "_get_json", fake_get), patch.object(
                sources, "_post_json", fake_post
            ):
                snap = await sources.fetch_league_snapshot(
                    client, FootballLeague.EPL, include_prices=False
                )

        self.assertEqual(snap["count"], 4)
        self.assertEqual(snap["source"], "betway_global+espn_fixtures")
        self.assertIn("za_error", snap)
        by_home = {f["home"]["name"]: f for f in snap["fixtures"]}
        self.assertSetEqual(
            set(by_home),
            {"Chelsea", "Manchester United", "Arsenal", "Leeds United"},
        )
        # Overlapping fixtures inherit Global's odds and edges.
        self.assertEqual(by_home["Chelsea"]["markets"]["home"]["current"], 2.0)
        self.assertEqual(by_home["Chelsea"]["source"], "betway_global+espn")
        self.assertEqual(by_home["Manchester United"]["markets"]["home"]["current"], 3.0)
        # Global-only fixture is preserved too.
        self.assertEqual(by_home["Leeds United"]["markets"]["home"]["current"], 4.0)
        self.assertEqual(by_home["Leeds United"]["source"], "betway_global")
        # ESPN-only fixture remains in the schedule, honestly unpriced.
        self.assertIsNone(by_home["Arsenal"]["markets"]["home"]["current"])
        self.assertEqual(by_home["Arsenal"]["source"], "espn")
        # Bookmaker label is neutral (no brand names exposed to the HUD).
        for fixture in snap["fixtures"]:
            self.assertEqual(fixture["bookmaker"], "Market")
            self.assertNotIn("Betway", fixture["bookmaker"])
            self.assertNotIn("ESPN", fixture["bookmaker"])

    async def test_psl_label_and_default_market_do_not_expose_source_brand(self) -> None:
        self.assertEqual(sources.LEAGUE_CONFIG[FootballLeague.PSL]["label"], "Premiership")
        self.assertNotIn(
            "Betway",
            sources.LEAGUE_CONFIG[FootballLeague.PSL]["label"],
        )

    async def test_za_events_without_both_teams_are_skipped(self) -> None:
        async def fake_get(client, url, *, params=None):
            if "standings" in url:
                return {"children": []}
            return [
                {
                    "eventId": 1,
                    "homeTeam": "Home",
                    "awayTeam": "",
                    "expectedStartEpoch": 1797883200,
                    "isFinished": False,
                },
                {
                    "eventId": 2,
                    "homeTeam": "Mamelodi Sundowns",
                    "awayTeam": "Orlando Pirates",
                    "expectedStartEpoch": 1797883200,
                    "isFinished": False,
                },
            ]

        async with httpx.AsyncClient() as client:
            with patch.object(sources, "_get_json", fake_get):
                snap = await sources.fetch_league_snapshot(
                    client, FootballLeague.PSL, include_prices=False
                )

        self.assertEqual(snap["count"], 1)
        self.assertEqual(snap["fixtures"][0]["home"]["name"], "Mamelodi Sundowns")
        self.assertEqual(snap["fixtures"][0]["away"]["name"], "Orlando Pirates")

    def test_ucl_lookahead_covers_january_fixture_window(self) -> None:
        self.assertGreaterEqual(sources._ESPN_UCL_DAYS_AHEAD, 37)
        self.assertGreater(sources._ESPN_UCL_DAYS_AHEAD, sources._ESPN_FIXTURE_DAYS_AHEAD)

    async def test_cf_feed_proxy_sends_opaque_base64_u_not_raw_url(self) -> None:
        """Cloudflare WAF 403s raw URL query params; the Worker expects ``u``."""
        seen: list[dict[str, str]] = []

        async def fake_get(url: str, *, params=None, headers=None):
            if url.endswith("/api/fetch-football-feed"):
                self.assertIn("u", params or {})
                self.assertNotIn("url", params or {})
                seen.append(dict(params or {}))
                decoded = _decode_proxy_u(params["u"])
                self.assertIn("feeds-za2.betwayafrica.com", decoded)
                self.assertIn("/br/_apis/sport/v1/FeedsEvent/Events", decoded)
                self.assertIn("leagueId=premier-league", decoded)
                return httpx.Response(
                    200,
                    json=[{"eventId": 1, "homeTeam": "Chelsea", "awayTeam": "Aston Villa"}],
                    request=httpx.Request("GET", url),
                )
            raise AssertionError(f"unexpected direct call {url}")

        class FakeClient:
            async def get(self, url: str, *, params=None, headers=None):
                return await fake_get(url, params=params, headers=headers)

        result = await sources._get_json(
            FakeClient(),
            "https://feeds-za2.betwayafrica.com/br/_apis/sport/v1/FeedsEvent/Events",
            params={
                "countryCode": "ZA",
                "sportId": "soccer",
                "regionId": "england",
                "leagueId": "premier-league",
                "skip": "0",
                "take": "100",
            },
        )

        self.assertEqual(result[0]["homeTeam"], "Chelsea")
        self.assertEqual(len(seen), 1)

    async def test_espn_fixture_display_includes_date_and_time(self) -> None:
        async def fake_post(client, url, payload):
            raise RuntimeError("Global down")

        async def fake_get(client, url, *, params=None):
            if "betwayafrica" in url or "workers.dev" in url:
                raise RuntimeError("403 blocked")
            if "standings" in url:
                return {"children": []}
            if "scoreboard" in url:
                return {
                    "events": [
                        _espn_event(
                            "777",
                            "Chelsea",
                            "Aston Villa",
                            "2026-12-21T20:00:00Z",
                        )
                    ]
                }
            raise AssertionError(f"unexpected GET {url}")

        async with httpx.AsyncClient() as client:
            with patch.object(sources, "_get_json", fake_get), patch.object(
                sources, "_post_json", fake_post
            ):
                snap = await sources.fetch_league_snapshot(
                    client, FootballLeague.EPL, include_prices=False
                )

        fixture = snap["fixtures"][0]
        self.assertEqual(fixture["kickoff"], "2026-12-21T20:00:00+00:00")
        self.assertEqual(
            fixture["kickoffDisplay"], "Mon 21 Dec 2026 · 20:00 UTC"
        )

    def test_encode_feed_proxy_url_roundtrip(self) -> None:
        target = "https://feeds-za2.betwayafrica.com/br/_apis/sport/v1/FeedsEvent/Events?countryCode=ZA&sportId=soccer"
        encoded = sources._encode_feed_proxy_url(target)
        self.assertNotIn("=", encoded)
        self.assertNotIn("/", encoded)
        self.assertNotIn("+", encoded)
        self.assertEqual(_decode_proxy_u(encoded), target)


if __name__ == "__main__":
    unittest.main()
