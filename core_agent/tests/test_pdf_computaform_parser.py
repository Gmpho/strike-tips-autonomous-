"""Tests for SA & UK Computaform PDF parsing, date lookahead, and /api/racing/pdf-enrichment."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from core_agent.skills.parsers.pdf_harvester import PDFHarvester
from core_agent.skills.parsers import tab_content


# ── SA Computaform realistic fixture (modeled on Kenilworth / Fairview PDFs) ──

_SA_FIXTURE_TEXT = """\
HOLLYWOODBETS KENILWORTH WEDNESDAY 16 DECEMBER
16 DECEMBER 2026
WESTERN CAPE TOP JOCKEYS BY WINS
1 AUGUST 2026 TO 8 DECEMBER 2026. STATISTICS SA HORSERACING DATABASE COPYRIGHT 4RACING©.
NAME
RIDES
WINS
WIN%
2ND
3RD
4TH
1ST 3%
R1 WIN
STAKES
1
C Zackey
124
22
17.74%
13
24
15
47.58%
-36.30
R3 034 612

HOLLYWOODBETS KENILWORTH TOP JOCKEYS BY WINS
1 AUGUST 2026 TO 8 DECEMBER 2026. STATISTICS SA HORSERACING DATABASE COPYRIGHT 4RACING©.
NAME
RIDES
WINS
WIN%
2ND
3RD
4TH
1ST 3%
R1 WIN
STAKES
1
R Fourie
119
26
21.85%
18
24
15
57.14%
-21.90
R3 358 838

HOLLYWOODBETS KENILWORTH WHO’S HOT - TOP JOCKEYS BY 1ST3% LAST 28 DAYS
STATISTICS SA HORSERACING DATABASE COPYRIGHT 4RACING©.
NAME
RIDES
WINS
WIN%
DLW
2ND
3RD
4TH
1ST 3%
R1 WIN
STAKES
1
A Domeyer
24
8
33.33%
1
4
3
2
62.50%
5.40
R812 500

HOLLYWOODBETS KENILWORTH TOP TRAINERS BY STAKES
1 AUGUST 2026 TO 8 DECEMBER 2026. STATISTICS SA HORSERACING DATABASE COPYRIGHT 4RACING©.
NAME
RUNS
WINS
WIN%
2ND
3RD
4TH
1ST 3%
R1 WIN
STAKES
1
J S Snaith
180
31
17.22%
22
19
14
40.00%
-18.50
R4 120 000

1
13:07 - R125,000 CAPE MAIDEN PLATE 1200m TURF
HORSE NET WGT
1 - 6 RED WEB 60.0
X
Should contest finish
2/1
2 - 3 THE UNITED SKY 60.0
Going well
5/1
3 - 1 VALLEY WING 57.5
First run
12/1
COMPUTAFORM RATINGS

1
DC: SP (up to 1299m)
Class Average: 71.20s
No L3
Name
R-1-2-3 F3%
Earnings
Ave Earn
ACs Wgt
Draw Trainer & Win%
Jockey & Win%
HMR CMR
Form Comment
Fcst
1
321 q RED WEB
3-0-1-1 67%
R25,000
R8,333 3Bg
60
6
J S Snaith 17.2%
R Fourie 21.8%
--
72
Should contest finish
2-1
2
452 THE UNITED SKY
4-0-1-0 25%
R18,000
R4,500 3Bc
60
3
C Bass 13.6%
A Domeyer 31.8%
--
68
Going well
5-1
3
VALLEY WING
0-0-0-0 0%
R0
R0 3Bf
57.5
1
V H Marshall 12.5%
C Zackey 17.7%
--
--
First run
12-1
FAST FORM
CFORM RATINGS
CF SPEED RATINGS
TOP % 1ST 3 THIS DC
TOP % 1ST 3 AT TRACK
BEST VS AVE THIS DC
BEST WEIGHTED
1\t Red Web\x08
34
2\t The United Sky\x08
44
1 \tRed Web \x08
67
1 \tRed Web \x08
67
2 \t The United Sky \x08
-0.42
1\t Red Web\x08
72
2\t The United Sky\x08
30
1\t Red Web\x08
39
2\t The United Sky\x08
25
 \t
 
1 \t Red Web \x08
-0.55
2\t The United Sky\x08
68
3\t Valley Wing\x08
10
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
 \t
 
TIPSTER Brendan Gaillard: 1 Red Web; 2 The United Sky; 3 Valley Wing
Pick 3 1 Leg 1 / Double 1 Leg 1 / Bipot Leg 1
WINS/RUNS FROM DRAW: 1 - 10/65 (15.4%); 2 - 7/65 (10.8%); 3 - 11/65 (16.9%)
PREVIEW: RED WEB looks the one to beat.

1 RED WEB
3 B g Querari - Web Of Love
J+T: 403-95-72-47-37
Shoes
CF Rate Headgear
Jockey
KGs
MR
Draw
A
34
t
R Fourie
60
72
6
Sp Rate
RR
39
72
28 Days Since Last Race - No Win

2 THE UNITED SKY
3 B c Vercingetorix - Sky Storm
J+T: 88-14-12-9-7
Shoes
CF Rate Headgear
Jockey
KGs
MR
Draw
A
30
C Domeyer
60
68
3
Sp Rate
RR
44
68
14 Days Since Last Race - No Win

3 VALLEY WING
3 B f Gimmethegreenlight - Valley
J+T: 19-2-1-2-1
Shoes
CF Rate Headgear
Jockey
KGs
MR
Draw
A
0
C Zackey
57.5
0
Sp Rate
RR
X
0
FIRST RUN - BRED BY: Varsfontein Stud

COLLATERAL FORMLINES
Horse
Date
Crse     G
Race/Cls
Dist SH
MR
Jockey
Wgt/Adj Dr/Rn
OB
SP 800  Lth
400  Lth
Fin    Lth
Winner or *2nd Wgt
W/Time 400F Wgt&wfaThen Wgt&wfaNow Fin/Lth
RED WEB
14Nov26 KEN
G
MdnG
1200 A
R Fourie
60
4-12
5/2
2/1
3
1.5
2
0.8
2
0.50
*Coastal Star 60
71.40 23.1
60
0.0
60
0.0
1
0.00
THE UNITED SKY
14Nov26 KEN
G
MdnG
1200 A
A Domeyer
60
7-12
6/1
5/1
5
2.4
4
1.9
3
1.25
Coastal Star 60
71.40 23.4
60
0.0
60
0.0
2
0.75
END COLLATERAL FORMLINES RACE 1 HOLLYWOODBETS KENILWORTH

1
DC: SP (up to 1299m)
FAST FORM
CFORM RATINGS
CF SPEED RATINGS
TOP % 1ST 3 THIS DC
TOP % 1ST 3 AT TRACK
BEST VS AVE THIS DC
BEST WEIGHTED
1 Se Agabor
54
6 Royalsecuritybaby
60
TIPSTER Germaine Maharaj: 13 Trick; 7 Alpine Ridge
WINS/RUNS FROM DRAW: 1 - 12/121 (9.9%)
COMPUTAFORM IS PACKED WITH INFO TO HELP YOU WIN – HERE’S HOW TO READ IT
5 LONDON CALL
"""


# ── UK Computaform OnLine realistic fixture (modeled on Wolverhampton PDF) ──

_UK_FIXTURE_TEXT = """\
®Computaform
OnLine UK
SA’S PREMIER HORSERACING FORM GUIDE
WOLVERHAMPTON
MONDAY
14 DECEMBER 2026
RACES: 1 - 9 -
RACECOURSE: Left-handed, very tight Tapeta all-weather track of 1m. DRAW: Little effect.
1
WIN • PLACE • SWINGER • EXACTA • TRIFECTA • QUARTET
AW
1400m
Left-Hand Turn
AWC FINALS DAY FILLIES’ HANDICAP
(3 years and older)
Course Record:
Class E
Flat
No
Top 3 Computer Ratings
1
HANDLE WITH CARE
6
ZIGGY’S QUEEN
2
MOONLIGHT MIRAGE
18:30
Gross Stake: R164 613  1st: R87 586
TIPSTER:
2 MOONLIGHT MIRAGE • 3 EAZY ON THE EYE • 1 HANDLE WITH CARE
1
HANDLE WITH CARE
M BOTTI 345-62(18.0%)-77
4 B f Advertise - Victors Lady (IRE) Society Rock (IRE)
Foaled: 21 Mar 2022 Bred by Paul Hunt
Sh
Hd/g
SR
Jockey
Wght
HR
Drw
*B
76 M Ghiani 769-126(16.4%)-148
61.5
74
5
Mr Paul Hunt - Black, yellow cross of lorraine.
2
MOONLIGHT MIRAGE
D LOUGHNANE 352-35(9.9%)-60
3 B f Acclamation - Concessions Muhaarar
Foaled: 04 Feb 2023 Bred by Victorious Racing Limited
Sh
Hd/g
SR
Jockey
Wght
HR
Drw

81 Laura Pearson 106-11(10.4%)-17
61.5
74
4
Mr Alan Dodson - Purple, white seams.
DOWN IN CLASS: MOOSTAR
BETTING: 5-2 MOONLIGHT MIRAGE; 5-1 HANDLE WITH CARE; 12-1 AND BETTER OTHERS.
RUNNERS COMMENTS:
1
HANDLE WITH CARE  7-1 (9-12) Chased winner until over 1f out, weakened inside final furlong, 9th of 11
2
MOONLIGHT MIRAGE  33-1 (9-9) Slowly away, held up towards rear, kept on inside final furlong, 4th of 10
 END RUNNERS (2) RACE 1 — WOLVERHAMPTON 14 DECEMBER 2026 — REF: 4556910 — 1400M —
"""


def test_sa_computaform_enrichment_parses_all_sections(tmp_path):
    harvester = PDFHarvester(cache_dir=str(tmp_path))
    parsed = harvester.enrich_from_raw_text(
        _SA_FIXTURE_TEXT, track="kenilworth", intelligence_type="Computaform SA"
    )
    # Feed through full SA table + enrichment path
    runners = [
        {"race_number": 1, "horse_number": 1, "draw": 6, "name": "RED WEB"},
        {"race_number": 1, "horse_number": 2, "draw": 3, "name": "THE UNITED SKY"},
        {"race_number": 1, "horse_number": 3, "draw": 1, "name": "VALLEY WING"},
    ]
    payload = {
        "source": "Computaform SA",
        "track": "kenilworth",
        "date": "2026-12-16",
        "races": {1: {}},
        "runners": runners,
        "raw_text": _SA_FIXTURE_TEXT,
    }
    enriched = harvester._apply_enrichment(
        payload, _SA_FIXTURE_TEXT, "kenilworth", "Computaform SA"
    )

    assert parsed["source"] == "Computaform SA"
    r1 = enriched["races"][1]
    # Legend page ("Se Agabor", "Germaine Maharaj") must NOT overwrite Race 1
    assert r1["top_cform"] == ["Red Web", "The United Sky", "Valley Wing"]
    assert [x["rating"] for x in r1["cform_ratings"]] == [34, 30, 10]
    assert r1["top_speed_horse"] == "The United Sky"
    assert [x["rating"] for x in r1["cf_speed_ratings"]] == [44, 39]
    assert r1["top_1st3_this_dc"] == [
        {"horse_number": 1, "name": "Red Web", "pct": 67},
        {"horse_number": 2, "name": "The United Sky", "pct": 25},
    ]
    assert r1["top_1st3_at_track"] == [{"horse_number": 1, "name": "Red Web", "pct": 67}]
    assert r1["best_vs_ave_this_dc"][0] == {
        "horse_number": 2,
        "name": "The United Sky",
        "value": -0.42,
    }
    assert r1["best_weighted"] == [
        {"horse_number": 1, "name": "Red Web", "rating": 72},
        {"horse_number": 2, "name": "The United Sky", "rating": 68},
    ]
    assert r1["tipster"] == "Brendan Gaillard: 1 Red Web; 2 The United Sky; 3 Valley Wing"
    assert r1["draw_bias"].startswith("1 - 10/65 (15.4%)")
    assert len(r1["wins_runs_from_draw"]) == 3
    assert r1["wins_runs_from_draw"][0] == {
        "draw": 1,
        "wins": 10,
        "runs": 65,
        "win_pct": 15.4,
    }
    assert len(r1["collateral_formlines"]) == 2
    assert r1["collateral_formlines"][0]["horse"] == "RED WEB"
    assert r1["collateral_formlines"][0]["winner"] == "*Coastal Star 60"

    # Per-runner stats
    by_name = {r["name"]: r for r in enriched["runners"]}
    assert by_name["RED WEB"]["cf_rating"] == 34
    assert by_name["RED WEB"]["speed_rating"] == 39
    assert by_name["RED WEB"]["jt_stat"] == "403-95-72-47-37"
    assert by_name["RED WEB"]["jockey_win_pct"] == pytest.approx(21.8)
    assert by_name["RED WEB"]["trainer_win_pct"] == pytest.approx(17.2)
    assert by_name["VALLEY WING"]["speed_rating"] is None  # 'X' first run

    # Meeting stats prefer track-specific table over WESTERN CAPE
    ms = enriched["meeting_stats"]
    assert ms["top_jockeys"][0]["name"] == "R Fourie"
    assert ms["top_jockeys"][0]["runs"] == 119
    assert ms["whos_hot"][0]["name"] == "A Domeyer"
    assert ms["whos_hot"][0]["dlw"] == 1
    assert ms["whos_hot"][0]["first3_pct"] == pytest.approx(62.5)
    assert ms["top_trainers"][0]["name"] == "J S Snaith"
    assert ms["top_trainers"][0]["stakes"] == "R4 120 000"


def test_sa_enrichment_on_cached_fairview_snapshot(tmp_path):
    cache_path = os.path.join("data", "pdf_cache", "fairview_computaform_sa_2026-10-06.json")
    if not os.path.exists(cache_path):
        pytest.skip("fairview_computaform_sa_2026-10-06.json not present")
    with open(cache_path) as f:
        cached = json.load(f)

    harvester = PDFHarvester(cache_dir=str(tmp_path))
    enriched = harvester._apply_enrichment(
        cached, cached["raw_text"], "fairview", "Computaform SA"
    )
    r1 = enriched["races"][1] if 1 in enriched["races"] else enriched["races"]["1"]
    assert r1["top_cform"] == ["Flying Skitt", "Uncut Gem", "Rustige Kracht"]
    assert r1["top_speed_horse"] == "Norma Delphine"
    assert "Trevor Reid" in (r1.get("tipster") or "")
    assert len(r1.get("collateral_formlines") or []) == 2
    assert len(enriched["meeting_stats"]["top_jockeys"]) == 10
    assert len(enriched["meeting_stats"]["whos_hot"]) == 10
    assert len(enriched["meeting_stats"]["top_trainers"]) == 10
    assert enriched["runners"][0]["jt_stat"] == "6-0-1-0-0"
    assert enriched["runners"][0]["speed_rating"] == 15
    assert enriched["runners"][0]["cf_rating"] == 23


def test_uk_computaform_online_parses_all_fields(tmp_path):
    harvester = PDFHarvester(cache_dir=str(tmp_path))
    assert "Computaform UK" in PDFHarvester.INTELLIGENCE_URLS
    assert harvester._is_uk_computaform(_UK_FIXTURE_TEXT)

    parsed = harvester.enrich_from_raw_text(
        _UK_FIXTURE_TEXT, track="wolverhampton", intelligence_type="Computaform UK"
    )
    assert parsed["source"] == "Computaform UK"
    r1 = parsed["races"][1]
    assert r1["top_cform"] == [
        "HANDLE WITH CARE",
        "ZIGGY’S QUEEN",
        "MOONLIGHT MIRAGE",
    ]
    assert r1["top_speed_horse"] == "MOONLIGHT MIRAGE"  # SR 81 > 76
    assert r1["tipster"] == "2 MOONLIGHT MIRAGE • 3 EAZY ON THE EYE • 1 HANDLE WITH CARE"
    assert r1["down_in_class"] == "MOOSTAR"
    assert "5-2 MOONLIGHT MIRAGE" in r1["betting"]

    by_name = {r["name"]: r for r in parsed["runners"]}
    hwc = by_name["HANDLE WITH CARE"]
    assert hwc["speed_rating"] == 76
    assert hwc["hr"] == 74
    assert hwc["draw"] == 5
    assert hwc["trainer"] == "M BOTTI"
    assert hwc["trainer_win_pct"] == pytest.approx(18.0)
    assert hwc["trainer_stats"] == "345-62(18.0%)-77"
    assert hwc["jockey"] == "M Ghiani"
    assert hwc["jockey_win_pct"] == pytest.approx(16.4)
    assert hwc["jockey_stats"] == "769-126(16.4%)-148"
    assert hwc["pdf_comment"].startswith("7-1 (9-12) Chased winner")


@pytest.mark.asyncio
async def test_tab_content_sa_3day_lookahead_vs_uk_today_only(monkeypatch):
    base = tab_content.sast_today()
    d0 = base.isoformat().replace("-", ".")
    d2 = (base + timedelta(days=2)).isoformat().replace("-", ".")
    d4 = (base + timedelta(days=4)).isoformat().replace("-", ".")

    class _Resp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class _Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            return _Resp(
                {
                    "data": {
                        "ComputaformSA": [
                            {"name": f"KENILWORTH@{d2}.pdf", "path": "https://cdn/ken.pdf"},
                            {"name": f"VAAL@{d4}.pdf", "path": "https://cdn/vaal4.pdf"},
                        ],
                        "ComputaformUK": [
                            {"name": f"WOLVERHAMPTON(UK)@{d0}.pdf", "path": "https://cdn/wolv0.pdf"},
                            {"name": f"KEMPTON(UK)@{d2}.pdf", "path": "https://cdn/kemp2.pdf"},
                        ],
                    }
                }
            )

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    manifest = await tab_content.fetch_manifest()
    comp = manifest["computaform"]
    meetings = {(e["meeting"], e["region"], e["date"]) for e in comp}

    # SA accepts today..today+3 (d2 accepted, d4 outside window)
    assert ("kenilworth", "SA", d2) in meetings
    assert ("vaal", "SA", d4) not in meetings
    # UK/IRE/INTL accepts today (d0) only, rejects future d2
    assert ("wolverhampton", "UK", d0) in meetings
    assert ("kempton", "UK", d2) not in meetings


@pytest.mark.asyncio
async def test_harvester_sa_checks_3_days_ahead_while_uk_checks_today_only(
    tmp_path, monkeypatch
):
    base = datetime.now(ZoneInfo("Africa/Johannesburg")).date()
    sa_d2 = (base + timedelta(days=2)).isoformat()

    probed_urls = []

    class _Resp:
        def __init__(self, status_code=404, content=b""):
            self.status_code = status_code
            self.content = content

    class _FakeClient:
        async def get(self, url, allow_redirects=True):
            probed_urls.append(url)
            return _Resp(404, b"")

    import core_agent.core.http_client as hc
    from core_agent.skills.parsers import pdf_discovery

    monkeypatch.setattr(hc, "get_async_client", lambda timeout=15: _FakeClient())

    async def _no_disc(*a, **k):
        return None

    monkeypatch.setattr(pdf_discovery.PDFDiscoveryService, "get_live_pdf_url", _no_disc)
    monkeypatch.setattr(tab_content, "find_computaform_entry", _no_disc)

    harvester = PDFHarvester(cache_dir=str(tmp_path))

    # SA must probe today..today+3 (4 dates)
    await harvester.get_latest_racing_intelligence("kenilworth", "Computaform SA")
    sa_urls = [u for u in probed_urls if "ComputaformSA" in u]
    assert len(sa_urls) == 4
    assert any(sa_d2.replace("-", ".") in u for u in sa_urls)

    # UK must probe today only (2 URL variants for today's date, 0 future dates)
    probed_urls.clear()
    await harvester.get_latest_racing_intelligence("wolverhampton", "Computaform UK")
    uk_urls = [u for u in probed_urls if "ComputaformUK" in u]
    assert len(uk_urls) == 2
    assert all(base.isoformat().replace("-", ".") in u for u in uk_urls)


@pytest.mark.asyncio
async def test_pdf_enrichment_endpoint_cache_hit_and_miss(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from core_agent.routes import racing as racing_routes

    cache_dir = tmp_path / "pdf_cache"
    cache_dir.mkdir(parents=True)
    # Write a pre-upgrade cached JSON (with raw_text, no meeting_stats) to verify auto-upgrade
    cached_payload = {
        "source": "Computaform SA",
        "track": "kenilworth",
        "date": "2026-12-14",
        "meeting_date": "2026-12-16",
        "races": {
            "1": {"time": "13:07", "distance_m": 1200, "surface": "TURF"}
        },
        "runners": [
            {"race_number": 1, "horse_number": 1, "draw": 6, "name": "RED WEB"},
            {"race_number": 1, "horse_number": 2, "draw": 3, "name": "THE UNITED SKY"},
        ],
        "raw_text": _SA_FIXTURE_TEXT,
    }
    (cache_dir / "kenilworth_computaform_sa_2026-12-14.json").write_text(
        json.dumps(cached_payload)
    )

    monkeypatch.setattr(racing_routes, "DATA_DIR", tmp_path)

    res = await racing_routes.get_pdf_enrichment(
        track="Hollywoodbets Kenilworth", race_day="2026-12-16"
    )
    assert res["available"] is True
    assert res["source_pdf"] == "Computaform SA"
    assert res["meeting_date"] == "2026-12-16"
    assert res["races"]["1"]["top_speed_horse"] == "The United Sky"
    assert res["races"]["1"]["top_cform"] == ["Red Web", "The United Sky", "Valley Wing"]
    assert res["races"]["1"]["tipster"].startswith("Brendan Gaillard:")
    assert res["races"]["1"]["draw_bias"].startswith("1 - 10/65 (15.4%)")
    assert len(res["races"]["1"]["collateral_formlines"]) == 2
    assert res["runners"]["1::RED WEB"]["speed_rating"] == 39
    assert res["runners"]["1::RED WEB"]["cf_rating"] == 34
    assert res["runners"]["1::RED WEB"]["jockey_win_pct"] == pytest.approx(21.8)
    assert res["meeting_stats"]["top_jockeys"][0]["name"] == "R Fourie"

    # Missing card -> on-demand harvest returns stub -> {"available": False}
    async def _stub_harvest(self, track, intelligence_type="Computaform SA", specific_date=None, precomputed_url=None):
        return {"source": "stub", "track": track, "date": specific_date}

    monkeypatch.setattr(PDFHarvester, "get_latest_racing_intelligence", _stub_harvest)
    miss_res = await racing_routes.get_pdf_enrichment(
        track="Wolverhampton", race_day="2026-12-14"
    )
    assert miss_res == {"available": False}

    # On-demand UK harvest succeeds when cache misses
    async def _uk_harvest(self, track, intelligence_type="Computaform UK", specific_date=None, precomputed_url=None):
        assert intelligence_type == "Computaform UK"
        return self.enrich_from_raw_text(
            _UK_FIXTURE_TEXT, track=track, intelligence_type=intelligence_type
        )

    monkeypatch.setattr(PDFHarvester, "get_latest_racing_intelligence", _uk_harvest)
    uk_res = await racing_routes.get_pdf_enrichment(
        track="Wolverhampton", race_day="2026-12-14"
    )
    assert uk_res["available"] is True
    assert uk_res["source_pdf"] == "Computaform UK"
    assert uk_res["races"]["1"]["down_in_class"] == "MOOSTAR"
    assert uk_res["runners"]["1::HANDLE WITH CARE"]["speed_rating"] == 76
    assert uk_res["runners"]["1::HANDLE WITH CARE"]["hr"] == 74

    # Validation checks
    with pytest.raises(HTTPException) as exc:
        await racing_routes.get_pdf_enrichment(track="../etc", race_day="2026-12-14")
    assert exc.value.status_code == 400
