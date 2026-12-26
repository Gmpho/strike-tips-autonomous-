"""Regression tests for real football data source fallbacks (no mock data).

Covers the December 2026 incident where Modal/cloud egress was blocked (403)
by both Betway ZA and Betway Global, leaving the HUD with zero fixtures.
"""

from __future__ import annotations

import base64
import time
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
        seen_headers: list[dict[str, str]] = []

        async def fake_get(url: str, *, params=None, headers=None):
            if url.endswith("/api/fetch-football-feed"):
                self.assertIn("u", params or {})
                self.assertNotIn("url", params or {})
                seen.append(dict(params or {}))
                seen_headers.append(dict(headers or {}))
                # Cloudflare WAF 1010 blocks Python's default httpx UA.
                self.assertIn("Mozilla/5.0", (headers or {}).get("User-Agent", ""))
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

    def test_espn_scheduled_event_has_no_fake_score_and_live_uses_real_phase(self) -> None:
        sched = sources._espn_event_to_synth(
            _espn_event("s1", "Chelsea", "Aston Villa")
        )
        self.assertIsNotNone(sched)
        self.assertIsNone(sched["gameStateTimeScore"]["score"])
        self.assertIsNone(sched["gameStateTimeScore"]["state"])

        first_half = _espn_event(
            "l1",
            "Arsenal",
            "Liverpool",
            status_name="STATUS_IN_PROGRESS",
            status_state="in",
        )
        first_half["competitions"][0]["status"]["period"] = 1
        mapped_live = sources._espn_event_to_synth(first_half)
        self.assertEqual(mapped_live["gameStateTimeScore"]["state"], "1st half")
        self.assertEqual(mapped_live["gameStateTimeScore"]["score"], ["0", "0"])

        ht = _espn_event(
            "l2",
            "Arsenal",
            "Liverpool",
            status_name="STATUS_HALFTIME",
            status_state="in",
        )
        ht["competitions"][0]["status"]["period"] = 1
        mapped_ht = sources._espn_event_to_synth(ht)
        self.assertEqual(mapped_ht["gameStateTimeScore"]["state"], "halftime")

    def test_live_minute_uses_feed_match_clock_not_wall_clock(self) -> None:
        """Betway ZA's 'seconds' clock carries the match minute (e.g. 52')."""
        event = {
            "eventId": "72221532",
            "expectedStartEpoch": int(time.time()) - 68 * 60,
            "isLive": True,
            "gameStateTimeScore": {
                "state": "2nd half",
                "time": 52,
                "timePeriod": "seconds",
            },
        }
        self.assertEqual(sources._minute_from_state(event), 52)

    def test_second_half_fallback_discounts_halftime_break(self) -> None:
        event = {
            "eventId": "72221532",
            "expectedStartEpoch": int(time.time()) - 68 * 60,
            "isLive": True,
            "gameStateTimeScore": {"state": "2nd half"},
        }
        minute = sources._minute_from_state(event)
        self.assertGreaterEqual(minute, 52)
        self.assertLessEqual(minute, 54)

    def test_espn_live_clock_is_preserved_in_synth_state(self) -> None:
        ev = _espn_event(
            "401878732",
            "Newcastle United",
            "Manchester City",
            status_name="STATUS_IN_PROGRESS",
            status_state="in",
        )
        status = ev["competitions"][0]["status"]
        status["period"] = 2
        status["displayClock"] = "51'"
        synth = sources._espn_event_to_synth(ev)
        self.assertIsNotNone(synth)
        gs = synth["gameStateTimeScore"]
        self.assertEqual(gs["state"], "2nd half")
        self.assertEqual(gs["time"], 51)
        self.assertEqual(gs["timePeriod"], "minutes")
        self.assertEqual(sources._minute_from_state(synth), 51)

    def test_espn_result_returns_none_for_missing_stats(self) -> None:
        ev = _espn_event(
            "r1",
            "Chelsea",
            "Aston Villa",
            status_name="STATUS_FULL_TIME",
            status_state="post",
        )
        ev["competitions"][0]["competitors"][0]["score"] = "2"
        ev["competitions"][0]["competitors"][1]["score"] = "1"
        row = sources._espn_event_to_result(ev, FootballLeague.EPL)
        self.assertIsNotNone(row)
        self.assertEqual(row["score"], "2–1")
        self.assertIsNone(row["yellowCards"])
        self.assertIsNone(row["possession"])
        self.assertIsNone(row["shots"])
        self.assertIsNone(row["onTarget"])
        self.assertIsNone(row["corners"])

    def test_normalize_match_center_computes_real_h2h_totals(self) -> None:
        summary = {
            "header": {"id": "123", "competitions": [{"competitors": []}]},
            "boxscore": {"teams": []},
            "rosters": [],
            "keyEvents": [],
            "seasonseries": [
                {
                    "summary": "Premier League",
                    "events": [
                        {
                            "date": "2026-09-01T15:00:00Z",
                            "competitions": [
                                {
                                    "competitors": [
                                        {"homeAway": "home", "team": {"displayName": "Chelsea"}, "score": "2"},
                                        {"homeAway": "away", "team": {"displayName": "Arsenal"}, "score": "1"},
                                    ]
                                }
                            ],
                        },
                        {
                            "date": "2026-03-01T15:00:00Z",
                            "competitions": [
                                {
                                    "competitors": [
                                        {"homeAway": "home", "team": {"displayName": "Arsenal"}, "score": "1"},
                                        {"homeAway": "away", "team": {"displayName": "Chelsea"}, "score": "1"},
                                    ]
                                }
                            ],
                        },
                    ],
                }
            ],
            "gameInfo": {},
        }
        mc = sources._normalize_match_center(summary, FootballLeague.EPL, "Chelsea", "Arsenal")
        self.assertEqual(mc["h2h"]["homeWins"], 1)
        self.assertEqual(mc["h2h"]["draws"], 1)
        self.assertEqual(mc["h2h"]["awayWins"], 0)
        self.assertEqual(mc["h2h"]["avgGoals"], 2.5)
        self.assertEqual(mc["h2h"]["bttsPct"], 100)

    def test_compute_streak_tracks_active_and_unbeaten_runs(self) -> None:
        win_run = sources._compute_streak(["L", "D", "W", "W", "W"])
        self.assertEqual(win_run["type"], "W")
        self.assertEqual(win_run["count"], 3)
        self.assertEqual(win_run["unbeatenCount"], 4)
        self.assertEqual(win_run["label"], "W3")

        loss_run = sources._compute_streak(["W", "D", "L", "L"])
        self.assertEqual(loss_run["type"], "L")
        self.assertEqual(loss_run["count"], 2)
        self.assertEqual(loss_run["unbeatenCount"], 0)
        self.assertEqual(loss_run["label"], "L2")

        empty = sources._compute_streak([])
        self.assertIsNone(empty["type"])
        self.assertIsNone(empty["label"])

    def test_parse_team_schedule_and_extract_h2h(self) -> None:
        def _sched_ev(eid: str, iso: str, home: str, hid: str, away: str, aid: str, hs: str, as_: str, state: str = "post") -> dict:
            return {
                "id": eid,
                "date": iso,
                "league": {"abbreviation": "EPL"},
                "competitions": [
                    {
                        "status": {"type": {"state": state, "name": "STATUS_FULL_TIME" if state == "post" else "STATUS_SCHEDULED"}},
                        "competitors": [
                            {"homeAway": "home", "id": hid, "team": {"id": hid, "displayName": home}, "score": {"value": hs}},
                            {"homeAway": "away", "id": aid, "team": {"id": aid, "displayName": away}, "score": {"value": as_}},
                        ],
                    }
                ],
            }

        home_events = [
            _sched_ev("1", "2026-10-01T15:00:00Z", "Arsenal", "359", "Chelsea", "363", "2", "1"),
            _sched_ev("2", "2026-10-15T15:00:00Z", "Liverpool", "364", "Arsenal", "359", "1", "1"),
            _sched_ev("3", "2026-12-28T15:00:00Z", "Arsenal", "359", "Everton", "368", "0", "0", state="pre"),
        ]
        away_events = [
            _sched_ev("1", "2026-10-01T15:00:00Z", "Arsenal", "359", "Chelsea", "363", "2", "1"),
            _sched_ev("4", "2026-04-01T15:00:00Z", "Chelsea", "363", "Arsenal", "359", "0", "0"),
        ]

        arsenal = sources._parse_team_schedule_events(home_events, "359", "Arsenal", "Premier League")
        chelsea = sources._parse_team_schedule_events(away_events, "363", "Chelsea", "Premier League")

        self.assertEqual(len(arsenal), 2)
        self.assertEqual([m["result"] for m in arsenal], ["W", "D"])
        self.assertEqual(sources._compute_streak([m["result"] for m in arsenal])["unbeatenCount"], 2)

        h2h = sources._extract_h2h_from_schedules(arsenal, chelsea, "Arsenal", "Chelsea")
        self.assertEqual(len(h2h["recent"]), 2)
        self.assertEqual(h2h["homeWins"], 1)
        self.assertEqual(h2h["draws"], 1)
        self.assertEqual(h2h["awayWins"], 0)
        self.assertEqual(h2h["avgGoals"], 1.5)
        self.assertEqual(h2h["bttsPct"], 50)

    def test_resolve_standings_row_matches_aliases_and_fuzzy_names(self) -> None:
        standings = {
            "paris saint germain": {"gamesPlayed": 16, "pointsFor": 36, "pointsAgainst": 14, "abbreviation": "PSG"},
            "internazionale": {"gamesPlayed": 16, "pointsFor": 34, "pointsAgainst": 12, "abbreviation": "INT"},
            "mamelodi sundowns": {"gamesPlayed": 12, "pointsFor": 24, "pointsAgainst": 6, "abbreviation": "SUN"},
        }
        self.assertEqual(sources._resolve_standings_row(standings, "PSG")["abbreviation"], "PSG")
        self.assertEqual(sources._resolve_standings_row(standings, "Inter")["abbreviation"], "INT")
        self.assertEqual(sources._resolve_standings_row(standings, "Inter Milan")["abbreviation"], "INT")
        self.assertEqual(sources._resolve_standings_row(standings, "Sundowns")["abbreviation"], "SUN")
        self.assertIsNone(sources._resolve_standings_row(standings, "Unknown FC"))

    def test_compute_league_avg_per_team_uses_real_table_with_bounds(self) -> None:
        # Too few games falls back to baseline 1.32.
        self.assertEqual(
            sources._compute_league_avg_per_team({"a": {"gamesPlayed": 4, "pointsFor": 10}}),
            1.32,
        )
        # Valid table computes GF / played.
        table = {
            "a": {"gamesPlayed": 10, "pointsFor": 20},
            "b": {"gamesPlayed": 10, "pointsFor": 10},
        }
        self.assertAlmostEqual(sources._compute_league_avg_per_team(table), 1.5, places=4)
        # Clamped at [0.95, 1.85].
        high = {"a": {"gamesPlayed": 10, "pointsFor": 50}}
        low = {"a": {"gamesPlayed": 10, "pointsFor": 2}}
        self.assertEqual(sources._compute_league_avg_per_team(high), 1.85)
        self.assertEqual(sources._compute_league_avg_per_team(low), 0.95)

    def test_compute_strengths_with_meta_shrinkage_and_quality(self) -> None:
        standings = {
            "strong fc": {"gamesPlayed": 2, "pointsFor": 8, "pointsAgainst": 0},
            "average fc": {"gamesPlayed": 16, "pointsFor": 24, "pointsAgainst": 24},
        }
        h_str, a_str, meta = sources._compute_strengths_with_meta(
            standings, "Strong FC", "Average FC", FootballLeague.EPL
        )
        self.assertEqual(meta["strengthQuality"], "matched_both")
        self.assertIsNone(meta["qualityNote"])
        # Small sample (2 games) with 0 GA must stay shrunk well above the raw 0.0 / clamp floor.
        self.assertGreater(h_str.defense, 0.7)
        self.assertLessEqual(h_str.attack, 1.65)
        self.assertEqual(meta["homePlayed"], 2)
        self.assertEqual(meta["awayPlayed"], 16)

        _, _, partial_meta = sources._compute_strengths_with_meta(
            standings, "Strong FC", "Missing Club", FootballLeague.EPL
        )
        self.assertEqual(partial_meta["strengthQuality"], "partial")
        self.assertIn("Missing Club", partial_meta["qualityNote"])

        _, _, unmatched_meta = sources._compute_strengths_with_meta(
            standings, "Ghost A", "Ghost B", FootballLeague.UCL
        )
        self.assertEqual(unmatched_meta["strengthQuality"], "unmatched")

    def test_event_to_fixture_payload_flags_outliers_and_zeroes_kelly(self) -> None:
        event = {
            "eventId": 999,
            "homeTeam": "Unlisted Home",
            "awayTeam": "Unlisted Away",
            "expectedStartEpoch": 1797883200,
            "isFinished": False,
        }
        # Give huge bookmaker price so raw edge is large and unmatched.
        payload = sources._event_to_fixture_payload(
            event,
            FootballLeague.UCL,
            {"home": 4.5, "draw": 3.4, "away": 1.8},
            {},
            source="espn",
            bookmaker="Market",
        )
        self.assertIn("modelMeta", payload)
        self.assertIn("modelMarkets", payload)
        self.assertEqual(payload["modelMeta"]["strengthQuality"], "unmatched")
        self.assertTrue(payload["modelMeta"]["outlierFlag"])
        self.assertEqual(payload["bestEdge"]["kelly_fraction"], 0.0)
        self.assertTrue(payload["bestEdge"]["outlier_flag"])

        # Even when both clubs match, an extreme >=18% edge zeroes Kelly.
        standings = {
            "alpha fc": {"gamesPlayed": 16, "pointsFor": 24, "pointsAgainst": 24},
            "beta fc": {"gamesPlayed": 16, "pointsFor": 24, "pointsAgainst": 24},
        }
        matched_event = {
            "eventId": 1000,
            "homeTeam": "Alpha FC",
            "awayTeam": "Beta FC",
            "expectedStartEpoch": 1797883200,
            "isFinished": False,
        }
        extreme_payload = sources._event_to_fixture_payload(
            matched_event,
            FootballLeague.EPL,
            {"home": 6.0, "draw": 3.4, "away": 1.8},
            standings,
            source="betway_global",
            bookmaker="Market",
        )
        self.assertEqual(extreme_payload["modelMeta"]["strengthQuality"], "matched_both")
        self.assertTrue(extreme_payload["modelMeta"]["outlierFlag"])
        self.assertGreaterEqual(extreme_payload["bestEdge"]["edge_pct"], 18.0)
        self.assertEqual(extreme_payload["bestEdge"]["kelly_fraction"], 0.0)

    def test_derived_markets_probability_invariants(self) -> None:
        from core_agent.skills.football.models import TeamStrength
        from core_agent.skills.football.poisson import derived_markets, expected_goals, score_matrix

        lam_h, lam_a = expected_goals(
            TeamStrength(attack=1.25, defense=0.9),
            TeamStrength(attack=0.95, defense=1.15),
            league_avg_goals=2.7,
            home_advantage=1.15,
        )
        matrix = score_matrix(lam_h, lam_a, rho=-0.05)
        dm = derived_markets(matrix, lam_h, lam_a, top_scores_limit=6)

        dc = dm["doubleChance"]
        self.assertAlmostEqual(dc["1X"]["prob"] + dc["X2"]["prob"] + dc["12"]["prob"], 2.0, places=2)

        dnb = dm["drawNoBet"]
        self.assertAlmostEqual(dnb["home"]["prob"] + dnb["away"]["prob"], 1.0, places=2)

        gl = dm["goalLines"]
        self.assertAlmostEqual(gl["over15"]["prob"] + gl["under15"]["prob"], 1.0, places=2)
        self.assertAlmostEqual(gl["over35"]["prob"] + gl["under35"]["prob"], 1.0, places=2)

        gr = dm["goalRanges"]
        self.assertAlmostEqual(
            gr["0-1"]["prob"] + gr["2-3"]["prob"] + gr["4-5"]["prob"] + gr["6+"]["prob"],
            1.0,
            places=2,
        )

        fg = dm["firstGoal"]
        self.assertAlmostEqual(
            fg["home"]["prob"] + fg["away"]["prob"] + fg["noGoal"]["prob"],
            1.0,
            places=2,
        )

        hc = dm["handicaps"]
        self.assertAlmostEqual(hc["homeMinus15"]["prob"] + hc["awayPlus15"]["prob"], 1.0, places=2)

        eg = dm["exactGoals"]
        self.assertAlmostEqual(sum(v["prob"] for v in eg.values()), 1.0, places=2)

        wt = dm["whichTeamToScore"]
        self.assertAlmostEqual(sum(v["prob"] for v in wt.values()), 1.0, places=2)

        lg = dm["lastGoal"]
        self.assertAlmostEqual(sum(v["prob"] for v in lg.values()), 1.0, places=2)

        eh = dm["euroHandicaps"]
        self.assertAlmostEqual(sum(v["prob"] for v in eh["home0_1"].values()), 1.0, places=2)
        self.assertAlmostEqual(sum(v["prob"] for v in eh["home1_0"].values()), 1.0, places=2)

        self.assertAlmostEqual(sum(v["prob"] for v in dm["bttsAndResult"].values()), 1.0, places=2)
        self.assertAlmostEqual(sum(v["prob"] for v in dm["resultAndTotal25"].values()), 1.0, places=2)
        self.assertEqual(len(dm["correctScores"]), 6)

    def test_classify_market_category_covers_all_ten_categories(self) -> None:
        cases = [
            ("Anytime Goalscorer", "player_specials", "market_only"),
            ("Player 1+ Assists", "player_specials", "market_only"),
            ("Total Bookings", "bookings", "market_only"),
            ("1st Half - Booking 1X2", "bookings", "market_only"),
            ("Corner 1X2", "corners", "market_only"),
            ("1st Half - Corners - 1X2", "corners", "market_only"),
            ("Half Time / Full Time", "halves", "market_only"),
            ("Handicap - 3 Way", "handicaps", "dixon_coles"),
            ("1X2 & Both Teams To Score", "combos", "dixon_coles"),
            ("Correct Score", "scores", "dixon_coles"),
            ("Aston Villa To Keep A Clean Sheet", "teams", "dixon_coles"),
            ("Exact Goals", "goals", "dixon_coles"),
            ("Win/Draw/Win", "winner", "dixon_coles"),
        ]
        for title, expected_cat, expected_support in cases:
            cat, tags, support = sources._classify_market_category(title)
            self.assertEqual(cat, expected_cat, f"title={title}")
            self.assertEqual(support, expected_support, f"title={title}")
            self.assertIn(expected_cat, tags)

        # Cross-tagged markets appear under both relevant tabs.
        _, booking_tags, _ = sources._classify_market_category("1st Half - Booking 1X2")
        self.assertIn("halves", booking_tags)
        _, combo_tags, _ = sources._classify_market_category("1X2 & Both Teams To Score")
        self.assertIn("goals", combo_tags)

    def test_normalize_global_market_catalog_groups_and_counts(self) -> None:
        raw = [
            {
                "Id": 1,
                "Title": "Total Bookings",
                "MarketCName": "total-bookings",
                "Handicap": 4.5,
                "Outcomes": [
                    {"BetName": "Over (4.5)", "OddsDecimal": 1.79, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Under (4.5)", "OddsDecimal": 1.78, "IsActive": True, "IsDisplay": True},
                ],
            },
            {
                "Id": 2,
                "Title": "Corner 1X2",
                "MarketCName": "corner-1x2",
                "Outcomes": [
                    {"BetName": "Home", "OddsDecimal": 1.73, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Draw", "OddsDecimal": 8.2, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Away", "OddsDecimal": 2.49, "IsActive": True, "IsDisplay": True},
                ],
            },
        ]
        catalog = sources._normalize_global_market_catalog(raw)
        self.assertEqual(len(catalog), 2)
        self.assertEqual(catalog[0]["category"], "bookings")
        self.assertEqual(catalog[0]["modelSupport"], "market_only")
        self.assertAlmostEqual(catalog[0]["outcomes"][0]["impliedProb"], round(1 / 1.79, 4), places=4)
        counts = sources._summarize_market_counts(catalog)
        self.assertEqual(counts["bookings"], 1)
        self.assertEqual(counts["corners"], 1)

    def test_market_probabilities_covers_extended_value_markets(self) -> None:
        from core_agent.skills.football.models import FootballMarket, TeamStrength
        from core_agent.skills.football.poisson import expected_goals, market_probabilities, score_matrix

        lam_h, lam_a = expected_goals(
            TeamStrength(attack=1.20, defense=0.95),
            TeamStrength(attack=1.00, defense=1.10),
            league_avg_goals=2.7,
            home_advantage=1.15,
        )
        probs = market_probabilities(score_matrix(lam_h, lam_a, rho=-0.05))
        self.assertAlmostEqual(
            probs[FootballMarket.DC_1X] + probs[FootballMarket.DC_X2] + probs[FootballMarket.DC_12],
            2.0,
            places=2,
        )
        self.assertAlmostEqual(
            probs[FootballMarket.DNB_HOME] + probs[FootballMarket.DNB_AWAY],
            1.0,
            places=3,
        )
        self.assertAlmostEqual(
            probs[FootballMarket.OVER_15] + probs[FootballMarket.UNDER_15],
            1.0,
            places=3,
        )
        self.assertAlmostEqual(
            probs[FootballMarket.OVER_35] + probs[FootballMarket.UNDER_35],
            1.0,
            places=3,
        )
        self.assertIn(FootballMarket.HOME_CS, probs)
        self.assertIn(FootballMarket.AWAY_CS, probs)
        combo_btts_sum = sum(
            probs[m]
            for m in (
                FootballMarket.HOME_BTTS_Y,
                FootballMarket.HOME_BTTS_N,
                FootballMarket.DRAW_BTTS_Y,
                FootballMarket.DRAW_BTTS_N,
                FootballMarket.AWAY_BTTS_Y,
                FootballMarket.AWAY_BTTS_N,
            )
        )
        self.assertAlmostEqual(combo_btts_sum, 1.0, places=3)
        combo_ou25_sum = sum(
            probs[m]
            for m in (
                FootballMarket.HOME_O25,
                FootballMarket.HOME_U25,
                FootballMarket.DRAW_O25,
                FootballMarket.DRAW_U25,
                FootballMarket.AWAY_O25,
                FootballMarket.AWAY_U25,
            )
        )
        self.assertAlmostEqual(combo_ou25_sum, 1.0, places=3)

    def test_parse_global_prices_extracts_extended_markets_and_skips_bookings_or_halves(self) -> None:
        markets = [
            {
                "MarketCName": "double-chance",
                "Title": "Double Chance",
                "Outcomes": [
                    {"BetName": "Aston Villa/Draw", "OddsDecimal": 1.32, "IsActive": True, "IsDisplay": True},
                    {"BetName": "12", "OddsDecimal": 1.29, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Draw/Leeds Utd", "OddsDecimal": 1.72, "IsActive": True, "IsDisplay": True},
                ],
            },
            {
                "MarketCName": "draw-no-bet",
                "Title": "Draw No Bet",
                "Outcomes": [
                    {"BetName": "Aston Villa", "OddsDecimal": 1.52, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Leeds Utd", "OddsDecimal": 2.45, "IsActive": True, "IsDisplay": True},
                ],
            },
            {
                "MarketCName": "total-goals",
                "Title": "Total Goals",
                "Handicap": 1.5,
                "Outcomes": [
                    {"BetName": "Over (1.5)", "OddsDecimal": 1.24, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Under (1.5)", "OddsDecimal": 3.85, "IsActive": True, "IsDisplay": True},
                ],
            },
            {
                "MarketCName": "total-bookings",
                "Title": "Total Bookings",
                "Handicap": 3.5,
                "Outcomes": [
                    {"BetName": "Over (3.5)", "OddsDecimal": 1.55, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Under (3.5)", "OddsDecimal": 2.25, "IsActive": True, "IsDisplay": True},
                ],
            },
            {
                "MarketCName": "clean-sheet",
                "Title": "Aston Villa To Keep A Clean Sheet",
                "Outcomes": [
                    {"BetName": "Yes", "OddsDecimal": 2.95, "IsActive": True, "IsDisplay": True},
                    {"BetName": "No", "OddsDecimal": 1.38, "IsActive": True, "IsDisplay": True},
                ],
            },
            {
                "MarketCName": "1x2-and-both-teams-to-score",
                "Title": "1X2 & Both Teams To Score",
                "Outcomes": [
                    {"BetName": "Aston Villa & Yes", "OddsDecimal": 3.90, "IsActive": True, "IsDisplay": True},
                    {"BetName": "Draw & No", "OddsDecimal": 12.0, "IsActive": True, "IsDisplay": True},
                ],
            },
        ]
        prices = sources._parse_global_prices(markets, home_name="Aston Villa", away_name="Leeds Utd")
        self.assertEqual(prices["dc_1x"], 1.32)
        self.assertEqual(prices["dc_12"], 1.29)
        self.assertEqual(prices["dc_x2"], 1.72)
        self.assertEqual(prices["dnb_home"], 1.52)
        self.assertEqual(prices["dnb_away"], 2.45)
        self.assertEqual(prices["over15"], 1.24)
        self.assertEqual(prices["under15"], 3.85)
        self.assertEqual(prices["cs_home"], 2.95)
        self.assertEqual(prices["btts_1_y"], 3.90)
        self.assertEqual(prices["btts_x_n"], 12.0)
        # Total Bookings 3.5 must not pollute full-time goals Over/Under 3.5!
        self.assertNotIn("over35", prices)
        self.assertNotIn("under35", prices)


if __name__ == "__main__":
    unittest.main()
