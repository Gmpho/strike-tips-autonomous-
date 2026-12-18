"""
Strike Tips - South African Horse Racing Intelligence System
Main orchestrator that ties together all skills
"""

import json
import os
import re
import sys
import argparse
import asyncio
import difflib
import logging
from datetime import datetime, date
from typing import List, Dict, Optional, Any
from dataclasses import asdict

os.environ.setdefault("ENABLE_LOKI", "false")
os.environ.setdefault("ENABLE_PROMETHEUS", "false")


_PENDING_TG_TASKS: List[asyncio.Task] = []

def _fire_async(coro):
    """Fire an async coroutine from sync code, tracking it for await on shutdown."""
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(coro)
        _PENDING_TG_TASKS.append(task)
    except RuntimeError:
        asyncio.run(coro)


def resolve_auto_bet_odds(value_bet: Dict) -> Optional[float]:
    """Return a bettable decimal odd for a value bet, or None if missing/invalid.

    Auto-betting must never assume a price (e.g. defaulting to 2.0): an
    assumed odd corrupts stake sizing, settlement math, and learning stats.
    """
    raw = (
        value_bet.get("odds_decimal")
        or value_bet.get("offered_odds")
        or value_bet.get("bookmaker_odds")
        or value_bet.get("odds")
    )
    if not raw:
        return None
    try:
        odds = float(raw)
    except (TypeError, ValueError):
        return None
    return odds if odds > 1.01 else None


def _is_number_selection(value: object) -> bool:
    """True for cloth-number junk ("1", " 12 ") that sometimes arrives where
    horse names belong (TAB program feeds in numbers mode). No racehorse is
    named that — treat as missing, never display or bet it."""
    return isinstance(value, str) and bool(value.strip()) and value.strip().isdigit()


def _norm_text(s) -> str:
    """Alphanumeric-lowercase normaliser for cross-source name matching."""
    return "".join(c for c in str(s or "").lower() if c.isalnum())


def _norm_horse(s) -> str:
    """Runner-name key that survives case, spacing and apostrophe style.

    Feeds sometimes hand back ``SHE'S CHOSEN`` / ``She’s Chosen`` for the same
    horse, and the value-bet validator compared them case-sensitively: the
    AI's selection was then rejected as "hallucinated" while the name was
    printed in its own runner list (Nov-2026: 20 valid picks dropped in one
    morning scan). Spaces are kept so distinct names cannot collide.
    """
    text = str(s or "")
    for curly in ("\u2019", "\u2018", "\u02bc", "`", "\u00b4"):
        text = text.replace(curly, "'")
    text = "".join(c if (c.isalnum() or c in "' ") else " " for c in text.lower())
    return " ".join(text.split())


def _jurisdiction_for_track(track) -> str:
    """Region code for an exotic play's meeting, in the HUD's vocabulary
    (SA / UK / IRE / INTL / ...). ``region_of`` collapses UK+Ireland into
    "UK_IE", which the HUD filter does not recognise, so split it here.
    """
    t = str(track or "").strip().lower()
    _ire = {
        "punchestown", "leopardstown", "curragh", "fairyhouse", "galway",
        "naas", "tipperary", "clonmel", "dundalk", "wexford", "limerick",
        "listowel", "tramore", "cork", "killarney", "roscommon", "ballinrobe",
        "navan", "down royal", "downpatrick", "bellewstown",
    }
    try:
        from core_agent.skills.league.regions import region_of

        code = str(region_of(str(track or "")) or "OTHER").upper()
    except Exception:
        code = "OTHER"
    if code == "UK_IE":
        return "IRE" if t in _ire else "UK"
    return code


def _bf_form_index(data_dir: str, max_age_secs: int = 6 * 3600) -> Dict[tuple, List[Dict]]:
    """Betfair enriched runners keyed by (norm_course, race_number).

    Reads the monitor's last-good cache (refreshed every cycle, no extra
    fetching). Stale caches (>6h) return {} — analysis degrades to
    unenriched rather than reasoning on old cards. Secondary key: exact
    time match is left to callers; raceNumber is primary.
    """
    import json as _json
    import os as _os
    import time as _time
    from datetime import datetime as _dt

    out: Dict[tuple, List[Dict]] = {}
    try:
        with open(_os.path.join(str(data_dir), "betfair_form_last_good.json")) as f:
            cache = _json.load(f)
        saved = cache.get("saved_at", "")
        try:
            age = _time.time() - _dt.fromisoformat(saved).timestamp()
        except Exception:
            return {}
        if age > max_age_secs:
            return {}
        for ev in (cache.get("events") or {}).values():
            if not isinstance(ev, dict):
                continue
            key = None
            try:
                rn = ev.get("raceNumber")
                if rn is not None:
                    key = (_norm_text(ev.get("course", "")), int(rn))
            except (ValueError, TypeError):
                key = None
            if key is None or not key[0]:
                continue
            out[key] = [r for r in (ev.get("runners") or []) if isinstance(r, dict)]
    except Exception:
        pass
    return out


_BF_PROMPT_FIELDS = (
    "gear", "daysSinceRun", "official_rating", "pedigree", "owner",
    "trainer", "age", "weight", "form", "runner_comments", "verdict",
    "jockey_claim",
)


def _bf_runner_brief(r: Dict) -> str:
    """One compact line of Betfair form for the AI prompt."""
    bits = [str(r.get("name", "?"))]
    mapping = [
        ("gear", "gear"), ("daysSinceRun", "days"), ("official_rating", "OR"),
        ("pedigree", "ped"), ("owner", "own"), ("trainer", "trn"),
        ("age", "age"), ("weight", "wgt"), ("form", "form"),
        ("runner_comments", "comment"), ("verdict", "verdict"),
        ("jockey_claim", "claim"),
    ]
    for field, short in mapping:
        v = r.get(field)
        if v is None or v == "":
            continue
        bits.append(f"{short}:{v}")
    line = " | ".join(str(b) for b in bits)
    return line[:400]


def _snapshot_distances(data_dir: str, today_iso: str) -> Dict[tuple, int]:
    """Real race distances from the last merged market snapshot.

    The Betfair merge stamps exact `distance_m` per event (only when its
    `bf_event_date` is today — stale meetings never leak in). Returns
    {(norm_course, race_number): metres}. Empty on any failure: callers
    treat unknown as unknown.
    """
    import json as _json
    import os as _os

    out: Dict[tuple, int] = {}
    try:
        with open(_os.path.join(str(data_dir), "market_snapshot_latest.json")) as f:
            snap = _json.load(f)
        for ev in (snap.get("events") or {}).values():
            if not isinstance(ev, dict):
                continue
            if str(ev.get("bf_event_date", "") or "")[:10] != today_iso:
                continue
            try:
                rn = int(ev.get("raceNumber", ev.get("race_number", -1)))
                dm = int(ev.get("distance_m", 0))
            except (ValueError, TypeError):
                continue
            if rn > 0 and dm >= 800:
                out[(_norm_text(ev.get("course", "")), rn)] = dm
    except Exception:
        pass
    return out


# Live TAB meeting list, cached briefly. Program codes rotate per meeting
# (Nov-2026: Fairview was "XFA" in the hardcoded map and "XFD" live), so the
# code has to be resolved from the feed, never assumed.
_TAB_PROGRAM_CACHE: Dict[str, Any] = {"programs": [], "at": 0.0}
_TAB_PROGRAM_TTL_SECS = 900


async def _tab_programs(ttl_secs: int = _TAB_PROGRAM_TTL_SECS) -> List[Any]:
    """Live TAB meeting list. Cached: one scan asks for a program per track."""
    import time as _time

    cached = _TAB_PROGRAM_CACHE.get("programs") or []
    age = _time.time() - float(_TAB_PROGRAM_CACHE.get("at") or 0.0)
    if cached and age < ttl_secs:
        return cached
    try:
        from core_agent.skills.parsers.racecard_api import get_programs

        progs = await get_programs()
    except Exception as e:
        logger.debug("TAB program list unavailable: %s", e)
        return cached
    if progs:
        _TAB_PROGRAM_CACHE["programs"] = progs
        _TAB_PROGRAM_CACHE["at"] = _time.time()
    return progs


async def _tab_meeting_date(track: str) -> str:
    """The meeting's own day from TAB's live feed, or "" when unknown.

    A card served by Betway carries no meeting_date, so a meeting published
    early (TAB publishes the NEXT meeting weeks ahead) looked like today's
    card — and every exotic ticket placed for it was dated today. Such a
    ticket can never settle: it looks for a card that never existed and
    expires with no verdict. TAB's feed lists the meetings of the day with
    their own date, so an undated card is dated from there; a track the feed
    does not list is not running today and stays unknown.
    """
    try:
        progs = await _tab_programs()
    except Exception as exc:
        logger.debug("TAB meeting date unavailable for %s: %s", track, exc)
        return ""
    tkey = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", str(track or "").lower())).strip()
    if not tkey:
        return ""
    for p in progs or []:
        name = str(getattr(p, "program_name", "") or "")
        nkey = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", name.lower())).strip()
        nkey = re.sub(r"^tab ", "", nkey)
        if nkey == tkey or nkey.startswith(tkey) or tkey.startswith(nkey):
            return str(getattr(p, "program_date", "") or "")[:10]
    return ""


async def _tab_card_distances(track: str, meeting_date: str) -> Dict[int, int]:
    """Real race distances for one meeting, from TAB's live card.

    Betway's card states no distance, and the merged market snapshot only
    stamps ``distance_m`` when the market name happens to carry one (Nov-2026:
    0 of the snapshot's events had one), so every exotic leg rendered "· —"
    on the board. TAB states the distance for every race of a meeting.

    One plain-JSON call per meeting — no browser slot, no CF challenge. A
    meeting whose program is unknown, whose date does not match the card, or
    whose program has no card yields nothing: a distance from another day is
    never applied, and a race TAB does not state keeps its unknown distance.
    """
    out: Dict[int, int] = {}
    want = str(meeting_date or "")[:10]
    progs = await _tab_programs()
    match = None
    for p in progs or []:
        name = str(getattr(p, "program_name", "") or "")
        venue = str(getattr(p, "venue", "") or "")
        tkey = str(track or "").strip().lower()
        if not (tkey and (tkey in name.lower() or tkey == venue.lower())):
            continue
        if not getattr(p, "has_racecard", False):
            continue
        p_date = str(getattr(p, "program_date", "") or "")[:10]
        if want and p_date and p_date != want:
            continue
        match = p
        break
    if match is None:
        return out
    try:
        from core_agent.skills.parsers.racecard_api import get_racecard

        card = await get_racecard(
            getattr(match, "program_code", ""),
            program_date=getattr(match, "program_date", None),
            program_name=getattr(match, "program_name", None),
        )
    except Exception as e:
        logger.debug("TAB card distances unavailable for %s: %s", track, e)
        return out
    for r in card or []:
        try:
            rn = int(getattr(r, "race_number", 0) or 0)
            dm = int(getattr(r, "distance", 0) or 0)
        except (TypeError, ValueError):
            continue
        if rn > 0 and dm >= 800:
            out[rn] = dm
    return out


def _snapshot_sast_day(snapshot: Dict) -> str:
    """The calendar day (SAST) a market snapshot belongs to.

    The writer stamps UTC; South Africa runs two hours ahead, so a card
    written late at night still belongs to the next SA day. Returns "" when
    the snapshot carries no usable stamp — callers then have no proof of
    which day it is and must fail open.
    """
    import json as _json  # noqa: F401  (kept for symmetry with callers)
    from datetime import datetime as _dt, timedelta as _td

    raw = str((snapshot or {}).get("timestamp") or "")[:19]
    if not raw:
        return ""
    try:
        stamp = _dt.fromisoformat(raw)
    except ValueError:
        return raw[:10]
    try:
        return (stamp + _td(hours=2)).date().isoformat()
    except Exception:
        return ""


def _snapshot_live_odds(data_dir: str, today_iso: str) -> Dict[tuple, Dict[str, float]]:
    """{(norm_course, race_number): {norm_horse: decimal_odds}} for today.

    SA PDF cards carry no prices, so the value prompt used to send ``odds:
    null`` and the model invented a flat 5.0 for the whole field (Nov-2026:
    17 Turffontein "value bets" all at 5.0). The merged market snapshot does
    carry real Betway/Betfair prices — hydrate the card from it before the
    prompt and re-anchor the model's edge afterwards.

    A race is trusted for today when Betfair stamped ``bf_event_date`` with
    today. That stamp is intermittent, and when it is missing the card fell
    back to the model's invented 5.0 for every runner (Nov-2026: the daily
    report showed flat-5.0 fields for whole meetings). The snapshot's own
    write date is the second proof: a snapshot written today, pruned to
    unfinished races, is today's card.
    """
    import json as _json
    import os as _os

    out: Dict[tuple, Dict[str, float]] = {}
    try:
        with open(_os.path.join(str(data_dir), "market_snapshot_latest.json")) as f:
            snap = _json.load(f)
    except Exception:
        return out

    # The writer stamps UTC; SA runs two hours ahead.
    snap_day = _snapshot_sast_day(snap)

    for ev in (snap.get("events") or {}).values():
        if not isinstance(ev, dict):
            continue
        if ev.get("isFinished"):
            continue
        bf_day = str(ev.get("bf_event_date", "") or "")[:10]
        if bf_day:
            if bf_day != today_iso:
                continue
        elif snap_day != today_iso:
            # Stale card with no proof of today — never price today's runners.
            continue
        try:
            rn = int(ev.get("raceNumber", ev.get("race_number", -1)))
        except (ValueError, TypeError):
            continue
        if rn <= 0:
            continue
        course = _norm_text(ev.get("course", ""))
        prices: Dict[str, float] = {}
        for r in ev.get("runners") or []:
            if not isinstance(r, dict) or r.get("non_runner"):
                continue
            name = _norm_text(r.get("name") or r.get("outcomeName") or "")
            try:
                odds = float(r.get("odds"))
            except (ValueError, TypeError):
                continue
            if name and odds > 1.0:
                prices[name] = odds
        if prices:
            out[(course, rn)] = prices
    return out


# Regions whose ONLY reliable card+price source is TAB's own fields sheet.
# Betway lists these meetings but returns "SP" on every runner, so anything
# priced from the live API is unusable for a value edge.
_TAB_PDF_REGIONS = {"USA"}


def _meeting_display_name(name: str) -> str:
    """Proper name for a meeting ("Gulfstream_Park" -> "Gulfstream Park").

    The manifest slug is underscore-joined and tabs/reports printed it raw
    ("Gulfstream_Park — analysis unavailable"), which reads as a database key
    rather than a racecourse.
    """
    txt = str(name or "").replace("_", " ").strip()
    if not txt:
        return ""
    # Title-case the slug ("gulfstream_park" -> "Gulfstream Park") but keep
    # short all-caps tokens (USA, UK, UAE) as they were written.
    return " ".join(
        w if (w.isupper() and len(w) <= 3) else w.capitalize() for w in txt.split()
    )


def _sast_off_already_passed(race_time: str, grace_minutes: int = 10) -> bool:
    """True when a provably-SAST ``HH:MM`` off time has already gone off.

    TAB's fields sheet is a South African product and prints SAST, so this is
    the one place a wall-clock time can be trusted without an epoch. Used to
    keep the late USA window (00:15 SAST) from re-analysing the evening block
    (Gulfstream 19:20-22:50) and flagging "value" on races that have already
    been run — a result nobody can bet. Anything unparseable fails open: a race
    is only dropped when its time proves it is over.
    """
    from datetime import datetime as _dt, timedelta as _td
    from zoneinfo import ZoneInfo

    txt = str(race_time or "").strip()[:5]
    if ":" not in txt:
        return False
    try:
        hh, mm = (int(x) for x in txt.split(":")[:2])
    except (TypeError, ValueError):
        return False
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return False
    now = _dt.now(ZoneInfo("Africa/Johannesburg"))
    off = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    # Resolve to the nearest occurrence of that wall-clock time. A late window
    # (00:15 SAST) looking at a 04:46 off time sees it as *future* (tomorrow's
    # small hours), while Gulfstream's 19:20 block stays provably past.
    if off - now > _td(hours=12):
        off -= _td(days=1)
    elif now - off > _td(hours=12):
        off += _td(days=1)
    return off < now - _td(minutes=grace_minutes)


def _tab_pdf_text_attempts(content: bytes) -> "List[tuple]":
    """Text extracts for a TAB fields PDF, in the order worth trying.

    ``page.get_text()`` returns content-stream order. The US fields sheets draw
    their table column-by-column, so unsorted extraction interleaves rows and
    the parser finds no race header at all — the live Gulfstream sheet yielded
    **0 races** unsorted and **9 races / 40 priced runners** sorted (11 Dec
    2026). Sorted extraction restores reading order; pypdf is a second,
    independent implementation for a sheet PyMuPDF reads badly.

    Returns ``[(label, text), ...]``; an extractor that raises is skipped with
    its error recorded in the label so the caller can log what was tried.
    """
    attempts: List[tuple] = []
    try:
        import fitz  # PyMuPDF, already in the prod image

        with fitz.open(stream=content, filetype="pdf") as doc:
            text = "\n".join(page.get_text("text", sort=True) for page in doc)
        if text.strip():
            attempts.append(("pymupdf(sorted)", text))
        else:
            attempts.append(("pymupdf(sorted): empty", ""))
    except Exception as e:
        attempts.append((f"pymupdf(sorted): {e}", ""))
    try:
        import io

        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        if text.strip():
            attempts.append(("pypdf", text))
        else:
            attempts.append(("pypdf: empty", ""))
    except Exception as e:
        # pypdf is an optional safety net: the prod image ships PyMuPDF, so a
        # missing pypdf costs nothing as long as the primary extractor works.
        attempts.append((f"pypdf: {e}", ""))
    return attempts


def _any_priced_runner(races: List[Any]) -> bool:
    """True when at least one runner on the card carries a real price."""
    for race in races or []:
        for run in getattr(race, "runners", None) or []:
            try:
                if float(getattr(run, "odds_decimal", 0) or 0) > 1.0:
                    return True
            except (TypeError, ValueError):
                continue
    return False


async def _races_from_tab_fields_pdf(
    track: str, today_iso: str
) -> "List[ScrapedRace]":
    """Race shells (and forecast prices) for a meeting from TAB's fields sheet.

    TAB publishes one fields PDF per meeting per day under
    ``FieldsPDF/International`` / ``FieldsPDF/Small``. For a USA meeting that
    sheet is the *only* place a price exists: Betway returns the card with
    ``SP`` on every runner, which leaves the scan with a market it cannot
    price and therefore no edge, no flag and no report line.

    Only whitelisted regions are read (``_TAB_PDF_REGIONS``) — SA/UK/IRE keep
    their existing Betway, AUS and Computaform paths untouched.

    Returns an empty list when the meeting has no sheet today; the caller then
    continues down its normal fallbacks. Never raises.
    """
    from core_agent.skills.parsers.tab_content import fetch_manifest, parse_name

    want = _norm_text(track)
    if not want:
        return []
    try:
        manifest = await fetch_manifest()
    except Exception as e:
        print(f"[TAB-PDF] manifest unavailable for {track}: {e}")
        return []

    wanted_day = str(today_iso).replace("-", ".")
    candidates: List[Dict] = []
    for entries in (manifest or {}).values():
        for e in entries or []:
            if str(e.get("region") or "").upper() not in _TAB_PDF_REGIONS:
                continue
            if _norm_text(e.get("meeting")) != want:
                continue
            if str(e.get("date") or "") and str(e.get("date")) != wanted_day:
                # A card for another day is never today's racing.
                continue
            if not e.get("path"):
                continue
            candidates.append(e)
    if not candidates:
        return []
    # "International" and "Small" carry the same meeting; prefer the first
    # (International) so a race is never read twice.
    candidates.sort(key=lambda e: (str(e.get("tag")) == "Small",))
    entry = candidates[0]

    try:
        import httpx

        async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:
            r = await client.get(
                str(entry["path"]),
                headers={"Referer": "https://www.tab.co.za/"},
            )
        if r.status_code != 200 or not r.content:
            print(f"[TAB-PDF] {track}: download failed ({r.status_code})")
            return []
        content = r.content
    except Exception as e:
        print(f"[TAB-PDF] {track}: download failed: {e}")
        return []

    from core_agent.skills.parsers.tab_fields_pdf import parse_fields_sheet

    parsed_name = parse_name(str(entry["path"]).rsplit("/", 1)[-1], "")
    display = _meeting_display_name(parsed_name.get("meeting") or track)
    jurisdiction = str(entry.get("region") or "").upper()
    # Parse with each extractor until one finds races. Extraction that yields
    # text but no races is the dangerous case (the old code returned [] and the
    # caller silently fell through to an unpriced snapshot), so it is logged
    # with the extractor that produced it.
    races_raw: List[Dict] = []
    tried: List[str] = []
    used = ""
    for label, text in _tab_pdf_text_attempts(content):
        tried.append(label)
        if not text:
            continue
        parsed = parse_fields_sheet(
            text,
            track=display,
            jurisdiction=jurisdiction,
            meeting_date=today_iso,
        )
        if parsed:
            races_raw = parsed
            used = label
            break
    if not races_raw:
        print(
            f"[TAB-PDF] {display}: extraction produced 0 races "
            f"({'; '.join(tried) or 'no extractor available'})"
        )
        return []
    print(
        f"[TAB-PDF] {display}: {used} -> {len(races_raw)} race(s), "
        f"{sum(int(r.get('priced_runners') or 0) for r in races_raw)}/"
        f"{sum(len(r.get('runners') or []) for r in races_raw)} priced"
    )
    # Drop only races the sheet's own SAST clock proves are already over.
    _open = [rr for rr in races_raw if not _sast_off_already_passed(rr.get("race_time"))]
    if len(_open) != len(races_raw):
        print(
            f"[TAB-PDF] {display}: skipped {len(races_raw) - len(_open)} race(s) "
            f"already off (analysing a run race flags value nobody can take)"
        )
    races_raw = _open
    if not races_raw:
        return []

    from core_agent.skills.parsers.tab4racing import ScrapedRace, ScrapedRunner

    out: List[ScrapedRace] = []
    for rr in races_raw:
        runners: List[ScrapedRunner] = []
        for run in rr.get("runners") or []:
            _odds = float(run.get("odds_decimal") or 0.0)
            runners.append(
                ScrapedRunner(
                    horse_name=str(run.get("horse_name") or ""),
                    odds_decimal=_odds,
                    odds_fractional=run.get("odds_fractional"),
                    jockey=run.get("jockey"),
                    trainer=run.get("trainer"),
                    barrier=run.get("draw"),
                    weight=run.get("weight"),
                    form=run.get("form"),
                    age=run.get("age"),
                    sex=run.get("sex"),
                    # TAB's number is the meeting's *forecast* line, never a
                    # bookmaker quote. Provenance travels with the price so the
                    # report can label it "forecast" instead of implying a live
                    # market we do not have.
                    price_source="tab_forecast" if _odds > 1.0 else None,
                )
            )
        out.append(
            ScrapedRace(
                track=display,
                race_number=int(rr.get("race_number") or 0),
                race_time=str(rr.get("race_time") or ""),
                distance=rr.get("distance"),
                # The sheet states the surface (Turf/Dirt) and never the going.
                # Labelling it "Good" would invent a condition we were not
                # given, so the surface is passed through as the condition.
                track_condition=str(rr.get("surface") or "Unknown"),
                runners=runners,
                race_class=rr.get("race_class"),
                prize_money=None,
                bet_types=[],
                jurisdiction=str(rr.get("jurisdiction") or ""),
                meeting_date=today_iso,
            )
        )
    priced = sum(1 for r in out for run in r.runners if run.odds_decimal > 1.0)
    total = sum(len(r.runners) for r in out)
    print(
        f"[TAB-PDF] {display}: {len(out)} race(s), {priced}/{total} runner(s) "
        f"priced from forecast betting"
    )
    return out


def _races_from_market_snapshot(
    data_dir: str, track: str, today_iso: str
) -> "List[ScrapedRace]":
    """Race shells for ``track`` from the monitor's own published card.

    ``scrape_and_analyze_track`` used to source races exclusively from
    Betway's live API, then TAB. When both answer empty (Betway 403 waves;
    TAB dark on an international meeting) a perfectly analysable card sat in
    ``market_snapshot_latest.json`` — the same card the HUD renders — and the
    scan reported nothing. This reads it, but only for the day the snapshot
    itself proves it belongs to (``bf_event_date`` or the write stamp), so a
    stale card can never be analysed as today's racing.

    The return annotation is a string on purpose: ``ScrapedRace`` is imported
    further down this module, and the prod image runs Python 3.10, which
    evaluates annotations eagerly (3.14 defers them, which is why a host run
    hides the NameError).
    """
    import json as _json
    import os as _os

    from core_agent.skills.parsers.tab4racing import _parse_distance_m

    try:
        with open(_os.path.join(str(data_dir), "market_snapshot_latest.json")) as f:
            snap = _json.load(f)
    except Exception:
        return []

    snap_day = _snapshot_sast_day(snap)
    want = _norm_text(track)
    out: List[ScrapedRace] = []
    for ev in (snap.get("events") or {}).values():
        if not isinstance(ev, dict) or ev.get("isFinished"):
            continue
        bf_day = str(ev.get("bf_event_date", "") or "")[:10]
        if bf_day:
            if bf_day != today_iso:
                continue
        elif snap_day != today_iso:
            # No proof this event belongs to today — never analyse it.
            continue
        course_raw = str(ev.get("course") or ev.get("en") or "")
        course = course_raw.split(":")[-1].strip()
        if not course or _norm_text(course) != want:
            continue
        try:
            rn = int(ev.get("raceNumber", ev.get("race_number", 0)) or 0)
        except (TypeError, ValueError):
            continue
        if rn <= 0:
            continue
        runners: List[ScrapedRunner] = []
        for r in ev.get("runners") or []:
            if not isinstance(r, dict) or r.get("non_runner"):
                continue
            name = r.get("outcomeName") or r.get("name") or ""
            if not name:
                continue
            try:
                odds = float(r.get("odds"))
            except (TypeError, ValueError):
                odds = 0.0
            # An unpriced runner stays unpriced. This used to be rewritten to
            # 5.0, which turned "no market" into "every horse is a 20% chance"
            # and produced 22 identical 5.0 "value bets" (two at +30% edge) on
            # tonight's USA card (11 Dec 2026). 0.0 is the honest encoding: no
            # price, no edge, no flag.
            if odds <= 1.0:
                odds = 0.0
            _src = r.get("price_source") or ev.get("price_source")
            if odds <= 1.0:
                _src = None
            try:
                draw = int(r.get("draw") or 0)
            except (TypeError, ValueError):
                draw = 0
            runners.append(
                ScrapedRunner(
                    horse_name=str(name),
                    odds_decimal=odds,
                    jockey=r.get("jockeyName") or r.get("jockey") or None,
                    trainer=r.get("trainerName") or r.get("trainer") or None,
                    barrier=draw,
                    form=r.get("form") or None,
                    price_source=str(_src) if _src else None,
                )
            )
        if len(runners) < 2:
            continue
        off = ev.get("bf_off_time") or ev.get("t") or ev.get("st") or "00:00"
        out.append(
            ScrapedRace(
                track=course,
                race_number=rn,
                race_time=str(off).strip()[:5],
                distance=_parse_distance_m(ev.get("distance_m"), ev.get("name")),
                track_condition=str(ev.get("track_condition") or "Good"),
                runners=runners,
                jurisdiction=str(
                    ev.get("region")
                    or ev.get("jurisdiction")
                    or _jurisdiction_for_track(course)
                    or "SA"
                ),
                meeting_date=today_iso,
            )
        )
    out.sort(key=lambda r: (r.race_time or "", r.race_number))
    return out


def _live_odds_for(prices: Dict[str, float], horse: Any) -> Optional[float]:
    """Resolve one runner's live price from a normalised price map."""
    import difflib as _difflib

    key = _norm_text(horse)
    if not key:
        return None
    if key in prices:
        return prices[key]
    close = _difflib.get_close_matches(key, list(prices), n=1, cutoff=0.72)
    return prices[close[0]] if close else None


def _apply_live_odds(value_bets: List[Dict], prices: Dict[str, float]) -> List[Dict]:
    """Re-anchor AI value bets on the live market price.

    The model is asked for an estimated win probability; the price must come
    from the market, never from the model. Recomputed edge uses the model's
    probability estimate and the real decimal odds, so a hallucinated 5.0 can
    no longer manufacture a 7% edge. A selection with no live price is dropped
    — an unpriceable runner is not a value bet.
    """
    if not prices:
        return []
    out: List[Dict] = []
    for vb in value_bets or []:
        if not isinstance(vb, dict):
            continue
        horse = vb.get("horse") or vb.get("name") or vb.get("horse_name") or ""
        live = _live_odds_for(prices, horse)
        if not live:
            print(f"[ODDS] Dropped '{horse}': no live price on today's snapshot")
            continue
        try:
            ai_odds = float(vb.get("odds_decimal") or vb.get("odds") or 0)
        except (ValueError, TypeError):
            ai_odds = 0.0
        try:
            est = vb.get("estimated_probability")
            est = float(est) if est is not None else None
        except (ValueError, TypeError):
            est = None
        if est is None and ai_odds > 1.0:
            # Recover the model's implied estimate from its own edge/odds so
            # the re-anchor changes only the price, not the reasoning.
            try:
                edge = float(vb.get("edge_percent") or vb.get("edge") or 0)
            except (ValueError, TypeError):
                edge = 0.0
            if 0 < edge < 1:
                edge *= 100
            est = (1.0 / ai_odds) + (edge / 100.0)
        if est is None:
            est = 1.0 / live
        est = min(max(float(est), 0.0), 0.95)
        vb = dict(vb)
        vb["horse"] = horse
        vb["odds_decimal"] = live
        vb["odds"] = live
        vb["estimated_probability"] = round(est, 4)
        vb["implied_probability"] = round(1.0 / live, 4)
        vb["edge_percent"] = round((est - (1.0 / live)) * 100.0, 2)
        vb["odds_source"] = "market"
        out.append(vb)
    return out


def _snapshot_non_runners(data_dir, today_iso: str) -> set:
    """{(norm_course, race_number, norm_horse)} scratched per today's merged
    snapshot (Betway nonRunner flag + Betfair REMOVED, carried through the
    merge). Settlement auto-VOIDs these (stake back) instead of scoring a
    scratched horse WON/LOST. Empty on any failure: unknown stays unknown.
    """
    import json as _json
    import os as _os

    out: set = set()
    try:
        with open(_os.path.join(str(data_dir), "market_snapshot_latest.json")) as f:
            snap = _json.load(f)
        for ev in (snap.get("events") or {}).values():
            if not isinstance(ev, dict):
                continue
            if str(ev.get("bf_event_date", "") or "")[:10] != today_iso:
                continue
            try:
                rn = int(ev.get("raceNumber", ev.get("race_number", -1)))
            except (ValueError, TypeError):
                continue
            if rn <= 0:
                continue
            course = _norm_text(ev.get("course", ""))
            for r in ev.get("runners") or []:
                if not isinstance(r, dict):
                    continue
                if r.get("non_runner") or str(r.get("odds", "")) == "NR":
                    hn = _norm_text(r.get("name") or r.get("outcomeName") or "")
                    if hn:
                        out.add((course, rn, hn))
    except Exception:
        pass
    # Plus the monitor's Betfair cache: a horse scratched after the last
    # snapshot save still VOIDs — but only from today's card (a stale
    # cache's NRs must never void today's runners).
    try:
        import time as _time
        from datetime import datetime as _dt
        with open(_os.path.join(str(data_dir), "betfair_form_last_good.json")) as f:
            _bfc = _json.load(f)
        try:
            _age = _time.time() - _dt.fromisoformat(
                str(_bfc.get("saved_at", ""))).timestamp()
        except Exception:
            _age = 10 ** 9
        if _age <= 6 * 3600:
            for _ev in (_bfc.get("events") or {}).values():
                if not isinstance(_ev, dict):
                    continue
                if str(_ev.get("eventDate", "") or "")[:10] != today_iso:
                    continue
                try:
                    _rn = int(_ev.get("raceNumber", -1))
                except (ValueError, TypeError):
                    continue
                if _rn <= 0:
                    continue
                _course = _norm_text(_ev.get("course", ""))
                for _r in _ev.get("runners") or []:
                    if isinstance(_r, dict) and _r.get("non_runner"):
                        _hn = _norm_text(_r.get("name") or "")
                        if _hn:
                            out.add((_course, _rn, _hn))
    except Exception:
        pass
    return out


def _slim_race_for_prompt(r, track: str) -> dict:
    """Minimal race card for LLM value prompts (see prompt-diet note at call site).

    An unpriced runner is sent as ``"odds": null`` — never as a number. The
    model cannot compute an edge without a price, and a fabricated one (the old
    flat 5.0) is how a "20% chance" market appeared on a card no book had
    priced.
    """
    _slim_runners = []
    for _sr in (r.runners or [])[:14]:
        if isinstance(_sr, dict):
            _nm = _sr.get("horse_name") or _sr.get("name")
            _od = _sr.get("odds_decimal") or _sr.get("odds")
            _fm = _sr.get("form") or _sr.get("last_5_runs")
            _jk = _sr.get("jockey")
            _tr = _sr.get("trainer")
            _src = _sr.get("price_source")
        else:
            _nm = getattr(_sr, "horse_name", None)
            _od = getattr(_sr, "odds_decimal", None)
            _fm = getattr(_sr, "form", None) or getattr(_sr, "last_5_runs", None)
            _jk = getattr(_sr, "jockey", None)
            _tr = getattr(_sr, "trainer", None)
            _src = getattr(_sr, "price_source", None)
        try:
            _od = float(_od) if _od is not None else 0.0
        except (TypeError, ValueError):
            _od = 0.0
        _slim_runners.append({
            "horse": _nm,
            "odds": _od if _od > 1.0 else None,
            "price": _src if _od > 1.0 else "none",
            "form": _fm,
            "jockey": _jk,
            "trainer": _tr,
        })
    return {
        "track": getattr(r, "track", track),
        "race_number": getattr(r, "race_number", 0),
        "distance": getattr(r, "distance", None),
        "condition": getattr(r, "track_condition", None),
        "runners": _slim_runners,
    }


# TAB prints pool ranges in two notations: the Daily Tipping Sheet writes
# "Bipot (1-6)" / "PA (2-8)", while the Computaform "Best Bets & Perms"
# page writes "BIPOT (RACES 1 - 6)" / "P/A (RACES 2 - 8)".
# (pool label, leg count, code prefix)
_TIPS_POOL_RES = (
    (r"\bBIPOT\s*\((?:\s*RACES\s*)?(\d+)\s*-\s*(\d+)\)", 6, "BI1"),
    (r"\bP\s*/?\s*A\s*\((?:\s*RACES\s*)?(\d+)\s*-\s*(\d+)\)", 7, "PA"),
    (r"PICK\s*6\s*\((?:\s*RACES\s*)?(\d+)\s*-\s*(\d+)\)", 6, "P6"),
    (r"PICK\s*3\s*\((?:\s*RACES\s*)?(\d+)\s*-\s*(\d+)\)", 3, "P3"),
    (r"JACKPOT\s*1?\s*\((?:\s*RACES\s*)?(\d+)\s*-\s*(\d+)\)", 4, "JP1"),
    (r"JACKPOT\s*2\s*\((?:\s*RACES\s*)?(\d+)\s*-\s*(\d+)\)", 4, "JP2"),
)


def _tips_meeting_section(raw_text: str, track: str) -> str:
    """Raw text of one meeting's section in the TAB sheet (pools + picks)."""
    if not raw_text or not track:
        return ""
    lines = str(raw_text).splitlines()
    want = _norm_text(track)
    start = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if _norm_text(s) == want and len(s) <= 30:
            start = i
            break
    if start is None:
        return ""
    section = []
    for ln in lines[start + 1:start + 80]:
        s = ln.strip()
        if not s:
            continue
        if s.isupper() and len(s) <= 30 and _norm_text(s) != want and re.fullmatch(r"[A-Z][A-Z \-&']+", s):
            if "LEG" in s or "RACE" in s or "COST" in s or "CLOSE" in s:
                continue
            break
        section.append(s)
    return "\n".join(section)


def _fields_meeting_name(raw_text: str) -> str:
    """Meeting name from a Computaform "Best Bets & Perms" page.

    The page's pool blocks sit directly above a
    "BEST BETS & PERMS   by <tipster>" line followed by the meeting line,
    e.g. "Tab Fairview Polytrack, Friday 16 October 2026" or
    "Hollywoodbets Greyville Polytrack, Friday 16 October 2026". Each
    harvested Fields PDF covers a single meeting, so this name identifies
    every pool block in the document.
    """
    lines = str(raw_text or "").splitlines()
    for i, ln in enumerate(lines):
        if "BEST BETS" in ln.upper() and "PERM" in ln.upper():
            for nxt in lines[i + 1 : i + 4]:
                s = re.sub(r"^Tab\s+", "", nxt.strip()).split(",")[0].strip()
                if len(s) >= 3:
                    return s
            break
    return ""


def _tips_scan_blob(raw_text: str, track: str) -> str:
    """Text region to scan for pool blocks.

    The Daily Tipping Sheet is multi-meeting, so its track section is used
    when it actually carries pool headers. A Computaform Fields PDF is
    single-meeting: its "section" is just the first race header, so when no
    pool header is present the whole document is scanned — but only when the
    document's one meeting matches the requested track (the racecourse legend
    lists every SA track, so a bare substring check would mis-match).
    """
    blob = _tips_meeting_section(raw_text, track)
    if blob and any(
        re.search(pat, blob, re.IGNORECASE) for pat, _, _ in _TIPS_POOL_RES
    ):
        return blob
    meeting = _fields_meeting_name(raw_text)
    if meeting:
        mt, wt = _norm_text(meeting), _norm_text(track)
        if wt and (mt == wt or wt in mt or mt in wt):
            return str(raw_text or "")
    return blob


def _parse_pool_legs(
    lines: List[str], j: int, first: int, last: int
) -> "tuple[Dict[int, List[int]], int]":
    """Parse one pool block's per-leg selections starting at line index j.

    Handles both TAB layouts:
      * Computaform Fields page — explicit "LEG n" markers with picks on their
        own lines ("LEG 2\\n1\\n2\\n4\\n8").
      * Daily Tipping Sheet — one comma-separated number line per leg, in order
        ("1, 7, 9, 10").
    Returns ({race_number: [cloth, ...]}, next_line_index). An optional
    leading cost line ("R256") is skipped.
    """
    legs: Dict[int, List[int]] = {}
    if j < len(lines) and re.fullmatch(
        r"R\s?[\d\s.,]+", lines[j].strip(), re.IGNORECASE
    ):
        j += 1
    if j < len(lines) and re.fullmatch(r"LEG\s*\d+", lines[j].strip(), re.IGNORECASE):
        cur: Optional[int] = None
        while j < len(lines):
            s = lines[j].strip()
            m_leg = re.fullmatch(r"LEG\s*(\d+)", s, re.IGNORECASE)
            if m_leg:
                cur = first + int(m_leg.group(1)) - 1
                legs.setdefault(cur, [])
                j += 1
                continue
            if cur is None or not re.fullmatch(r"[\d,\s]+", s):
                break
            nums = [int(x) for x in re.findall(r"\d+", s)]
            if not nums:
                break
            legs[cur].extend(nums)
            j += 1
        return {k: v for k, v in legs.items() if v}, j
    for rn in range(first, last + 1):
        if j >= len(lines):
            break
        s = lines[j].strip()
        if not re.fullmatch(r"[\d,\s]+", s):
            break
        nums = [int(x) for x in re.findall(r"\d+", s)]
        if not nums:
            break
        legs[rn] = nums
        j += 1
    return legs, j


def _tips_pool_starts(raw_text: str, track: str) -> Dict[str, int]:
    """Exact pool start races from the TAB tips text.

    Scopes to the track's meeting section (headers are bare caps names like
    DURBANVILLE; sections end at the next meeting header or INTERNATIONAL),
    or to the whole document for a single-meeting Computaform Fields page.
    Returns {"BI1": 1, "PA": 2, ...}. Entries whose range length disagrees
    with the pool's leg count are ignored ( OCR/parse noise guard).
    """
    out: Dict[str, int] = {}
    blob = _tips_scan_blob(raw_text, track)
    if not blob:
        return out
    for pat, legs, code in _TIPS_POOL_RES:
        for m in re.finditer(pat, blob, re.IGNORECASE):
            groups = [int(g) for g in m.groups()]
            first, last = groups[-2], groups[-1]
            if last - first + 1 != legs:
                continue
            out.setdefault(code, first)
    return out


def _tips_official_picks(raw_text: str, track: str) -> Dict[str, Dict[int, List[int]]]:
    """TAB official per-leg selections (cloth numbers) per pool.

    Parses pool blocks in either TAB layout — the Daily Tipping Sheet's
    "Bipot (2-7)\\nR480\\n1, 7, 9, 10\\n1, 9\\n..." (one comma-number line per
    leg) and the Computaform "Best Bets & Perms" page's
    "JACKPOT 1 (RACES 4 - 7)\\nR216\\nLEG 1\\n1\\n2\\n3\\n..." (explicit LEG
    markers). Returns {pool_code: {race_number: [cloth, ...]}}.
    """
    out: Dict[str, Dict[int, List[int]]] = {}
    blob = _tips_scan_blob(raw_text, track)
    if not blob:
        return out
    lines = blob.splitlines()
    i = 0
    while i < len(lines):
        header = None
        for pat, n_legs, code in _TIPS_POOL_RES:
            m = re.search(pat, lines[i], re.IGNORECASE)
            if m:
                groups = [int(g) for g in m.groups()]
                first, last = groups[-2], groups[-1]
                if last - first + 1 == n_legs:
                    header = (code, first, last)
                break
        if header is None:
            i += 1
            continue
        code, first, last = header
        leg_map, j = _parse_pool_legs(lines, i + 1, first, last)
        if leg_map:
            out[code] = leg_map
            i = j  # j sits on the first non-pick line (next header/time)
        else:
            i += 1  # advance one line so a following header is still scanned
    return out


async def _fresh_market_snapshot(betway) -> "tuple[Dict, bool]":
    """Today's live card for the scan's gates and the HUD save.

    The direct Betway call is the scan's own fetch and 403s for long stretches
    from the Modal egress IP (Nov-2026: every SA track logged "No Betway data"
    while the odds monitor kept pushing a perfectly good card to the volume).
    An empty direct fetch therefore falls back to the monitor's snapshot
    before it can be mistaken for "no meetings today" — that mistake killed
    every exotic ticket through the phantom-meeting guard.

    Returns ``(snapshot, reused_monitor_card)``. When the card came from the
    monitor, the caller must not re-save it: restamping the monitor's data as
    a "daily_scan" write would mask how old it really is.
    """
    snap: Dict = {}
    try:
        snap = await betway.get_snapshot_format() or {}
    except Exception as e:
        print(f"[GATE] Direct Betway snapshot failed: {e}")
    if (snap.get("events") or {}):
        return snap, False
    try:
        from core_agent.core.snapshot_cache import get_snapshot

        cached = get_snapshot() or {}
        if cached.get("events"):
            print(f"[GATE] Direct Betway empty — using monitor snapshot "
                  f"({len(cached['events'])} events, "
                  f"source={cached.get('snapshot_source') or 'push'})")
            return cached, True
    except Exception as e:
        print(f"[GATE] Monitor snapshot fallback failed: {e}")
    print("[GATE] No market snapshot available — gates will fail open")
    return snap, False


async def _betfair_course_dates() -> Dict[str, set]:
    """Betfair courses mapped to their meeting dates (ISO).

    Betfair carries the only authoritative card date (marketStartTime /
    event name). Empty dict when unavailable — callers must fail open.
    """
    try:
        from core_agent.skills.parsers.betfair_sa import BetfairSA
        form = await BetfairSA().get_form_format()
    except Exception as e:
        print(f"[GATE] Betfair date check unavailable ({e}) — failing open")
        return {}
    out: Dict[str, set] = {}
    for ev in (form.get("events") or {}).values():
        if not isinstance(ev, dict) or not ev.get("eventDate"):
            continue
        out.setdefault(_norm_text(ev.get("course", "")), set()).add(str(ev["eventDate"]))
    return out


def _drop_meetings_not_running_today(
    all_results: Dict, course_dates: Dict[str, set], today_iso: str
) -> Dict:
    """Drop scan tracks whose card is not actually running today.

    TAB serves next-meeting cards early (e.g. Thursday Vaal harvested on
    Sunday) with placeholder 12:00 times. A track is dropped ONLY when
    Betfair knows the course and none of its dates is today — unknown
    courses fail open so a Betfair gap can never wipe a real meeting.
    """
    if not course_dates:
        return all_results
    kept = {}
    for track, races in all_results.items():
        if not races:
            kept[track] = races
            continue
        dates = course_dates.get(_norm_text(track))
        if dates is not None and today_iso not in dates:
            print(
                f"[GATE] Dropped {track}: Betfair shows {sorted(dates)}, not {today_iso} "
                f"({len(races)} future-dated races excluded)"
            )
            kept[track] = []
            continue
        kept[track] = races
    return kept


def _drop_meetings_absent_from_card(
    all_results: Dict, snapshot: Dict, today_iso: str
) -> Dict:
    """Second meeting gate: use the live card when Betfair is blocked.

    Betfair's header fetch 403s in bursts, which leaves the date gate with
    nothing to compare and lets TAB's placeholder cards through — the daily
    report then analyses tracks that are not racing, every runner priced at
    a flat 5.0 (Nov-2026). The odds monitor's card is independent evidence:
    it only contains meetings trading right now.

    Fails open unless the card is provably today's card (it was written
    today, SAST) AND it carries races at all. A track the card does not
    cover is not racing today.
    """
    events = [e for e in (snapshot.get("events") or {}).values()
              if isinstance(e, dict)]
    if not events:
        return all_results
    if _snapshot_sast_day(snapshot) != today_iso:
        # Stale or undated card — no proof of today, so no evidence.
        return all_results
    card_courses = {_norm_text(e.get("course", "")) for e in events}
    kept = {}
    for track, races in all_results.items():
        key = _norm_text(track)
        covered = any(key and (key in c or c in key) for c in card_courses if c)
        if races and not covered:
            print(f"[GATE] Dropped {track}: absent from today's live card "
                  f"({len(races)} placeholder races excluded)")
            kept[track] = []
            continue
        kept[track] = races
    return kept


def _play_matches_snapshot(play: Dict, snapshot_horses: Dict[str, set]) -> bool:
    """Phantom-meeting guard: at least half the leg bankers must run at the
    play's track in today's snapshot. A Thursday card stamped as today fails
    here even if every upstream gate missed it.

    Non-SA cards (UK/IRE, added Oct-2026) have no Betway coverage at all, so
    absent coverage there means "not the snapshot's job", never "phantom
    meeting" — dropping them would silently delete every international ticket.

    A COMPLETELY empty snapshot is not evidence either (Nov-2026: the direct
    Betway feed 403'd for every SA track from the Modal egress IP, so this
    guard deleted every valid ticket silently and the exotics board went
    dark for days). No card at all fails open; a card that covers SA but
    lacks this track still proves the meeting is phantom.
    """
    import difflib as _difflib

    if str(play.get("jurisdiction") or "SA").upper() != "SA":
        return True

    if not snapshot_horses:
        print("[EXOTIC] Phantom guard skipped for '%s' @ %s: no market "
              "snapshot to check against" % (play.get("pool"), play.get("_track")))
        return True

    track = _norm_text(play.get("_track", ""))
    pool = set()
    for k, names in snapshot_horses.items():
        if track and (track in k or k in track):
            pool |= names
    if not pool:
        return False
    bankers = [
        (c.get("banker", {}).get("name") if isinstance(c.get("banker"), dict) else c.get("banker"))
        for c in (play.get("combinations") or []) if isinstance(c, dict)
    ]
    bankers = [_norm_text(b) for b in bankers if b]
    if not bankers:
        return False
    hits = 0
    for b in bankers:
        if b in pool or _difflib.get_close_matches(b, pool, n=1, cutoff=0.6):
            hits += 1
    ok = hits * 2 >= len(bankers)
    if not ok:
        print(f"[EXOTIC] Dropped '{play.get('pool')}' @ {play.get('_track')}: "
              f"only {hits}/{len(bankers)} bankers run there today (phantom meeting?)")
    return ok


def _play_has_real_names(play: Dict) -> bool:
    """Every leg banker must be a real name for an AI play to stand."""
    for c in play.get("combinations", []) or []:
        if not isinstance(c, dict):
            return False
        banker = c.get("banker")
        name = banker.get("name") if isinstance(banker, dict) else banker
        if not name or _is_number_selection(name):
            return False
    return True


# A leg anchored only by outsiders is a lottery line, not a strategy line.
# Legs may include longshots, but at least half the legs with known market
# odds must anchor on a favourite/value selection (<= 6.0). Legs with no
# known odds never count against the play — drop only on proof, like the
# phantom guard. (Sep-2026: AI kept carding all-outsider tickets with no
# favourite anywhere, nearly killing every exotic.)
_ANCHOR_ODDS_MAX: float = 6.0


def _play_has_balance(play: Dict, snapshot_odds: Dict[str, Dict[str, float]]) -> bool:
    """Balance guard: a ticket needs favourites, not just outsiders."""
    import difflib as _difflib

    track = _norm_text(play.get("_track", ""))
    odds_pool: Dict[str, float] = {}
    for k, names in snapshot_odds.items():
        if track and (track in k or k in track):
            odds_pool.update(names)
    if not odds_pool:
        return True
    anchored = 0
    judged = 0
    for c in play.get("combinations", []) or []:
        if not isinstance(c, dict):
            continue
        cands = []
        b = c.get("banker")
        cands.append(b.get("name") if isinstance(b, dict) else b)
        for s in c.get("savers", []) or []:
            cands.append(s.get("name") if isinstance(s, dict) else s)
        known = []
        for cand in cands:
            n = _norm_text(cand) if cand else ""
            if not n:
                continue
            if n in odds_pool:
                known.append(odds_pool[n])
            else:
                m = _difflib.get_close_matches(n, odds_pool, n=1, cutoff=0.6)
                if m:
                    known.append(odds_pool[m[0]])
        if not known:
            continue
        judged += 1
        if min(known) <= _ANCHOR_ODDS_MAX:
            anchored += 1
    if not judged:
        return True
    ok = anchored * 2 >= judged
    if not ok:
        print(f"[EXOTIC] Dropped '{play.get('pool')}' @ {play.get('_track')}: "
              f"only {anchored}/{judged} legs anchored at {_ANCHOR_ODDS_MAX} or shorter "
              f"(all-outsider ticket)")
    return ok


def _play_has_no_nrs(play: Dict, nr_names: Dict[tuple, set]) -> bool:
    """Scratched-horse guard: no leg candidate may be a non-runner.

    nr_names maps (norm_course, race_number) -> {norm_horse} from the fresh
    snapshot (Betway nonRunner + Betfair REMOVED). A banker that can't run
    kills the leg, so the whole pool is dropped rather than carded —
    same philosophy as the phantom-meeting guard.
    """
    track = _norm_text(play.get("_track", ""))
    for c in play.get("combinations", []) or []:
        if not isinstance(c, dict):
            continue
        try:
            race = int(c.get("race", -1))
        except (ValueError, TypeError):
            continue
        nrs = set()
        for (course, rn), names in nr_names.items():
            if rn == race and (not track or track in course or course in track):
                nrs |= names
        if not nrs:
            continue
        cands = []
        b = c.get("banker")
        cands.append(b.get("name") if isinstance(b, dict) else b)
        for s in c.get("savers", []) or []:
            cands.append(s.get("name") if isinstance(s, dict) else s)
        for cand in cands:
            if cand and _norm_text(cand) in nrs:
                print(f"[EXOTIC] Dropped '{play.get('pool')}' @ {play.get('_track')}: "
                      f"R{race} candidate '{cand}' is a non-runner (scratched)")
                return False
    return True


def _order_names_by_live_odds(names: List[str], track_name: str,
                              snap_odds: Optional[Dict] = None) -> List[str]:
    """Favourite-first ordering using the live snapshot (odds monitor).

    The deterministic fallback otherwise anchors legs on card order, which
    can disagree with the market — and the balance guard then (correctly)
    kills long tickets as all-outsider (Oct-2026: Greyville PA + P6 died
    this way). Unknown-odds names keep relative order at the back and
    never count against the play.
    """
    if not snap_odds:
        return list(names)
    track = _norm_text(track_name or "")
    pool: Dict[str, float] = {}
    for k, v in snap_odds.items():
        if isinstance(v, dict) and track and (track in k or k in track):
            pool.update(v)

    def _odd(n: str) -> float:
        o = pool.get(_norm_text(n or ""))
        return o if isinstance(o, (int, float)) and o > 0 else float("inf")

    if all(_odd(n) == float("inf") for n in names):
        return list(names)
    return sorted(names, key=_odd)  # stable: unknowns keep card order


def _deterministic_single_race_plays(quals: List[tuple], track_name: str,
                                    snap_odds: Optional[Dict] = None,
                                    total_races: int = 0) -> List[Dict]:
    """No-LLM single-race tickets (Oct-2026: Groq 429s left the board with
    zero EXA/TRI/QUA). Banker = live favourite, savers = next shortest —
    honest anchors the balance guard accepts."""
    _track_key = _norm_text(track_name or "")
    _odds_pool: Dict[str, float] = {}
    for _k, _v in (snap_odds or {}).items():
        if isinstance(_v, dict) and _track_key and (_track_key in _k or _k in _track_key):
            _odds_pool.update(_v)

    def _anchor_odds(ordered_names: List[str]) -> Optional[float]:
        for _n in ordered_names:
            _o = _odds_pool.get(_norm_text(_n))
            if isinstance(_o, (int, float)) and _o > 1.0:
                return float(_o)
        return None

    plays: List[Dict] = []
    for rn, names, pools in quals:
        ordered = _order_names_by_live_odds(names, track_name, snap_odds)
        if len(ordered) < 4:
            continue
        pick = None
        if "Quartet" in pools and len(ordered) >= 12:
            pick = ("QUARTET", ordered[1:4])
        elif "Trifecta" in pools:
            pick = ("TRIFECTA", ordered[1:4])
        elif "Exacta" in pools:
            pick = ("EXACTA", ordered[1:3])
        if not pick:
            continue
        pool, savers = pick
        plays.append({
            "pool": pool,
            "legs": [rn],
            "combinations": [{"race": rn, "banker": ordered[0], "savers": savers}],
            "estimated_combinations": 1 + len(savers),
            "estimated_dividend": _pool_estimate_dividend(
                pool, [rn], len(ordered), _anchor_odds(ordered)
            ),
            "reasoning": "Deterministic favourite-anchored ticket (LLM top-up unavailable).",
            "_track": track_name,
            "source": "deterministic",
        })
    # One PICK 3 on the biggest-field consecutive triple.
    _nums = sorted({q[0] for q in quals if isinstance(q[0], int)})
    _by_num = {q[0]: q for q in quals if isinstance(q[0], int)}
    best = None
    for i in range(len(_nums) - 2):
        triple = _nums[i:i + 3]
        if triple[1] == triple[0] + 1 and triple[2] == triple[0] + 2:
            size = sum(len(_by_num[r][1]) for r in triple)
            if best is None or size > best[0]:
                best = (size, triple)
    if best:
        _, triple = best
        combos = []
        _fields: List[int] = []
        _anchors: List[float] = []
        for r in triple:
            ordered = _order_names_by_live_odds(_by_num[r][1], track_name, snap_odds)
            combos.append({"race": r, "banker": ordered[0], "savers": ordered[1:3]})
            _fields.append(len(ordered))
            _a = _anchor_odds(ordered)
            if _a:
                _anchors.append(_a)
        plays.append({
            "pool": "PICK 3",
            "legs": list(triple),
            "combinations": combos,
            "estimated_combinations": 3 * 3 * 3,
            "estimated_dividend": _pool_estimate_dividend(
                "PICK 3",
                list(triple),
                max(_fields) if _fields else None,
                (sum(_anchors) / len(_anchors)) if _anchors else None,
            ),
            "reasoning": "Deterministic readable-triple ticket (LLM top-up unavailable).",
            "_track": track_name,
            "source": "deterministic",
        })
    if plays:
        print(f"[EXOTIC] Deterministic single-race fallback: {len(plays)} plays "
              f"({[p.get('pool') for p in plays]})")
    return _validate_exotic_layout(plays, total_races) if total_races else plays


# Canonical SA pool sizes: Bipot 6, Jackpot 4, Pick 6 six, Place Accumulator 7.
_POOL_LEG_COUNTS = (
    ("BIPOT", 6), ("JACKPOT", 4), ("PICK 6", 6), ("PLACE ACCUMULATOR", 7),
    # Single-race pools (Oct-2026 textbook): legs == [race], one entry.
    ("TRIFECTA", 1), ("QUARTET", 1), ("EXACTA", 1),
    # Pick 3: three consecutive races.
    ("PICK 3", 3),
)


# Typical SA tote dividends (per R1) for a neutral race — the STARTING POINT
# for the estimate below, never a promised payout. A flat family constant
# made every card quote the same number (Dec-2026: QUARTET "R600" on every
# meeting, TRIFECTA "R350" every day), so the figure now moves with field
# size, how open the race is, and the number of legs.
_POOL_BASE_DIVS = (
    ("EXACTA", 120.0),
    ("TRIFECTA", 420.0),
    ("QUARTET", 1600.0),
    ("PICK 3", 800.0),
    ("BIPOT", 500.0),
    ("JACKPOT", 3000.0),
    ("PICK 6", 9000.0),
    ("PLACE ACCUMULATOR", 700.0),
)
_POOL_CANONICAL_LEGS = {
    "BIPOT": 6, "JACKPOT": 4, "PICK 6": 6, "PLACE ACCUMULATOR": 7, "PICK 3": 3,
}
# AI/fallback short codes (BI1, JP2, P6, PA) never contain the family name.
_POOL_CODE_LABELS = {
    "BI": "BIPOT", "JP": "JACKPOT", "P6": "PICK 6", "PA": "PLACE ACCUMULATOR",
}


def _pool_estimate_dividend(
    pool, legs=None, field_size=None, favourite_odds=None
) -> float:
    """Bounded dividend *estimate* for a play when the model omits one.

    A missing estimated_dividend must never become the 2.0 sentinel
    (Oct-2026: two live tickets carried odds=2.0 and a bogus
    potential_return). It must not become a fixed number either: a 6-runner
    exacta and a 20-runner quartet do not pay alike, and a race anchored by a
    odds-on favourite pays far less than a wide-open one. Start from a typical
    tote dividend for the family, scale by field size, openness and legs, then
    round to a human ballpark. Callers must label the figure as an estimate.
    """
    name = str(pool or "").upper()
    base = None
    canonical_legs = None
    for code, value in _POOL_BASE_DIVS:
        if code in name:
            base = value
            canonical_legs = _POOL_CANONICAL_LEGS.get(code)
            break
    if base is None:
        _prefix = next((c for c in ("P6", "PA", "BI", "JP") if name.startswith(c)), None)
        _label = _POOL_CODE_LABELS.get(_prefix or "")
        if _label:
            base = dict(_POOL_BASE_DIVS)[_label]
            canonical_legs = _POOL_CANONICAL_LEGS.get(_label)
    if base is None:
        # Unknown family: keep the old legs-only ballpark rather than guessing
        # a pool structure we do not recognise.
        base = 450.0 * max(1, len(legs or []))
        canonical_legs = None

    # Field size: the finishing-order space grows fast with runners. 8 is
    # neutral; a 4-horse field cannot pay a big quartet, a 20-horse field
    # almost certainly does.
    try:
        runners = int(field_size or 0)
    except (TypeError, ValueError):
        runners = 0
    if runners >= 2:
        base *= max(0.4, min(3.0, (runners / 8.0) ** 0.9))

    # Openness: a short-priced anchor makes a formful result likely (small
    # dividend); a 6.0+ anchor means the race is wide open (big dividend).
    try:
        fav = float(favourite_odds or 0)
    except (TypeError, ValueError):
        fav = 0.0
    if fav > 1.0:
        base *= max(0.55, min(2.5, (fav / 2.5) ** 0.7))

    # Leg count: a 4-leg jackpot pays less than a 6-leg pick 6 for the same
    # family. Canonical leg counts are neutral.
    try:
        n_legs = max(1, len(legs or []))
    except TypeError:
        n_legs = 1
    if canonical_legs and n_legs != canonical_legs:
        base *= max(0.5, min(2.0, (n_legs / float(canonical_legs)) ** 0.7))

    return float(max(50.0, round(base / 10.0) * 10.0))


def _play_market_context(
    play: Dict, races: List[Dict], snapshot_odds: Optional[Dict] = None
) -> tuple:
    """(field_size, anchor_odds) for one play, for the dividend estimate.

    Field size is the biggest field any leg runs in (the leg that decides the
    payout). Anchor odds is the longest banker price on the ticket — a
    short-priced anchor means a formful result and a smaller dividend.
    """
    field = 0
    for combo in play.get("combinations") or []:
        if not isinstance(combo, dict):
            continue
        try:
            rn = int(combo.get("race"))
        except (TypeError, ValueError):
            continue
        info = next(
            (r for r in races
             if isinstance(r, dict) and int(r.get("race_number") or 0) == rn),
            None,
        )
        field = max(field, len((info or {}).get("runners") or []))
    pool: Dict[str, float] = {}
    track = _norm_text(play.get("_track", ""))
    for key, names in (snapshot_odds or {}).items():
        if isinstance(names, dict) and track and (track in key or key in track):
            pool.update(names)
    anchor = 0.0
    for combo in play.get("combinations") or []:
        if not isinstance(combo, dict):
            continue
        banker = combo.get("banker")
        bname = banker.get("name") if isinstance(banker, dict) else banker
        price = pool.get(_norm_text(bname))
        if isinstance(price, (int, float)) and price > 1.0:
            anchor = max(anchor, float(price))
    return (field or None), (anchor or None)


def _finalise_exotic_plays(
    plays: List[Dict],
    all_results: Dict,
    snapshot_horses: Dict[str, set],
    snapshot_odds: Dict[str, Dict[str, float]],
    nr_names: Dict[tuple, set],
    today_iso: Optional[str] = None,
) -> List[Dict]:
    """Single choke point that gates, stamps and normalises exotic plays.

    Shared by the board file (exotics_latest.json) and auto-bet placement so
    both render identically (Oct-2026: AI tickets showed "· —" for distance
    and odds=2.0). Applies, in order: cloth-number drop, phantom-meeting,
    balance and scratched-horse guards; defaults jurisdiction to SA; fills a
    missing estimated_dividend from the canonical estimate; and backfills
    ``distance_m`` on each combination from the race card.
    """
    out: List[Dict] = []
    for play in plays or []:
        if not isinstance(play, dict):
            continue
        # Jurisdiction decides the phantom-meeting guard below. Defaulting
        # every play to "SA" made the guard apply SA snapshot coverage to UK
        # cards, which have no Betway coverage at all — so every UK ticket was
        # silently dropped before it reached the board (Oct-2026 regression).
        if not play.get("jurisdiction"):
            play["jurisdiction"] = _jurisdiction_for_track(play.get("_track"))
        if not _play_has_real_names(play):
            print(f"[EXOTIC] AI play '{play.get('pool')}' dropped: "
                  "cloth-number selections, no horse names")
            continue
        # The phantom guard asks "do these horses run in TODAY's card?". A
        # ticket for a LATER meeting (TAB publishes the next card weeks
        # ahead) cannot be in today's card by definition — checking it there
        # deleted every future-meeting ticket (Nov-2026: Saturday's pools
        # vanished from the board).
        _play_date = str(play.get("event_date") or "")[:10]
        _is_today = (
            not _play_date
            or not today_iso
            or _play_date == str(today_iso)[:10]
        )
        if _is_today and not _play_matches_snapshot(play, snapshot_horses):
            continue
        if not _play_has_balance(play, snapshot_odds):
            continue
        if not _play_has_no_nrs(play, nr_names):
            continue
        races = all_results.get(play.get("_track"), []) or []
        dividend = play.get("estimated_dividend")
        if not isinstance(dividend, (int, float)) or dividend <= 0:
            field, anchor = _play_market_context(play, races, snapshot_odds)
            play["estimated_dividend"] = _pool_estimate_dividend(
                play.get("pool"), play.get("legs"), field, anchor
            )
        for combo in play.get("combinations") or []:
            if not isinstance(combo, dict) or combo.get("distance_m"):
                continue
            race_no = combo.get("race")
            # The AI returns the leg number as a string often enough that a
            # strict int comparison left the leg without a distance ("· —").
            try:
                race_no = int(race_no)
            except (TypeError, ValueError):
                pass
            info = next(
                (r for r in races
                 if isinstance(r, dict) and r.get("race_number") == race_no),
                None,
            )
            distance = (info or {}).get("distance")
            if distance:
                combo["distance_m"] = distance
        out.append(play)
    return out


def _validate_exotic_layout(plays: List[Dict], total_races: int) -> List[Dict]:
    """Drop impossible or duplicate pool layouts before they reach the board.

    - Legs outside [1, total_races] (e.g. R10 on a 9-race card) invalidate
      the whole pool: a ticket with phantom legs is worse than no ticket.
    - Wrong leg counts for the pool family are dropped (BI 6 / JP 4 /
      P6 6 / PA 7).
    - A declared leg with no combination is dropped (incomplete ticket —
      unscorable even if the leg count is right).
    - Identical (pool, legs, bankers) duplicates keep the first occurrence
      only. Same pool+legs with different bankers are both kept here (a later
      scan may pick better bankers) but the governor's one-ticket-per-pool-per-
      day guard skips the second at placement, so only the first goes live.
    Overlapping ranges across DIFFERENT pools (PA containing P6 legs) are
    normal SA structure and are kept.
    """
    if total_races <= 0:
        return list(plays)
    seen = set()
    valid = []
    for p in plays:
        if not isinstance(p, dict):
            continue
        legs = p.get("legs") or []
        if any(not isinstance(r, int) or r < 1 or r > total_races for r in legs):
            print(f"[EXOTIC] Dropped '{p.get('pool')}': legs {legs} outside 1-{total_races}")
            continue
        pool_name = str(p.get("pool", "")).upper()
        expected = next((n for code, n in _POOL_LEG_COUNTS if code in pool_name), None)
        if expected is None:
            # AI/fallback pool codes (BI1, JP2, P6, PA) never contain the
            # full family name — resolve via the canonical code table
            # (Sep-2026: 2-leg "BI1" and 3-leg "JP1" sailed through and
            # were recorded as tickets).
            try:
                from core_agent.skills.exotics.builder import POOL_LEG_COUNTS as _CODES
                _prefix = next((c for c in _CODES if pool_name.startswith(c)), None)
                expected = _CODES.get(_prefix) if _prefix else None
            except Exception:
                expected = None
        if expected is None:
            print(f"[EXOTIC] Dropped '{p.get('pool')}': unknown pool family")
            continue
        if len(legs) != expected:
            print(f"[EXOTIC] Dropped '{p.get('pool')}': {len(legs)} legs, {expected} required")
            continue
        # Every declared leg must carry a combination. The AI routinely
        # returns the right leg count but omits a leg's selections
        # (Oct-2026: JACKPOT 4-7 with only leg 4, PICK 6 3-8 with only
        # 3-7 recorded and bet). A ticket missing a leg can never win its
        # pool, so it is dropped rather than carded. Plays with no
        # combinations at all are left to the placement guard.
        _combos = p.get("combinations") or []
        if _combos:
            covered = {c.get("race") for c in _combos if isinstance(c, dict)}
            missing = [r for r in legs if r not in covered]
            if missing:
                print(f"[EXOTIC] Dropped '{p.get('pool')}': legs {missing} have no selection (incomplete ticket)")
                continue
        key = _exotic_card_key(p)
        if key in seen:
            print(f"[EXOTIC] Dropped duplicate '{p.get('pool')}' legs {legs}")
            continue
        seen.add(key)
        valid.append(p)
    return valid


def _read_exotic_history(data_dir: str) -> List[Dict]:
    """Flattened upcoming exotic plays (newest scan wins per entry).

    History entries: {event_date, track, pools: [...], created_at}.
    Entries with event_date before today are pruned on read so finished
    events fall off the board once results are in.
    """
    import json as _json
    import os as _os
    from datetime import date as _date

    hist_path = _os.path.join(data_dir, "exotics_history.json")
    try:
        with open(hist_path) as f:
            history = _json.load(f)
    except Exception:
        return []
    if not isinstance(history, list):
        return []
    today = _date.today().isoformat()
    flat: List[Dict] = []
    for entry in history:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("event_date", "")) < today:
            continue
        for pool in entry.get("pools") or []:
            if not isinstance(pool, dict):
                continue
            play = dict(pool)
            # The entry's date WINS over the play's own copy: a ticket that
            # was filed under the wrong day (a Saturday card stamped "today")
            # must move with its entry, or the board keeps showing it under
            # the old date forever (Nov-2026).
            if entry.get("event_date"):
                play["event_date"] = entry.get("event_date")
            else:
                play.setdefault("event_date", entry.get("event_date"))
            play.setdefault("_track", entry.get("track"))
            flat.append(play)
    # Newest event first, then pool order as analyzed.
    flat.sort(key=lambda p: str(p.get("event_date", "")))
    return flat


def _exotic_pool_key(pool: Dict) -> tuple:
    """Canonical merge key for one exotic play: (family, legs).

    Families collapse AI label variants ("JP1", "Jackpot 1", "JACKPOT")
    so a rescan replaces the same pool instead of duplicating it —
    while pools the new scan lacks (e.g. 05:00 exactas missing from a
    09:30 rescan) survive on the board instead of being wiped.
    """
    name = str(pool.get("pool", "")).upper()
    if name.startswith("JP") or "JACKPOT" in name:
        fam = "JACKPOT"
    elif name.startswith("BI") or "BIPOT" in name:
        fam = "BIPOT"
    elif name in ("P6",) or "PICK 6" in name:
        fam = "PICK 6"
    elif name in ("PA",) or "PLACE" in name or "ACCUMULATOR" in name:
        fam = "PA"
    elif name in ("P3",) or "PICK 3" in name:
        fam = "PICK 3"
    else:
        fam = name
    try:
        legs = tuple(pool.get("legs") or [])
    except TypeError:
        legs = ()
    return (fam, legs)


def _exotic_card_key(pool: Dict) -> tuple:
    """Board card key: (family, legs, bankers).

    Same pool+legs with DIFFERENT bankers are different cards — Oct-2026:
    the 05:00 AI Bipot (R12k estimate) was overwritten on the board by the
    09:30 fallback Bipot (R2.7k) while BOTH bets stayed open, hiding a live
    ticket from users. Same bankers still merge (rescan refresh).
    """
    fam, legs = _exotic_pool_key(pool)
    bankers = []
    for c in (pool.get("combinations") or []):
        if not isinstance(c, dict):
            continue
        b = c.get("banker")
        bankers.append(
            str(b.get("name") if isinstance(b, dict) else (b or ""))
        )
    return (fam, legs, tuple(bankers))


def _merge_exotic_history(data_dir: str, event_date: str, plays: List[Dict]) -> List[Dict]:
    """Merge one scan's plays into the multi-day history and return the flat board.

    - Entries keyed by (event_date, track, pool family, legs): a rescan
      REPLACES the same pools but KEEPS pools the new scan lacks (Oct-2026:
      a 09:30 rescan without exactas wiped the 05:00 scan's EXA/TRI off the
      board while the ledger bets stayed open).
    - Past-dated entries pruned (events over).
    - An empty scan never reaches here (caller serves history instead), so a
      dry scan can no longer wipe Saturday's future board.
    """
    import json as _json
    import os as _os
    from datetime import date as _date
    from datetime import datetime as _dt

    hist_path = _os.path.join(data_dir, "exotics_history.json")
    try:
        with open(hist_path) as f:
            history = _json.load(f)
    except Exception:
        history = []
    if not isinstance(history, list):
        history = []

    today = _date.today().isoformat()
    now_iso = _dt.now().isoformat()
    # Group by (track, meeting date): one scan can produce today's card AND
    # a future meeting's card (TAB publishes the next one early), and each
    # ticket belongs under the day it actually runs.
    by_track: Dict[tuple, List[Dict]] = {}
    for p in plays:
        if not isinstance(p, dict):
            continue
        _p_date = str(p.get("event_date") or event_date)[:10]
        by_track.setdefault(
            (str(p.get("_track", "unknown")), _p_date), []
        ).append(p)
    for (track, p_date), pools in by_track.items():
        old_pools: List[Dict] = []
        kept_history = []
        # Pool keys this scan re-files. A ticket that moved to another meeting
        # day (the card's real date was learned late) must not leave a stale
        # copy under the old day, or the board shows it twice.
        _refiled = {_exotic_card_key(p) for p in pools}
        for e in history:
            if not isinstance(e, dict):
                continue
            _same_track = str(e.get("track", "")) == track
            if _same_track and str(e.get("event_date", "")) != p_date:
                _e_keys = {
                    _exotic_card_key(p) for p in (e.get("pools") or [])
                    if isinstance(p, dict)
                }
                if _e_keys & _refiled:
                    continue  # re-filed under the new date — drop the stale one
            if (
                _same_track
                and str(e.get("event_date", "")) == p_date
            ):
                old_pools.extend(
                    p for p in (e.get("pools") or []) if isinstance(p, dict)
                )
            else:
                kept_history.append(e)
        history = kept_history
        merged_by_key = {_exotic_card_key(p): p for p in old_pools}
        for p in pools:
            merged_by_key[_exotic_card_key(p)] = p
        history.append({
            "event_date": p_date,
            "track": track,
            "pools": list(merged_by_key.values()),
            "created_at": now_iso,
        })
    history = [
        e for e in history
        if isinstance(e, dict) and str(e.get("event_date", "")) >= today
    ]
    try:
        with open(hist_path, "w") as f:
            _json.dump(history, f, indent=2, default=str)
    except Exception as e:
        print(f"[WARN] Failed to save exotics_history.json: {e}")
    return _read_exotic_history(data_dir)

try:
    import logging_loki
except ImportError:
    logging_loki = None
from prometheus_client import push_to_gateway, REGISTRY
from opentelemetry import trace

# Reduce httpx logging noise - only show warnings and errors
httpx_logger = logging.getLogger("httpx")
httpx_logger.setLevel(logging.WARNING)

tracer = trace.get_tracer("strike_tips.CLI")

# Initialize logger
logger = logging.getLogger("strike-tips-cli")
logger.setLevel(logging.INFO)

# Graceful Loki initialization - only add handler if Alloy is reachable
_loki_enabled = False
if os.getenv("ENABLE_LOKI", "true").lower() == "true":
    loki_url = os.getenv("LOKI_URL", "http://localhost:3100/loki/api/v1/push")
    try:
        from core_agent.core.http_client import get_sync_client
        client = get_sync_client(timeout=2)
        health_url = loki_url.replace("/push", "/ready")
        response = client.get(health_url)
        if logging_loki and response.status_code == 200:
            loki_handler = logging_loki.LokiHandler(
                url=loki_url,
                tags={"application": "strike-tips-cli"},
                version="1",
            )
            loki_handler.setLevel(logging.WARNING)
            logger.addHandler(loki_handler)
            _loki_enabled = True
            print("[OK] Loki logging enabled")
        else:
                if not logging_loki:
                    print("[INFO] logging_loki module missing, skipping log shipping")
                else:
                    print("[INFO] Loki not ready, skipping log shipping")
    except Exception:
        print("[INFO] Alloy/Loki not available, Loki logging disabled")
else:
    print("[INFO] Loki logging disabled via ENABLE_LOKI=false")

# Prometheus push enabled flag
_prometheus_enabled = os.getenv("ENABLE_PROMETHEUS", "true").lower() == "true"
if not _prometheus_enabled:
    print("[INFO] Prometheus metrics disabled via ENABLE_PROMETHEUS=false")

# Import skills
from core_agent.skills.race_analysis import RaceAnalyzer, RaceCard, Runner
from core_agent.skills.race_analysis.form_analyzer import FormAnalyzer, parse_sa_form
from core_agent.skills.bankroll_manager import BankrollGovernor
from core_agent.skills.parsers.tab4racing import (
    TAB4RacingScraper,
    ScrapedRunner,
    ScrapedRace,
)
from core_agent.skills.parsers.betway_api import BetwayAPI
# NOTE: OddscheckerScraper imported lazily in __init__ (crawl4ai hangs at module level)
from core_agent.skills.parsers.self_healing import SelfHealingParser
from core_agent.skills.notifications.telegram_bot import TelegramNotifier
from core_agent.core.alert_digester import AlertDigester
from core_agent.agents.ai_providers import AIProvider
from core_agent.skills.learning.analyzer import AdaptiveAnalyzer

import sys

if "/app" not in sys.path:
    sys.path.append("/app")

from core_agent.config.settings import TRACKS


def _stake_sizing_base(bankroll) -> float:
    """Bankroll base used to size a single ticket.

    Sizing has always run off the REAL bankroll (5% ≈ R190 on a R3.8k book).
    Paper mode only needs a *floor*, never the simulated ledger: on 2026-12-09
    sizing on ``paper_balance`` (R139k) produced R2,000–R6,700 "paper" tickets
    that read like real money on the dashboard. Conversely, when the real
    account is drained (0) auto-bets recorded R0.00 tickets (2026-12-07), so
    that case falls back to the configured starting bankroll — never the
    inflated paper ledger.
    """
    base = float(getattr(bankroll, "current_bankroll", 0) or 0)
    if base > 0:
        return base
    try:
        from core_agent.config.settings import BankrollConfig
        from core_agent.skills.bankroll_manager.governor import _load_paper_settings

        start = float(BankrollConfig.total_bankroll)
        paper = _load_paper_settings(getattr(bankroll, "data_dir", "./data"))
        if not bool(paper.get("paper_mode")):
            return base
        configured = float(paper.get("paper_balance") or 0)
        return min(configured, start) if configured > 0 else start
    except Exception:
        return base


def _paper_daily_stake_cap(bankroll) -> float:
    """Paper account's daily stake ceiling (R2,500 unless settings say otherwise).

    Lives in settings.json as ``paper_daily_stake_cap`` so the number can move
    without a redeploy. Paper mode has no live-money loss limit, so this is the
    only brake on how much a busy multi-meeting card can stake in a day.
    """
    cap = 2500.0
    try:
        path = os.path.join(getattr(bankroll, "data_dir", "./data"), "settings.json")
        if os.path.exists(path):
            with open(path) as f:
                settings = json.load(f)
            configured = settings.get("paper_daily_stake_cap")
            if configured:
                cap = float(configured)
    except Exception:
        pass
    return cap


def _paper_staked_today(bankroll) -> float:
    """Stakes placed today that still hold money, ignoring voided tickets.

    ``get_today_stats().total_staked`` sums every row written today, including
    VOID ones whose stake was refunded. The 2026-12-09 repair cancelled eight
    oversized tickets (R37,930), so counting them would mark the whole R2,500
    paper ceiling spent before a single honest ticket was placed.
    """
    try:
        bankroll.refresh_from_disk()
    except Exception:
        pass
    today = date.today().isoformat()
    total = 0.0
    for bet in getattr(bankroll, "_bets", None) or []:
        if str(getattr(bet, "date", "") or "") != today:
            continue
        if str(getattr(bet, "status", "") or "").upper() == "VOID":
            continue
        total += float(getattr(bet, "stake", 0.0) or 0.0)
    return round(total, 2)


def _paper_daily_stake_room(bankroll, stake: float) -> float:
    """Stake that still fits under the paper account's daily ceiling.

    Live money is capped by ``can_bet_today``; paper mode skipped it entirely,
    so a four-meeting UK day staked R2,884 against a R3.8k book (2026-12-09).
    Paper gets a flat daily cap (default R2,500): the ticket is trimmed to the
    remaining room and returns 0.0 once the day is spent.
    """
    try:
        from core_agent.skills.bankroll_manager.governor import _load_paper_settings

        paper = _load_paper_settings(getattr(bankroll, "data_dir", "./data"))
        if not bool(paper.get("paper_mode")):
            return stake
        ceiling = _paper_daily_stake_cap(bankroll)
        if ceiling <= 0:
            return stake
        room = ceiling - _paper_staked_today(bankroll)
        if room <= 0:
            return 0.0
        return round(min(stake, room), 2)
    except Exception:
        return stake


class StrikeTips:
    """
    Main Strike Tips orchestrator.
    Coordinates scraping, analysis, bankroll management, and notifications.
    """

    def __init__(self, data_dir: Optional[str] = None, enable_telegram: bool = True):
        # 🛡️ Docker Resilience: Use env var if present, otherwise fallback to centralized config
        from core_agent.config.paths import DATA_DIR as PROJECT_DATA_DIR

        env_data_dir = os.getenv("DATA_DIR")
        if env_data_dir:
            self.data_dir = env_data_dir
        else:
            # Use absolute path to the centralized directory
            self.data_dir = data_dir or str(PROJECT_DATA_DIR)

        # Only attempt to create if it's not a root-level system path we don't own
        try:
            os.makedirs(self.data_dir, exist_ok=True)
        except PermissionError:
            # Fallback to local default if requested is inaccessible
            self.data_dir = os.path.abspath("./data")
            os.makedirs(self.data_dir, exist_ok=True)
            print(
                f"[WARN] Permission denied for data directory. Falling back to: {self.data_dir}"
            )

        # Initialize components
        self.analyzer = RaceAnalyzer()
        self.form_analyzer = FormAnalyzer()
        self.bankroll = BankrollGovernor(data_dir=self.data_dir)
        self.scraper = TAB4RacingScraper()
        self.betway = BetwayAPI()
        self.parser = SelfHealingParser()
        self.ai = AIProvider()
        self.learning = AdaptiveAnalyzer(data_dir=self.data_dir)

        # Initialize Memory
        from core_agent.skills.memory.chroma_memory import RacingMemory

        self.memory = RacingMemory(data_dir=os.path.join(self.data_dir, "chroma"))

        # 🛡️ Loop & Concurrency Protection
        self._processing_tracks = set()
        self._scraping_lock = asyncio.Lock()
        self._track_data_cache = {}  # Cache for raw race data during parallel runs

        # Initialize Telegram if configured
        self.telegram = None
        self.digester = None
        if enable_telegram:
            try:
                self.telegram = TelegramNotifier()
                self.digester = AlertDigester(self.telegram)
                self.digester.start()
                print("SUCCESS: Telegram notifications enabled")
            except ValueError as e:
                print(f"WARN: Telegram not configured: {e}")

    async def scrape_and_analyze_track(
        self, track: str, date_str: Optional[str] = None
    ) -> List[Dict]:
        if self.digester:
            await self.digester.start_async()
        today_iso = date_str or date.today().isoformat()
        track_key = f"{track}_{today_iso}"

        if track_key in self._processing_tracks:
            print(
                f"[WARN] Track {track} is already being analyzed. Skipping to prevent loop."
            )
            return []

        self._processing_tracks.add(track_key)
        try:
            # 1. Fetch Raw Data (Primary: Betway + Oddschecker)
            async with self._scraping_lock:
                if track_key not in self._track_data_cache:
                    print(f"[BETWAY] Harvesting races for {track}...")
                    all_betway_races = await self.betway.get_races()

                    # Filter for specific track
                    races = [
                        r for r in all_betway_races if track.lower() in r.track.lower()
                    ]

                    if races and not _any_priced_runner(races):
                        # A card with no price anywhere is not a market. Betway
                        # lists the USA meetings and returns "SP" on every
                        # runner, so without this the scan ran on an unpriced
                        # field (and, before Dec-2026, on a fabricated flat
                        # 5.0). TAB's fields sheet carries the forecast line.
                        _sheet = await _races_from_tab_fields_pdf(track, today_iso)
                        if _sheet:
                            print(
                                f"[TAB-PDF] {track}: Betway card carried no price; "
                                f"using the fields sheet ({len(_sheet)} race(s))"
                            )
                            races = _sheet

                    if not races:
                        print(
                            f"[WARN] No Betway data for {track}. Falling back to TAB scraper..."
                        )
                        races = await self.scraper.scrape_racecard(
                            track, today_iso
                        )
                    if not races:
                        # TAB's own fields sheet for this meeting. It is the
                        # only source with a price for a USA card (Betway
                        # returns Gulfstream with SP on every runner), and it
                        # carries the runner form too. Preferred over the
                        # snapshot for the whitelisted regions because the
                        # snapshot's USA races have no odds at all.
                        races = await _races_from_tab_fields_pdf(track, today_iso)
                        if races:
                            print(
                                f"[TAB-PDF] Recovered {len(races)} race(s) for "
                                f"{track} from TAB's fields sheet"
                            )
                    if not races:
                        # Next: the monitor's published card. It carries
                        # Betfair-spine and merged-source races that Betway's
                        # live API never listed, so a blocked or empty live
                        # feed no longer means "nothing to analyse".
                        races = _races_from_market_snapshot(
                            self.data_dir, track, today_iso
                        )
                        if races:
                            print(
                                f"[SNAPSHOT] Recovered {len(races)} race(s) for "
                                f"{track} from the market snapshot"
                            )
                    if not races:
                        print(
                            f"[WARN] TAB and the market snapshot both returned no "
                            f"data for {track}. Skipping."
                        )
                        self._track_data_cache[track_key] = []
                        return []

                    self._track_data_cache[track_key] = races
                else:
                    races = self._track_data_cache[track_key]

            # Enrich runners with PDF racecard data from ChromaDB
            await self._enrich_runners_from_pdf(races, track, today_iso)

            if not races:
                print(f"[WARN] No race data found for {track} after all attempts.")
                return []

            # Real distances from TAB's live card (Nov-2026: every exotic leg
            # rendered "· —" because Betway's card carries no distance and the
            # market snapshot's distance_m was empty for every SA meeting).
            # Runs BEFORE the AI prompts, so the reasoning quotes the real
            # distance instead of declaring it unknown.
            if any(getattr(r, "distance", None) is None for r in races):
                _meet = next(
                    (
                        str(getattr(r, "meeting_date", "") or "")[:10]
                        for r in races
                        if getattr(r, "meeting_date", None)
                    ),
                    today_iso,
                )
                _tab_dists = await _tab_card_distances(track, _meet)
                if _tab_dists:
                    _filled = 0
                    for _r in races:
                        if getattr(_r, "distance", None) is not None:
                            continue
                        _d = _tab_dists.get(int(getattr(_r, "race_number", 0) or 0))
                        if _d:
                            _r.distance = _d
                            _filled += 1
                    if _filled:
                        print(
                            f"[DIST] Filled {_filled} race distance(s) for "
                            f"{track} from TAB's live card"
                        )

            # Enrich with Betfair form (gear/days/comments/verdict/ratings)
            # from the monitor's last-good cache + exact snapshot distances.
            # The AI summarises this into reasoning instead of guessing.
            _bf_index = _bf_form_index(self.data_dir)
            _dist_index = _snapshot_distances(self.data_dir, today_iso)
            _live_odds = _snapshot_live_odds(self.data_dir, today_iso)
            if _live_odds:
                _hydrated = 0
                for _r in races:
                    _prices = _live_odds.get(
                        (_norm_text(track), int(_r.race_number or 0))
                    ) or {}
                    if not _prices:
                        continue
                    for _run in _r.runners or []:
                        try:
                            _have = float(getattr(_run, "odds_decimal", 0) or 0)
                        except (ValueError, TypeError):
                            _have = 0.0
                        if _have > 1.0:
                            continue
                        _live = _live_odds_for(_prices, getattr(_run, "horse_name", ""))
                        if _live:
                            _run.odds_decimal = _live
                            _run.price_source = "market"
                            _hydrated += 1
                if _hydrated:
                    print(f"[ODDS] Hydrated {_hydrated} runner prices from the live snapshot for {track}")
            _bf_lines: Dict[int, str] = {}
            for _r in races:
                _key = (_norm_text(track), int(_r.race_number or 0))
                if _r.distance is None and _key in _dist_index:
                    _r.distance = _dist_index[_key]
                _bfr = _bf_index.get(_key, [])
                if _bfr:
                    _by_norm = {_norm_text(x.get("name", "")): x for x in _bfr}
                    _lines = []
                    for _run in _r.runners:
                        _nm = _run.horse_name if hasattr(_run, "horse_name") else str(_run)
                        _hit = _by_norm.get(_norm_text(_nm))
                        if _hit:
                            _lines.append(_bf_runner_brief(_hit))
                    if _lines:
                        _bf_lines[int(_r.race_number or 0)] = (
                            "BETFAIR FORM (summarise into reasoning):\n" + "\n".join(_lines[:14])
                        )
            if _bf_lines:
                print(f"[FORM] Attached Betfair enrichment to {len(_bf_lines)}/{len(races)} {track} races")

            # 2. Dispatch Parallel AI Analysis
            print(
                f"[LIST] Found {len(races)} races. Dispatching parallel AI analysis..."
            )
            prompts = []
            for r in races:
                _dist_hint = (
                    f"Race distance is {r.distance}m. "
                    if r.distance else
                    "Race distance is UNKNOWN — do not state any distance. "
                )
                _bf_ctx = _bf_lines.get(int(r.race_number or 0), "")
                # Prompt diet (Sep-2026: full asdict cards with 12-field
                # Betfair enrichment hit 9-14k tokens/call vs Groq's 8k TPM
                # ceiling → 413/429 spam + Gemini-fallback spend). The model
                # prices from name/odds/form/jockey/trainer — long prose
                # fields (verdict/comments/pedigree/owner) stay on the HUD,
                # out of the prompt. Slim card ≈ 60-70% smaller.
                _slim_race = _slim_race_for_prompt(r, track)
                _no_price = any(
                    run.get("odds") is None for run in _slim_race.get("runners", [])
                )
                _all_unpriced = all(
                    run.get("odds") is None for run in _slim_race.get("runners", [])
                )
                prompt = (
                    f"Analyze this single race for value: {json.dumps(_slim_race)}. "
                    f"Context: {track} Race {r.race_number}. {_dist_hint}"
                    + (_bf_ctx + " " if _bf_ctx else "") +
                    "Return ONLY valid JSON. Each value_bet MUST include these fields: "
                    "'horse' (string), 'edge_percent' (float, your edge = (est_prob - 1/odds) * 100), "
                    "'odds_decimal' (float), 'estimated_probability' (float 0-1), "
                    "'reasoning' (string, max 2 sentences). "
                    f"{{'race_number': {r.race_number}, 'summary': '...', 'value_bets': [...]}}"
                )
                if _no_price:
                    # A null price means no market exists for that runner. The
                    # model must not invent one (the old card handed it a flat
                    # 5.0 and it dutifully found +30% edges).
                    _price_rule = (
                        " 'odds': null means NO market price exists for that "
                        "runner. Never invent, estimate or assume a price; "
                        "never emit a value_bet for a runner whose odds are "
                        "null (too short a price is not a value bet)."
                    )
                    if _all_unpriced:
                        _price_rule += (
                            " This race has no prices at all: return an empty "
                            "value_bets list and a form-only summary."
                        )
                    prompt += _price_rule
                prompts.append(prompt)

            # Dispatch: date-scoped prompt cache first, then batched Groq
            # calls (6 races/call, JSON-array schema). Identical prompts
            # across morning/midday/chat re-pay nothing; batching cuts
            # request count ~6x (free-tier walls count requests first).
            from core_agent.core import llm_cache as _llm_cache

            _SCAN_MODEL = "scan-120b"
            _CHUNK = 6
            contents: List[Optional[str]] = [None] * len(races)
            pending_idx: List[int] = []
            for i, prompt in enumerate(prompts):
                hit = _llm_cache.get(self.data_dir, _SCAN_MODEL, prompt)
                if hit:
                    contents[i] = hit
                else:
                    pending_idx.append(i)

            async def _dispatch_chunk(idxs: List[int]) -> None:
                if len(idxs) == 1:
                    i = idxs[0]
                    try:
                        resp = await self.ai._call_kimi_parallel([prompts[i]])
                        text = resp[0].content if resp else ""
                    except Exception as e:
                        logger.warning(f"[SWARM] single call failed R{races[i].race_number}: {e}")
                        text = ""
                    contents[i] = text
                    if text:
                        _llm_cache.put(self.data_dir, _SCAN_MODEL, prompts[i], text)
                    return
                chunk_prompt = (
                    "Analyze EACH of the following races for value. "
                    "Return ONLY valid JSON: {\"races\": [{\"race_number\": N, "
                    "\"summary\": \"...\", \"value_bets\": [{\"horse\": \"...\", "
                    "\"edge_percent\": 0.0, \"odds_decimal\": 0.0, "
                    "\"estimated_probability\": 0.0, \"reasoning\": \"max 2 sentences\"}]}]}. "
                    "One entry per race, same order as given.\n\n"
                    + "\n\n--- RACE ---\n\n".join(prompts[j] for j in idxs)
                )
                cached = _llm_cache.get(self.data_dir, _SCAN_MODEL, chunk_prompt)
                if cached:
                    _assign_chunk(cached, idxs)
                    return
                try:
                    resp = await self.ai._call_kimi_parallel([chunk_prompt])
                    text = resp[0].content if resp else ""
                except Exception as e:
                    logger.warning(f"[SWARM] chunk call failed, falling back to singles: {e}")
                    text = ""
                if text and _assign_chunk(text, idxs):
                    _llm_cache.put(self.data_dir, _SCAN_MODEL, chunk_prompt, text)
                    return
                # Fallback: single calls for each race in the chunk.
                for j in idxs:
                    try:
                        r2 = await self.ai._call_kimi_parallel([prompts[j]])
                        t2 = r2[0].content if r2 else ""
                    except Exception:
                        t2 = ""
                    contents[j] = t2
                    if t2:
                        _llm_cache.put(self.data_dir, _SCAN_MODEL, prompts[j], t2)

            def _assign_chunk(text: str, idxs: List[int]) -> bool:
                """Map a chunk JSON response back onto races. False = retry singles."""
                try:
                    clean = text.replace("```json", "").replace("```", "").strip()
                    if "{" in clean:
                        clean = clean[clean.find("{"):clean.rfind("}") + 1]
                    data = json.loads(clean)
                    entries = data.get("races", [])
                    by_num = {}
                    for e in entries:
                        if isinstance(e, dict) and e.get("race_number") is not None:
                            by_num[int(e["race_number"])] = json.dumps(e)
                    ok = True
                    for j in idxs:
                        s = by_num.get(int(races[j].race_number or -1))
                        if s is None:
                            ok = False
                        contents[j] = s or ""
                    return ok
                except Exception:
                    return False

            for _s in range(0, len(pending_idx), _CHUNK):
                logger.info(f"[SWARM] Processing races chunk {_s // _CHUNK + 1}...")
                await _dispatch_chunk(pending_idx[_s:_s + _CHUNK])
                await asyncio.sleep(3)  # Increased throttle delay for 8GB RAM

            ai_responses = [
                type("R", (), {"content": contents[i] or ""})() for i in range(len(races))
            ]

            results = []
            for i, r in enumerate(races):
                analysis_result = ai_responses[i].content
                # Parse Insight
                try:
                    # Robust cleaning
                    clean_text = (
                        analysis_result.replace("```json", "")
                        .replace("```", "")
                        .strip()
                    )

                    # Emergency fix: if LLM returns Python-style dict with single quotes outside keys
                    if "'" in clean_text and '"' not in clean_text:
                        # Very basic heuristic to swap types for JSON feasibility
                        import ast

                        try:
                            # Convert python string liteal to dict then to json string
                            data_dict = ast.literal_eval(clean_text)
                            clean_text = json.dumps(data_dict)
                        except:
                            pass

                    if "{" in clean_text and "}" in clean_text:
                        clean_text = clean_text[
                            clean_text.find("{") : clean_text.rfind("}") + 1
                        ]

                    insight = json.loads(clean_text)
                except Exception as e:
                    print(f"[DEBUG] AI Parse failed for {track} R{r.race_number}: {e}")
                    insight = {
                        "race_number": r.race_number,
                        "summary": analysis_result,
                        "value_bets": [],
                    }

                _vbs = self._validate_value_bets(
                    insight.get("value_bets", []),
                    [run.horse_name for run in r.runners],
                )
                # No price, no edge. A selection on an unpriced runner is an
                # opinion with no market to beat — and the old flat-5.0
                # placeholder manufactured both at once (11 Dec 2026: 22 "value
                # bets" at 5.0, two at +30%/+21.7% edge, on a card no book had
                # priced). Runners keep their provenance so the report can say
                # "forecast" rather than imply a live quote.
                _runner_odds: Dict[str, float] = {}
                _runner_sources: Dict[str, Optional[str]] = {}
                for _run in r.runners or []:
                    try:
                        _o = float(getattr(_run, "odds_decimal", 0) or 0)
                    except (TypeError, ValueError):
                        _o = 0.0
                    _k = _norm_horse(getattr(_run, "horse_name", ""))
                    _runner_odds[_k] = _o
                    _runner_sources[_k] = getattr(_run, "price_source", None)
                _dropped_unpriced = [
                    str(vb.get("horse") or vb.get("name") or "")
                    for vb in _vbs
                    if _runner_odds.get(
                        _norm_horse(vb.get("horse") or vb.get("name") or ""), 0.0
                    ) <= 1.0
                ]
                if _dropped_unpriced:
                    print(
                        f"[ODDS] {track} R{r.race_number}: dropped "
                        f"{len(_dropped_unpriced)} selection(s) with no market "
                        f"price: {', '.join(_dropped_unpriced)}"
                    )
                _vbs = [
                    vb
                    for vb in _vbs
                    if _runner_odds.get(
                        _norm_horse(vb.get("horse") or vb.get("name") or ""), 0.0
                    ) > 1.0
                ]
                for vb in _vbs:
                    _src = _runner_sources.get(_norm_horse(vb.get("horse") or ""))
                    if _src:
                        vb["price_source"] = _src
                # Re-anchor selection odds on the live market price. Only when
                # this race actually has snapshot coverage: a race we cannot
                # price must not have its selections silently deleted.
                _prices = _live_odds.get(
                    (_norm_text(track), int(r.race_number or 0))
                ) or {}
                if _prices:
                    _vbs = _apply_live_odds(_vbs, _prices)

                _priced_runners = [k for k, v in _runner_odds.items() if v > 1.0]
                results.append(
                    {
                        "track": track,
                        # The meeting date of the card this race belongs to.
                        # TAB publishes the NEXT meeting early, so "today" is
                        # not a safe assumption (Nov-2026: Saturday's
                        # Kenilworth/Turffontein cards were published as
                        # today's and landed under "Today" on the board).
                        "meeting_date": getattr(r, "meeting_date", None),
                        "race_number": r.race_number,
                        "race_time": r.race_time,
                        "distance": r.distance,
                        "condition": r.track_condition,
                        "runners": [run.horse_name for run in r.runners],
                        # Empty and false when nobody priced the race: the
                        # report says so instead of printing an odds column.
                        "prices_available": bool(_priced_runners),
                        "price_sources": sorted(
                            {
                                _runner_sources.get(k)
                                for k in _priced_runners
                                if _runner_sources.get(k)
                            }
                        ),
                        "value_bets": _vbs,
                        "ai_insight": insight.get("summary", analysis_result),
                    }
                )

            return results
        finally:
            self._processing_tracks.remove(track_key)
            # We keep track_data_cache for the duration of the track session

    def _validate_value_bets(self, value_bets: List[Dict], valid_horses: List[str], max_per_race: int = 3) -> List[Dict]:
        """Cross-reference AI-generated value bets against actual scraped runners.
        Filters out hallucinated horse names using fuzzy matching.
        Caps at max_per_race top-edge selections (Oct-2026: uncapped lists put
        8 singles on one race — the whole field. At most 3 per race).

        Matching is done on a case/punctuation-insensitive key so a card that
        spells a runner in caps still accepts the model's sentence case — the
        old exact match deleted every such pick as "hallucinated".
        """
        validated = []
        canonical = {}
        for name in valid_horses or []:
            canonical.setdefault(_norm_horse(name), name)
        for vb in value_bets:
            horse = vb.get("horse") or vb.get("name") or vb.get("horse_name") or ""
            if not horse:
                continue
            key = _norm_horse(horse)
            if key in canonical:
                vb["horse"] = canonical[key]
                validated.append(vb)
                continue
            matches = difflib.get_close_matches(key, list(canonical), n=1, cutoff=0.6)
            if matches:
                vb["horse"] = canonical[matches[0]]
                validated.append(vb)
            else:
                print(f"[WARN] Rejected hallucinated horse '{horse}' — not in actual runners: {valid_horses}")
        def _edge(vb):
            try:
                e = float(vb.get("edge_percent") or vb.get("edge") or 0)
            except (ValueError, TypeError):
                e = 0.0
            return e * 100 if 0 < e < 1 else e
        validated.sort(key=_edge, reverse=True)
        if len(validated) > max_per_race:
            print(f"[CAP] Race capped at {max_per_race} selections "
                  f"({len(validated) - max_per_race} lowest-edge dropped)")
            validated = validated[:max_per_race]
        return validated

    async def _enrich_runners_from_pdf(
        self, races: List[ScrapedRace], track: str, date_str: str
    ) -> int:
        """Populate ScrapedRunner.form with PDF racecard comments from ChromaDB.

        For TAB-fallback tracks that lack Betway form data, this provides
        the AI with form_flag (X/XX = recent winner) and comment text
        scraped from the Computaform PDF and stored in vector memory.
        """
        if not self.memory or not self.memory._is_ready:
            return 0
        try:
            rows = self.memory.get_pdf_racecards(track=track, date=date_str)
            if not rows:
                return 0

            pdf_by_horse = {}
            for row in rows:
                m = row["metadata"]
                name = m.get("horse_name", "").strip().upper()
                if name:
                    pdf_by_horse[name] = row

            enriched = 0
            for race in races:
                for runner in race.runners:
                    key = runner.horse_name.strip().upper()
                    match = pdf_by_horse.get(key)
                    if not match:
                        import difflib
                        close = difflib.get_close_matches(
                            key, list(pdf_by_horse.keys()), n=1, cutoff=0.7
                        )
                        match = pdf_by_horse.get(close[0]) if close else None
                    if not match:
                        continue
                    m = match["metadata"]

                    if not runner.jockey:
                        j = m.get("jockey", "")
                        if j:
                            runner.jockey = j

                    if not runner.trainer:
                        t = m.get("trainer", "")
                        if t:
                            runner.trainer = t

                    comment = m.get("comment", "")
                    flag = m.get("form_flag", "")
                    hmr = m.get("hmr", 0)
                    cmr = m.get("cmr", 0)
                    forecast = m.get("forecast_odds_decimal", 0)
                    parts = []
                    if flag:
                        parts.append(f"[PDF: {flag}]")
                    if comment:
                        parts.append(comment)
                    ratings = []
                    if hmr:
                        ratings.append(f"HMR={hmr}")
                    if cmr:
                        ratings.append(f"CMR={cmr}")
                    if forecast:
                        ratings.append(f"Fcst={forecast}")
                    if ratings:
                        parts.append(f"[{' '.join(ratings)}]")
                    if parts:
                        extra = " | " + " ".join(parts)
                        if runner.form:
                            runner.form += extra
                        else:
                            runner.form = extra

                    # Fill an unpriced runner from Computaform's forecast.
                    # (Was ``in (0, 5.0)`` back when 5.0 stood in for "SP" —
                    # that placeholder is gone, and a real 5.0 price must never
                    # be overwritten by a forecast.)
                    if forecast and float(runner.odds_decimal or 0) <= 1.0:
                        runner.odds_decimal = float(forecast)
                        if not getattr(runner, "price_source", None):
                            runner.price_source = "tab_forecast"
                        logger.debug(
                            "[PDF] Filled odds for %s: unpriced -> %.1f (Computaform Fcst)",
                            runner.horse_name, float(forecast),
                        )

                    enriched += 1

            if enriched:
                logger.info(
                    "[PDF] Enriched %d runners with PDF comments for %s %s",
                    enriched, track, date_str,
                )
            return enriched
        except Exception as e:
            logger.warning("[PDF] Runner enrichment failed: %s", e)
            return 0

    async def _analyze_exotic_pools(self, all_results: Dict, pdf_races: Dict, tips_text: str = "", nr_names: Optional[Dict[tuple, set]] = None, snap_odds: Optional[Dict] = None) -> List[Dict]:
        """Extract pool structure from PDF leg_info and run AI exotic analysis."""
        import re
        nr_names = nr_names or {}

        # 1. Extract pool starts from PDF leg_info, falling back to standard SA layout
        pool_starts = {}
        if pdf_races:
            for rn, race_data in pdf_races.items():
                if not isinstance(race_data, dict):
                    continue
                leg = (race_data.get("leg_info") or "").upper()
                if not leg:
                    continue
                for kw, mk in [("BIPOT", "BI"), ("JACKPOT", "JP"), ("PICK6", "P6"), ("PA", "PA")]:
                    if kw not in leg:
                        continue
                    lm = re.search(rf'{kw}\s+LEG\s+(\d+)', leg)
                    if not lm:
                        continue
                    pn = mk if mk in ("PA", "P6") else f"{mk}{lm.group(1)}"
                    if pn not in pool_starts:
                        pool_starts[pn] = int(rn)

        # Fallback standard SA pool starts if PDF leg_info is absent.
        # Best source: the TAB Daily Tipping Sheet prints exact ranges
        # ("Bipot (1-6)") per meeting — beats conventions and leg_info.
        # NOTE: this method analyses ONE non-empty track. The caller loops
        # tracks so a play can never be stamped with another meeting's name
        # (Sep-2026: a Vaal Thursday card went out as "turffontein" via the
        # first-dict-key default this replaces).
        track_name = next((t for t, rs in all_results.items() if rs),
                          "South Africa")
        track_races = all_results.get(track_name, [])
        tips_starts = _tips_pool_starts(tips_text, track_name)
        if tips_starts:
            print(f"[EXOTIC] TAB sheet pool starts for {track_name}: {tips_starts}")
            pool_starts.update(tips_starts)
        total_races = len(track_races)
        from_pdf = bool(pool_starts)

        from core_agent.skills.exotics.builder import convention_pool_starts
        # Single shared TAB-standard table (PDF/TAB-sheet ranges win
        # when present) — kept in builder so both exotic paths agree.
        # Gap-fill (Oct-2026): Computaform leg_info routinely omits PA, so
        # an all-or-nothing fallback meant no PA ticket all day. Missing
        # families are backfilled from convention; declared starts are
        # never overridden.
        for _code, _start in convention_pool_starts(total_races).items():
            if _code not in pool_starts:
                pool_starts[_code] = _start
                print(f"[EXOTIC] Gap-filled missing pool {_code} starts R{_start} (convention)")

        # 2. Build full-card context from Betway data
        card_sections = []
        for t_name, track_results in all_results.items():
            if not track_results:
                continue
            card_sections.append(f"TRACK: {t_name}")
            for race in track_results:
                rn = race.get("race_number", "?")
                rt = race.get("race_time", "TBD")
                runners_list = race.get("runners", [])
                try:
                    _rn_int = int(rn)
                except (ValueError, TypeError):
                    _rn_int = -1
                _race_nrs = set()
                for (_cc, _rr), _names in nr_names.items():
                    if _rr == _rn_int and (_norm_text(t_name) in _cc or _cc in _norm_text(t_name)):
                        _race_nrs |= _names
                runner_names = []
                for r in runners_list:
                    _nm = (r if isinstance(r, str) else getattr(r, "horse_name", None) or (r.get("horse_name") or r.get("name") if isinstance(r, dict) else str(r)))
                    if _nm and _norm_text(_nm) in _race_nrs:
                        _nm = f"{_nm} (NR - scratched, do not select)"
                    runner_names.append(_nm)
                card_sections.append(f"\nRace {rn} ({rt}): {len(runners_list)} runners")
                card_sections.append(f"  Runners: {', '.join(runner_names[:16])}")

        pool_summary = ", ".join(f"{k} starts R{v}" for k, v in sorted(pool_starts.items()))
        card_context = (
            "=== FULL RACE CARD EXOTIC ANALYSIS ===\n"
            + "\n".join(card_sections)
            + f"\n\nPOOL LAYOUT: {pool_summary}\n\n"
            + "YOUR TASK: Generate exotic pool combinations for each declared pool. "
            + "Build EVERY declared pool in POOL LAYOUT above — Bipot, PA "
            + "(Place Accumulator), Pick 6, and ALL Jackpots. Omitting a "
            + "declared pool is a failure; a missing PA is the classic miss. "
            + "EXACT LEG COUNTS (any other count is invalid and discarded): "
            + "BIPOT 6 legs, PA 7 legs, PICK 6 six legs, JACKPOT 4 legs, "
            + "PICK 3 three consecutive races, single-race pools 1 leg. "
            + "For each leg, pick 2 to 4 selections, strongest first: one banker "
            + "plus up to 3 savers, chosen on horse quality, form, and "
            + "trainer/jockey strength. Build like a professional strategist, "
            + "not a lottery player: every leg must include a realistic anchor "
            + "(a favourite or value runner at short odds) and longshots are "
            + "savers only — never card a leg, let alone a whole ticket, made "
            + "up of outsiders alone. Horses marked (NR - scratched) are "
            + "non-runners — never select them in any leg. Short legs (clear standout) take fewer "
            + "selections, open handicaps take more — like a strategist sizing "
            + "a real permutation ticket, never the full field. "
            + "DOCTRINE (hard rules): "
            + "(1) A ticket dies in its thinnest leg — give the MURKIEST leg "
            + "(biggest competitive field, weakest read) one extra saver before "
            + "widening any other leg. "
            + "(2) Any horse flagged as value in the analysis MUST appear on "
            + "the ticket, displacing the weakest saver if needed. "
            + "SINGLE-RACE POOLS (Oct-2026 textbook): also construct where the "
            + "field qualifies — 12+ runners: QUARTET (box the chaos or float "
            + "1-2 bankers); 8-13 runners with a confident winner: TRIFECTA "
            + "Multi (banker 1st + 3-4 for 2nd/3rd); two-horse duels: EXACTA. "
            + "One PICK 3 on the most readable consecutive triple. Skip "
            + "single-race pools on small/uncompetitive fields. "
            + "Return ONLY valid JSON with this exact structure: "
            + '{"exotic_plays": [{"pool": "PICK 6", "legs": [4,5,6,7,8,9], '
            + '"combinations": [{"race": 4, "banker": "Horse 1", "savers": ["Horse 2", "Horse 3"]}], '
            + '"estimated_combinations": 8, "estimated_dividend": 15000.0, '
            + '"reasoning": "Strong anchor in Leg 1 with tactical savers in handicap legs."}]}'
        )

        # 3. Send to AI as single extra analysis call via Groq / Gemini (direct HTTP)
        try:
            import httpx
            groq_key = os.getenv("GROQ_API_KEY", "")
            raw = None

            if groq_key:
                # 120s: an 8-race card in + up to 2500 tokens out cannot fit
                # in 15s (Oct-2026: every exotic call timed out, silently
                # falling back to PDF-only boards all day).
                _payload = {
                    "model": "openai/gpt-oss-120b",
                    "messages": [{"role": "user", "content": card_context}],
                    "temperature": 0.2,
                    # 2500: the doctrine + single-race pools roughly
                    # doubled output size (Oct-2026: 1200 truncated the
                    # JSON, silently dropping every new pool type).
                    "max_tokens": 2500,
                    "response_format": {"type": "json_object"},
                }
                _headers = {"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"}
                resp = None
                async with httpx.AsyncClient(timeout=120.0) as client:
                    for _attempt in (1, 2):
                        try:
                            resp = await client.post(
                                "https://api.groq.com/openai/v1/chat/completions",
                                headers=_headers, json=_payload,
                            )
                        except Exception as _e:
                            print(f"[EXOTIC] Groq attempt {_attempt} transport failed: {_e}")
                            await asyncio.sleep(5 * _attempt)
                            continue
                        if resp.status_code == 200:
                            break
                        print(f"[EXOTIC] Groq attempt {_attempt} HTTP {resp.status_code}")
                        await asyncio.sleep(5 * _attempt)
                    else:
                        resp = None
                    if resp is not None and resp.status_code == 200:
                        data_json = resp.json()
                        raw = data_json.get("choices", [{}])[0].get("message", {}).get("content", "")
                    elif resp is not None:
                        print(f"[EXOTIC] Groq gave up (HTTP {resp.status_code}) — trying Gemini fallback")

            if not raw:
                raw = await self._gemini_exotic_fallback(card_context)

            if raw:
                clean = raw.replace("```json", "").replace("```", "").strip()
                if "{" in clean:
                    clean = clean[clean.find("{"):clean.rfind("}") + 1]
                data = json.loads(clean)
                plays = data.get("exotic_plays", [])
                valid_plays = []
                for p in plays:
                    p["_track"] = track_name
                    # Source tag: PDF-derived starts are authoritative, AI fills
                    # selections on top of them.
                    p["source"] = "pdf+ai" if from_pdf else "ai"
                    combos = p.get("combinations", [])
                    if combos and isinstance(combos, list) and isinstance(combos[0], dict) and "banker" in combos[0]:
                        # Strategist cap: at most 3 savers per leg (banker + 3
                        # = 4 selections max). Trims AI excess while keeping
                        # banker-first order.
                        for c in combos:
                            if isinstance(c, dict) and isinstance(c.get("savers"), list):
                                c["savers"] = [s for s in c["savers"] if not _is_number_selection(
                                    s.get("name") if isinstance(s, dict) else s)][:3]
                        # Recalculate true mathematical combinations
                        true_combos = 1
                        for c in combos:
                            s_cnt = len(c.get("savers", []))
                            true_combos *= max(1, 1 + s_cnt)
                        p["estimated_combinations"] = true_combos
                        if _play_has_real_names(p):
                            valid_plays.append(p)
                        else:
                            print(f"[EXOTIC] AI play '{p.get('pool')}' dropped: cloth-number selections, no horse names")
                if valid_plays:
                    valid_plays = _validate_exotic_layout(valid_plays, total_races)
                if valid_plays:
                    print(f"[EXOTIC] AI returned {len(valid_plays)} valid exotic play(s): "
                          f"{[p.get('pool') for p in valid_plays]}")
                    # Single-race top-up (Oct-2026): the main call demonstrably
                    # ignores single-race instructions (model compliance). A
                    # second FOCUSED call per qualifying race gets them built.
                    try:
                        from core_agent.skills.exotics.builder import race_suitability
                        _single = await self._analyze_single_race_pools(
                            groq_key, track_races, track_name, snap_odds)
                        for _sp in _single:
                            _sp["_track"] = track_name
                        valid_plays.extend(_single)
                    except Exception as _se:
                        print(f"[EXOTIC] Single-race top-up skipped: {_se}")
                    return valid_plays
        except Exception as e:
            print(f"[EXOTIC] AI exotic analysis skipped/failed: {e}")

        # Deterministic Fallback: Generate structured exotic permutations from race runners
        fallback_plays = []
        try:
            from core_agent.skills.exotics.builder import resolve_pool_legs

            for pool_code, start_race in pool_starts.items():
                matched_pool, num_legs = resolve_pool_legs(pool_code)
                
                legs_list = list(range(start_race, start_race + num_legs))
                combinations = []
                true_combos = 1
                pool_ok = True

                for r_num in legs_list:
                    r_info = next((r for r in track_races if r.get("race_number") == r_num), None)
                    r_runners = r_info.get("runners", []) if r_info else []
                    r_dist = (r_info or {}).get("distance")
                    # Scratched horses can't anchor or save a leg — skip them
                    # in fallback order (a NR banker would otherwise card a
                    # dead ticket, or shift every saver up a slot).
                    _leg_nrs = set()
                    for (_cc, _rr), _names in nr_names.items():
                        if _rr == r_num and (_norm_text(track_name) in _cc or _cc in _norm_text(track_name)):
                            _leg_nrs |= _names

                    def _get_name(idx, _nrs=_leg_nrs):
                        if idx < len(r_runners):
                            item = r_runners[idx]
                            if isinstance(item, str):
                                return item if not _is_number_selection(item) else None
                            if hasattr(item, "horse_name"):
                                name = item.horse_name
                                return name if name and not _is_number_selection(name) else None
                            if isinstance(item, dict):
                                name = item.get("horse_name") or item.get("name")
                                return name if name and not _is_number_selection(name) else None
                        return None

                    _ordered = [_get_name(_i) for _i in range(len(r_runners))]
                    _ordered = [_nm for _nm in _ordered
                                if _nm and _norm_text(_nm) not in _leg_nrs]
                    # Favourite-first: live snapshot odds beat card order so
                    # the balance guard sees honestly-anchored tickets.
                    _ordered = _order_names_by_live_odds(
                        _ordered, track_name, snap_odds)

                    def _get_name(idx):
                        return _ordered[idx] if idx < len(_ordered) else None

                    b_horse = _get_name(0)
                    if not b_horse:
                        # A pool without a real banker is meaningless — drop
                        # the whole pool rather than carding "#1 (Banker)".
                        pool_ok = False
                        break
                    # Strategist spread: more selections per leg on short
                    # pools, fewer on long ones so permutations stay sane
                    # (4 legs: up to 4/leg; 5-7 legs: up to 3; 8+: up to 2).
                    if num_legs <= 4:
                        max_sel = 4
                    elif num_legs <= 7:
                        max_sel = 3
                    else:
                        max_sel = 2
                    s_horses = []
                    for _si in range(1, max_sel):
                        _saver = _get_name(_si)
                        if _saver and _saver != b_horse and _saver not in s_horses:
                            s_horses.append(_saver)
                    combo = {
                        "race": r_num,
                        "banker": b_horse,
                        "savers": s_horses,
                    }
                    if r_dist:
                        combo["distance_m"] = r_dist
                    combinations.append(combo)
                    true_combos *= (1 + len(s_horses))

                if not pool_ok:
                    print(f"[EXOTIC] Pool '{matched_pool}' dropped: no named banker available")
                    continue
                fallback_plays.append({
                    "pool": matched_pool,
                    "legs": legs_list,
                    "combinations": combinations,
                    "estimated_combinations": true_combos,
                    "estimated_dividend": _pool_estimate_dividend(
                        matched_pool, legs_list
                    ),
                    "reasoning": f"Algorithmic coverage blueprint covering {num_legs} legs starting at Race {start_race}.",
                    "_track": track_name,
                    "source": "pdf" if from_pdf else "convention",
                })
            print(f"[EXOTIC] Generated {len(fallback_plays)} structured fallback exotic play(s)")
            return _validate_exotic_layout(fallback_plays, total_races)
        except Exception as e:
            print(f"[EXOTIC] Fallback exotic generation error: {e}")
            return []

    async def _analyze_single_race_pools(
        self, groq_key: str, track_races: List[Dict], track_name: str,
        snap_odds: Optional[Dict] = None,
    ) -> List[Dict]:
        """Focused single-race exotic call (Oct-2026): Quartet/Trifecta/
        Exacta/Pick-3 per qualifying race. The main call demonstrably ignores
        single-race instructions, so they get their own compact prompt.
        When the LLM call fails (scan-rush 429s), deterministic
        favourite-anchored tickets are built instead of returning nothing."""
        from core_agent.skills.exotics.builder import race_suitability

        def _names(runners):
            out = []
            for r in runners or []:
                n = (r if isinstance(r, str) else getattr(r, "horse_name", None)
                     or ((r.get("horse_name") or r.get("name")) if isinstance(r, dict) else str(r)))
                if n and "NR -" not in str(n):
                    out.append(str(n))
            return out

        quals = []
        for race in track_races or []:
            if not isinstance(race, dict):
                continue
            names = _names(race.get("runners", []))
            if len(names) < 4:
                continue
            suit = race_suitability({"runners": [{"name": n} for n in names]})
            if suit:
                quals.append((race.get("race_number", "?"), names, sorted(suit.keys())))
        if not quals:
            return []
        total = max([int(r) for q in quals for r in [q[0]] if str(r).isdigit()] + [0])
        lines = [f"Race {rn} ({len(names)} runners): {', '.join(names[:16])} | pools: {', '.join(pools)}"
                 for rn, names, pools in quals]
        prompt = (
            "Build SINGLE-RACE exotic tickets for these races. "
            "Quartet = 1st-4th exact (box/float in big fields); "
            "Trifecta = 1st-3rd exact (banker 1st + others for 2nd/3rd); "
            "Exacta = 1st-2nd exact (duels); "
            "Pick 3 = winners of 3 consecutive listed races. "
            "One banker + savers per ticket, NRs excluded (none listed). "
            "Return ONLY valid JSON: {\"exotic_plays\": [{\"pool\": \"TRIFECTA\", "
            "\"legs\": [7], \"combinations\": [{\"race\": 7, \"banker\": \"Horse\", "
            "\"savers\": [\"H2\", \"H3\"]}], \"estimated_dividend\": 500.0, "
            "\"reasoning\": \"...\"}]}\n\n"
            + "\n".join(lines)
        )
        try:
            import httpx
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                    json={"model": "openai/gpt-oss-120b",
                          "messages": [{"role": "user", "content": prompt}],
                          "temperature": 0.2, "max_tokens": 1500,
                          "response_format": {"type": "json_object"}},
                )
                if resp.status_code != 200:
                    print(f"[EXOTIC] Single-race call HTTP {resp.status_code}")
                    return _deterministic_single_race_plays(
                        quals, track_name, snap_odds, max(total, 1))
                raw = resp.json().get("choices", [{}])[0].get("message", {}).get("content", "")
                clean = raw.replace("```json", "").replace("```", "").strip()
                data = json.loads(clean[clean.find("{"):clean.rfind("}") + 1])
                plays = data.get("exotic_plays", []) or []
                valid = _validate_exotic_layout(plays, max(total, 1))
                print(f"[EXOTIC] Single-race top-up: {len(valid)} plays "
                      f"({[p.get('pool') for p in valid]})")
                return valid
        except Exception as e:
            print(f"[EXOTIC] Single-race top-up failed: {e}")
            return _deterministic_single_race_plays(
                quals, track_name, snap_odds, max(total, 1))

    async def _gemini_exotic_fallback(self, card_context: str) -> Optional[str]:
        """Gemini fallback when Groq gives up (Oct-2026: scan-rush 429s).
        Same prompt, gemini-2.5-flash (existing chain ID), JSON MIME mode.
        Returns raw content or None."""
        import httpx

        gemini_key = os.getenv("GEMINI_API_KEY", "")
        if not gemini_key:
            return None
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    "gemini-2.5-flash:generateContent?key=" + gemini_key,
                    headers={"Content-Type": "application/json"},
                    json={"contents": [{"parts": [{"text": card_context}]}],
                          "generationConfig": {"temperature": 0.2,
                                               "maxOutputTokens": 2500,
                                               "responseMimeType": "application/json"}},
                )
                if resp.status_code != 200:
                    print(f"[EXOTIC] Gemini fallback HTTP {resp.status_code}")
                    return None
                data = resp.json()
                parts = (data.get("candidates", [{}])[0].get("content", {})
                         .get("parts", []))
                text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                if text:
                    print("[EXOTIC] Gemini fallback produced content")
                return text or None
        except Exception as e:
            print(f"[EXOTIC] Gemini fallback failed: {e}")
            return None

    def _convert_race_data(self, scraped_race: ScrapedRace) -> tuple:
        """
        Convert scraped race data to analysis format

        Returns:
            (RaceCard, probability_estimates dict, reasoning_map dict)
        """
        runners = []
        probability_estimates = {}
        reasoning_map = {}
        raw_strengths = {}

        for sr in scraped_race.runners:
            # Parse form
            form_positions = []
            if sr.form:
                form_positions = parse_sa_form(sr.form)

            # Estimate probability from form
            est_prob, rating, reasoning = self.form_analyzer.estimate_win_probability(
                sr.horse_name,
                form_positions,
                target_track=scraped_race.track,
                target_distance=scraped_race.distance,
                track_condition=scraped_race.track_condition.lower(),
                field_size=len(scraped_race.runners),
            )
            # Collect uncapped strength for field-wide normalization
            raw_strengths[sr.horse_name] = self.form_analyzer.estimate_win_strength(
                sr.horse_name,
                form_positions,
                target_track=scraped_race.track,
                target_distance=scraped_race.distance,
                track_condition=scraped_race.track_condition.lower(),
                field_size=len(scraped_race.runners),
            )

            runner = Runner(
                horse_name=sr.horse_name,
                odds_decimal=sr.odds_decimal,
                odds_fractional=sr.odds_fractional,
                jockey=sr.jockey,
                trainer=sr.trainer,
                barrier=sr.barrier,
                weight=sr.weight,
                last_5_runs=form_positions if sr.form else None,
            )

            runners.append(runner)
            probability_estimates[sr.horse_name] = est_prob
            reasoning_map[sr.horse_name] = reasoning

        # Normalize per-horse estimates into a coherent distribution (sums to ~1.0)
        # so that edge = est_prob - 1/odds is a calibrated probability gap.
        if raw_strengths:
            normalized = FormAnalyzer.normalize_field(raw_strengths)
            for horse, prob in normalized.items():
                probability_estimates[horse] = round(prob, 4)

        # Apply LearningEngine adjustments to probability estimates
        if hasattr(self, 'learning') and self.learning:
            odds_map = {sr.horse_name: sr.odds_decimal for sr in scraped_race.runners}
            probability_estimates = self.learning.adjust_probabilities(
                probability_estimates,
                track=scraped_race.track,
                distance=scraped_race.distance,
                odds_map=odds_map,
            )

        race_card = RaceCard(
            track=scraped_race.track,
            race_number=scraped_race.race_number,
            race_time=scraped_race.race_time,
            distance=scraped_race.distance,
            track_condition=scraped_race.track_condition,
            runners=runners,
            race_class=scraped_race.race_class,
            prize_money=scraped_race.prize_money,
        )

        return race_card, probability_estimates, reasoning_map

    def _notify_value_bet(self, value_bet):
        """Send Telegram notification for a value bet (batched via digester)."""
        if not self.telegram or not self.digester:
            return

        try:
            icon = {
                "STRONG_VALUE": "🔥",
                "VALUE": "✅",
                "MARGINAL": "💛",
            }.get(value_bet.confidence, "📊")
            html = (
                f"{icon} <b>{value_bet.horse}</b> @ <b>{value_bet.track.title()}</b> "
                f"R{value_bet.race_number} ({value_bet.race_time})\n"
                f"💰 Odds: {value_bet.odds_decimal:.2f} | Edge: +{value_bet.edge_percent:.1f}%"
            )
            _fire_async(self.digester.push("value_bet", html))
        except Exception as e:
            print(f"[ERR] Failed to queue value bet notification: {e}")

    def place_bet(
        self,
        track: str,
        race_number: int,
        horse: str,
        odds: float,
        edge_percent: float,
        confidence: str,
        override_stake: Optional[float] = None,
        distance: Optional[int] = None,
        notify: bool = True,
    ) -> Optional[Dict]:
        """
        Place a bet through the bankroll governor

        Returns:
            Bet record if successful
        """
        # Calculate stake if not provided
        if override_stake:
            stake = override_stake
        else:
            sizing_balance = _stake_sizing_base(self.bankroll)
            # Use Kelly-based stake from analyzer (DSI-scaled via track/race,
            # odds-scaled cap via odds so longshots can't take full 5%).
            max_stake = self.bankroll.calculate_max_stake(
                edge_percent, track, race_number, odds=odds, balance=sizing_balance
            )
            stake = min(max_stake, sizing_balance * 0.05)

        # Paper mode has no loss limit of its own; give it a flat daily stake
        # cap (settings ``paper_daily_stake_cap``, R2,500 default) so a busy
        # multi-meeting card cannot stake several times the book in a day.
        stake = _paper_daily_stake_room(self.bankroll, stake)
        if stake <= 0:
            logger.info(
                "Bet skipped: paper daily ceiling reached (%s R%s)",
                track,
                race_number,
            )
            return None

        # Record the bet
        bet = self.bankroll.record_bet(
            track=track,
            race_number=race_number,
            horse=horse,
            odds=odds,
            stake=stake,
            edge_percent=edge_percent,
            confidence=confidence,
            distance=distance,
        )

        if bet:
            actual_stake = getattr(bet, "stake", stake)
            print(f"[OK] Bet recorded: {horse} @ {odds} for R{actual_stake:.2f}")

            # Notify (paper bets are labelled — Oct-2026: unlabeled PAPER
            # tickets celebrated as real money on alive night).
            if self.telegram and notify:
                _paper_tag = " 📝PAPER" if getattr(bet, "is_paper", False) else ""
                _fire_async(self.telegram.send_message(
                    f"[NOTE] <b>Bet Placed{_paper_tag}</b>\n\n"
                    f"🐎 {horse}\n"
                    f"[LOC] {track} R{race_number}\n"
                    f"💰 Odds: {odds} | Stake: R{actual_stake:.2f}\n"
                    f"[STATS] Edge: +{edge_percent}%"
                ))

        return asdict(bet) if bet else None

    def settle_bet(self, bet_id: str, won: bool, notes: str = "", placed: Optional[str] = None) -> Dict:
        """
        Settle a bet with result

        Returns:
            Updated bankroll state
        """
        success = self.bankroll.settle_bet(bet_id, won, notes=notes, placed=placed)

        if success:
            bet = next(b for b in self.bankroll._bets if b.bet_id == bet_id)
            # Wire to learning engine so ROI-by-track is populated from real results
            self.learning.record_result(
                track=bet.track,
                distance=bet.distance,
                odds=bet.odds,
                stake=bet.stake,
                won=won,
                actual_return=bet.actual_return or 0.0,
            )
            profit_loss = (bet.actual_return or 0) - bet.stake

            print(f"[OK] Bet settled: {bet.horse} - {'Won' if won else 'Lost'}")

            # Notify (dedupe-shared with the monitor sweep: without the
            # mark_notified guard every result posts twice, once with and
            # once without the settle ref — Sep-2026 dupes).
            if self.telegram:
                _notify = True
                if hasattr(self.bankroll, "mark_notified"):
                    _notify = self.bankroll.mark_notified(bet_id, won)
                if _notify:
                    _fire_async(self.telegram.send_bet_result(
                    horse=bet.horse,
                    track=bet.track,
                    race_number=bet.race_number,
                    won=won,
                    stake=bet.stake,
                    returns=bet.actual_return or 0,
                    profit_loss=profit_loss,
                ))

        status = self.get_bankroll_status()
        status["settled"] = success
        return status

    def get_bankroll_status(self) -> Dict:
        """Get current bankroll status"""
        return {
            "current_bankroll": self.bankroll.current_bankroll,
            "peak_bankroll": self.bankroll.peak_bankroll,
            "total_profit_loss": self.bankroll.total_profit_loss,
            "drawdown_percent": self.bankroll.drawdown_percent,
            "today_stats": asdict(self.bankroll.get_today_stats()),
            "open_bets": len(self.bankroll.get_open_bets()),
            "performance": self.bankroll.get_performance_summary(),
        }

    async def get_active_tracks(self) -> List[str]:
        """Return list of active SA track names from Betway."""
        races = await self.betway.get_races()
        return list(set(r.track for r in races))

    async def run_daily_scan(
        self, tracks: Optional[List[str]] = None,
        progress_callback: Optional[callable] = None,
        source: Optional[str] = None,
    ) -> Dict:
        """
        Run daily scan for all tracks and SAVE to memory for RAG grounding.
        Uses MAF Workflow (Scrape→Analyse→Bankroll→Notify) when agents are available,
        falls back to legacy scrape_and_analyze_track otherwise.
        """
        tracks = tracks or list(TRACKS.keys())

        # (i) source tag (Oct-2026): which scheduled job placed a ticket, so
        # "the daily scan picked X, the value scan picked Y" is answerable
        # from the ledger. Both Modal crons run the same CLI command, so the
        # two automatic paths are told apart by start hour (05:00 vs 09:30),
        # which matches the two real callers. Explicit `source` wins.
        if source is None:
            from datetime import timezone as _tz, timedelta as _td
            source = (
                "daily" if datetime.now(_tz(_td(hours=2))).hour < 8 else "value"
            )
        _scan_source = source

        from core_agent.core.correlation import bind as _bind_cid, new_id as _new_cid, tag as _tag

        _bind_cid(_new_cid("scan"))
        print("\n" + "=" * 60)
        print("STRIKE TIPS - Daily Racing Scan")
        print("=" * 60)
        print(f"[DATE] {datetime.now().strftime('%A, %d %B %Y')}")
        print(f"[LOC] Tracks: {', '.join(t.title() for t in tracks)}")
        print("=" * 60)

        # Start digester background loop if not already running
        if self.digester:
            await self.digester.start_async()

        # 1. Harvest Official PDF Tips FIRST
        from core_agent.skills.parsers.pdf_harvester import PDFHarvester

        pdf = PDFHarvester(memory=self.memory)
        pdf_res = await pdf.get_latest_racing_intelligence("Any", "Daily Tips")
        pdf_tips = pdf_res.get("parsed_tips", [])

        from core_agent.core.strike_brain import brain

        memory = brain.memory

        if memory and pdf_tips:
            today_str = date.today().isoformat()
            for tip in pdf_tips:
                memory.add_form_insight(
                    horse=f"Official_Tip_R{tip['race_number']}",
                    insight=f"OFFICIAL TAB TIP: For Race {tip['race_number']}, the official selection is {tip['selections']}.",
                    metadata={
                        "date": today_str,
                        "type": "official_tip",
                        "race": tip["race_number"],
                    },
                )
            print(f"  📜 {len(pdf_tips)} official PDF tips grounded in memory.")

        # Store PDF race data for exotic analysis
        pdf_races = pdf_res.get("races", {})

        # 1b. Proactively harvest Computaform SA PDFs for ALL tracks
        # Ensures ChromaDB has trainer/jockey/ratings data for every track
        # before per-track analysis runs.
        print(f"\n  📥 Pre-fetching Computaform PDFs for {len(tracks)} tracks...")
        for track in tracks:
            try:
                cf_res = await pdf.get_latest_racing_intelligence(track, "Computaform SA")
                if cf_res.get("runners"):
                    print(f"    ✓ {track.title()}: {len(cf_res['runners'])} runners cached")
                else:
                    print(f"    - {track.title()}: no PDF (off-day or unavailable)")
            except Exception as e:
                print(f"    ✗ {track.title()}: {e}")
        print(f"  [PDF] Computaform harvest complete.\n")

        # 2. Legacy fallback
        all_results = {}
        # Cards for meetings that are NOT today (TAB publishes the next
        # meeting weeks ahead). They must not feed today's value bets, picks
        # or auto-bets — but their exotics belong on the board under their
        # OWN date, not under "Today" (Nov-2026: Saturday's Kenilworth and
        # Turffontein cards were published as today's and every ticket was
        # labelled "Today").
        future_results = {}
        _today_iso = date.today().isoformat()
        total_value_bets = 0
        for i, track in enumerate(tracks):
            try:
                results = await self.scrape_and_analyze_track(track)
                _todays = [
                    r for r in (results or [])
                    if not (isinstance(r, dict) and r.get("meeting_date")
                            and str(r["meeting_date"])[:10] != _today_iso)
                ]
                _future = [
                    r for r in (results or [])
                    if (isinstance(r, dict) and r.get("meeting_date")
                        and str(r["meeting_date"])[:10] != _today_iso)
                ]
                all_results[track] = _todays
                if _future:
                    future_results[track] = _future
                    print(
                        f"[GATE] {track}: card is for "
                        f"{sorted({str(r['meeting_date'])[:10] for r in _future})} "
                        f"— kept for the exotics board, out of today's analysis"
                    )
                if results:
                    total_value_bets += sum(
                        len(r.get("value_bets", []))
                        for r in results
                        if isinstance(r, dict)
                    )
                if progress_callback:
                    await progress_callback(track, i + 1, len(tracks))
                if memory and results:
                    today_str = date.today().isoformat()
                    for race in results:
                        memory.add_form_insight(
                            horse=f"Track_{race['track']}_R{race['race_number']}",
                            insight=(
                                f"OFFICIAL RACE CARD: {race['track']} Race {race['race_number']} at {race['race_time']}. "
                                f"Condition: {race['condition']}. Runners: {race['runners']}."
                            ),
                            metadata={
                                "date": today_str,
                                "track": race["track"],
                                "type": "official_card",
                            },
                        )
            except Exception as e:
                print(f"[ERR] Error processing {track}: {e}")
                all_results[track] = []

        # Snapshot horse index (today's actual runners per course) for the
        # exotic phantom-meeting guard below. Reused for the HUD save.
        # Falls back to the odds monitor's pushed card when the direct
        # Betway fetch is blocked — see _fresh_market_snapshot. Fetched
        # BEFORE the meeting gates so they can use the card as well.
        _snapshot_for_gates: Dict = {"events": {}}
        _snapshot_from_cache = False
        try:
            _snapshot_for_gates, _snapshot_from_cache = (
                await _fresh_market_snapshot(self.betway)
            )
        except Exception as e:
            print(f"[GATE] Snapshot unavailable for exotic validation: {e}")

        # 2b. Future-meeting gate: TAB serves next-meeting cards early
        # (Thursday Vaal harvested on a Sunday) with placeholder times. Drop
        # any track Betfair proves isn't running today, before analysis,
        # exotics, bets, or history can touch it. When Betfair is blocked
        # (403) the live card proves it instead: a track missing from a card
        # that otherwise covers today is not racing (Nov-2026: the report
        # analysed six non-running SA tracks, all priced at a flat 5.0).
        try:
            _bf_dates = await _betfair_course_dates()
            all_results = _drop_meetings_not_running_today(
                all_results, _bf_dates, date.today().isoformat()
            )
            if not _bf_dates:
                all_results = _drop_meetings_absent_from_card(
                    all_results, _snapshot_for_gates, date.today().isoformat()
                )
        except Exception as e:
            print(f"[GATE] Meeting gate failed open: {e}")

        _snap_horses: Dict[str, set] = {}
        _snap_odds: Dict[str, Dict[str, float]] = {}
        _nr_names: Dict[tuple, set] = {}
        for _ev in (_snapshot_for_gates.get("events") or {}).values():
            if not isinstance(_ev, dict):
                continue
            _c = _norm_text(_ev.get("course", ""))
            try:
                _rn = int(_ev.get("raceNumber", _ev.get("race_number", -1)))
            except (ValueError, TypeError):
                _rn = -1
            for _r in (_ev.get("runners") or []):
                if isinstance(_r, dict):
                    _n = _norm_text(_r.get("name") or _r.get("outcomeName") or "")
                    if _n:
                        _snap_horses.setdefault(_c, set()).add(_n)
                        try:
                            _o = float(_r.get("odds"))
                        except (TypeError, ValueError):
                            _o = 0.0
                        if _o > 0:
                            _snap_odds.setdefault(_c, {})[_n] = _o
                        if _r.get("non_runner") or str(_r.get("odds", "")) == "NR":
                            if _rn > 0:
                                _nr_names.setdefault((_c, _rn), set()).add(_n)

        # 3. Exotic Analysis (uses PDF pool structure if available, else standard SA pool conventions)
        exotic_plays = []
        if all_results:
            print("\n[EXOTIC] Running exotic pool analysis across daily races...")
            _tips_text = str(pdf_res.get("raw_text", "") or "")
            for _tname, _traces in all_results.items():
                if not _traces:
                    continue
                try:
                    _plays = await self._analyze_exotic_pools(
                        {_tname: _traces}, pdf_races,
                        tips_text=_tips_text,
                        nr_names=_nr_names,
                        snap_odds=_snap_odds,
                    )
                except Exception as e:
                    print(f"[ERR] Exotic analysis failed for {_tname}: {e}")
                    _plays = []
                # TAB official picks alongside AI analysis: match official
                # blocks to plays by exact leg set.
                try:
                    _off = _tips_official_picks(_tips_text, _tname)
                    for _p in _plays or []:
                        _legs = set(_p.get("legs", []) or [])
                        for _pools in _off.values():
                            if set(_pools.keys()) == _legs and _legs:
                                _p["official"] = {str(r): list(c) for r, c in _pools.items()}
                                break
                except Exception as e:
                    print(f"[WARN] Official picks attach skipped: {e}")
                # Stamp each play with the meeting date of the card it came
                # from, so the board groups it under its own day (today's
                # card -> today, Saturday's card -> Saturday).
                _meet = sorted({
                    str(r.get("meeting_date"))[:10]
                    for r in (_traces or []) if isinstance(r, dict)
                    and r.get("meeting_date")
                })
                _meet_date = _meet[0] if _meet else ""
                if not _meet_date:
                    # The card does not say which day it belongs to. TAB's
                    # live feed does — it lists the meeting's own date (a
                    # Betway-served card carries no meeting_date at all, so
                    # Saturday's meeting looked like today's and every
                    # exotic ticket placed for it was dated today, which
                    # made it un-settleable: it would look for a card that
                    # never existed and expire with no verdict).
                    _meet_date = await _tab_meeting_date(_tname)
                for _p in _plays or []:
                    if isinstance(_p, dict):
                        _p["event_date"] = _meet_date or _today_iso
                        # False = the meeting's day is unknown, so no ticket
                        # may be placed for it (see the auto-bet guard).
                        _p["_meeting_known"] = bool(_meet_date)
                exotic_plays.extend(_plays or [])
            # Future meetings (TAB publishes the next card weeks ahead) get
            # their own tickets on the board, dated for the day they actually
            # run. They never reach today's value bets, picks or auto-bets.
            for _tname, _traces in (future_results or {}).items():
                if not _traces:
                    continue
                try:
                    _plays = await self._analyze_exotic_pools(
                        {_tname: _traces}, {},
                        tips_text="",
                        nr_names=_nr_names,
                        snap_odds=_snap_odds,
                    )
                except Exception as e:
                    print(f"[ERR] Future exotic analysis failed for {_tname}: {e}")
                    _plays = []
                _meet = sorted({
                    str(r.get("meeting_date"))[:10]
                    for r in (_traces or []) if isinstance(r, dict)
                    and r.get("meeting_date")
                })
                _meet_date = _meet[0] if _meet else _today_iso
                for _p in _plays or []:
                    if isinstance(_p, dict):
                        _p["event_date"] = _meet_date
                exotic_plays.extend(_plays or [])
            # Single choke point for BOTH exotics_latest.json and the auto-bet
            # placement below (guards, jurisdiction, dividend, distance).
            exotic_plays = _finalise_exotic_plays(
                exotic_plays, all_results, _snap_horses, _snap_odds, _nr_names,
                today_iso=_today_iso,
            )
            if exotic_plays:
                print(f"[EXOTIC] Found {len(exotic_plays)} exotic play(s)")
                if self.telegram:
                    try:
                        await self.telegram.send_exotic_plays(exotic_plays)
                    except Exception as e:
                        print(f"[ERR] Failed to send exotic alert: {e}")

        # Save exotic plays (empty or populated) to keep UI state in sync
        try:
            exotic_file = os.path.join(self.data_dir, "exotics_latest.json")
            if exotic_plays:
                merged = _merge_exotic_history(
                    self.data_dir, date.today().isoformat(), exotic_plays
                )
            else:
                # Empty scan must NEVER wipe future-dated plays — serve history.
                merged = _read_exotic_history(self.data_dir)
            with open(exotic_file, "w") as f:
                json.dump(merged, f, indent=2, default=str)
        except Exception as e:
            print(f"[WARN] Failed to save exotics_latest.json: {e}")

        if self.telegram:
            try:
                await self.telegram.send_daily_tips(all_results)
            except Exception as e:
                print(f"[ERR] Failed to send daily summary: {e}")

            # Send individual value bet notifications via Telegram based on settings
            try:
                settings_path = os.path.join(self.data_dir, "settings.json")
                telegram_enabled = True
                priority_only = False

                if os.path.exists(settings_path):
                    with open(settings_path) as f:
                        settings = json.load(f)
                    telegram_enabled = settings.get("telegramEnabled", True)
                    priority_only = settings.get("valueBetAlerts", False)

                if telegram_enabled:
                    for track, races in all_results.items():
                        for race in races:
                            if not isinstance(race, dict):
                                continue
                            for vb in race.get("value_bets", []):
                                horse = vb.get("horse") or ""
                                if not horse:
                                    continue
                                raw_edge = vb.get("edge_percent") or vb.get("edge") or vb.get("estimated_edge") or 0
                                edge = float(raw_edge)
                                if 0 < edge < 1:
                                    edge *= 100

                                # Filter for priority alerts (edge >= 15.0%) if configured
                                if priority_only and edge < 15.0:
                                    continue

                                raw_odds = vb.get("odds_decimal") or vb.get("offered_odds") or vb.get("bookmaker_odds") or vb.get("odds") or 2.0
                                odds = float(raw_odds)

                                # Calculate advised stake using Half-Kelly for the notification
                                max_stake = self.bankroll.calculate_max_stake(
                                    edge, track, race.get("race_number"), odds=odds
                                )
                                advised_stake = min(max_stake, self.bankroll.current_bankroll * 0.05)

                                # Determine confidence category
                                confidence = "STRONG_VALUE" if edge >= 15.0 else "VALUE" if edge >= 8.0 else "MARGINAL"

                                # Same delusion gate as placement: insane edges
                                # must never reach Telegram either.
                                try:
                                    _sane = self.bankroll.is_sane_edge(edge, odds)
                                except Exception:
                                    _sane = True
                                if not _sane:
                                    print(f"[AUTO-BET] Alert suppressed (delusional edge {edge}% @ {odds}): {horse}")
                                    continue

                                await self.telegram.send_value_bet(
                                    horse=horse,
                                    track=track,
                                    race_number=race.get("race_number", 0),
                                    race_time=race.get("race_time", "TBD"),
                                    odds=odds,
                                    edge_percent=edge,
                                    stake=advised_stake,
                                    confidence=confidence,
                                    reasoning=vb.get("reasoning", "Value detected by AI model analysis."),
                                    ref=_tag().strip("[]"),
                                    is_paper=bool(getattr(self.bankroll, "is_paper_mode", False)),
                                )
            except Exception as e:
                print(f"[ERR] Failed to send individual value bet alerts: {e}")

        output_file = os.path.join(
            self.data_dir, f"daily_scan_{date.today().isoformat()}.json"
        )
        with open(output_file, "w") as f:
            json.dump(all_results, f, indent=2, default=str)

        # D1 memory mirror: push today's official cards so search_past_races
        # stays fresh (the old writer died ~Jun-2026 and D1 froze). Best
        # effort — a failed push never breaks the scan.
        try:
            from core_agent.core.cf_push import push_insight

            _today = date.today().isoformat()
            for _trk, _races in (all_results or {}).items():
                for _rc in (_races or []):
                    if not isinstance(_rc, dict):
                        continue
                    _rn = _rc.get("race_number", 0)
                    _runners = _rc.get("runners", []) or []
                    _names = [
                        r if isinstance(r, str) else (
                            getattr(r, "horse_name", None)
                            or ((r.get("horse_name") or r.get("name")) if isinstance(r, dict) else str(r))
                        )
                        for r in _runners
                    ]
                    await push_insight(
                        doc_id=f"card-{_today}-{str(_trk).lower()}-r{_rn}",
                        horse=f"Track_{_trk}_R{_rn}",
                        content=(
                            f"OFFICIAL RACE CARD: {_trk} Race {_rn} at "
                            f"{_rc.get('race_time', 'TBD')}. "
                            f"Condition: {_rc.get('condition', '?')}. "
                            f"Runners: {_names}."
                        ),
                        insight_type="official_card",
                        track=str(_trk),
                        race_number=_rn,
                        date=_today,
                    )
        except Exception as e:
            print(f"[WARN] D1 card mirror skipped: {e}")

        # Save raw Betway snapshot for the HUD dashboard (reuse the gate
        # fetch when fresh so the scan costs one snapshot, not two).
        # Goes through write_market_snapshot: the raw dump used to overwrite
        # the monitor's pruned card with every finished race of the morning.
        # When the gate used the monitor's own card there is nothing to save —
        # rewriting it would restamp the monitor's data as a fresh scan.
        try:
            snapshot = _snapshot_for_gates
            if snapshot.get("events") and not _snapshot_from_cache:
                from core_agent.core.snapshot_writer import write_market_snapshot

                saved = write_market_snapshot(snapshot, source="daily_scan")
                print(f"[OK] Saved market snapshot ({len(saved.get('events', {}))} live events)")
            elif _snapshot_from_cache:
                print("[GATE] Market snapshot left as the monitor wrote it "
                      "(scan reused the pushed card)")
        except Exception as e:
            print(f"[WARN] Could not save market snapshot: {e}")

        if _prometheus_enabled:
            try:
                gateway_url = os.getenv("PROMETHEUS_PUSHGATEWAY", "localhost:9091")
                push_to_gateway(
                    gateway_url, job="strike_tips_daily_scan", registry=REGISTRY
                )
            except Exception:
                pass

        # Auto-bet: place bets for qualifying value bets from daily scan
        auto_bets_placed = 0
        exotic_bets_placed = 0
        auto_skipped = {"no_horse": 0, "edge": 0, "odds": 0, "governor": 0}
        try:
            settings_path = os.path.join(self.data_dir, "settings.json")
            if os.path.exists(settings_path):
                with open(settings_path) as f:
                    settings = json.load(f)
                if settings.get("auto_bet_enabled", False):
                    min_edge = float(settings.get("auto_bet_min_edge", 5.5))
                    for track, races in all_results.items():
                        for race in races:
                            if not isinstance(race, dict):
                                continue
                            # Skip races where all value-bet odds are 5.0 placeholder (phantom value)
                            vb_odds = [
                                float(vb.get("odds_decimal", 0) or 0)
                                for vb in race.get("value_bets", [])
                            ]
                            real_vb_odds = [o for o in vb_odds if o > 0]
                            if real_vb_odds and all(o == 5.0 for o in real_vb_odds):
                                logger.info(
                                    "Auto-bet skip %s R%d: all value-bet odds are 5.0 placeholder",
                                    track, race.get("race_number", 0),
                                )
                                continue
                            for vb in race.get("value_bets", []):
                                horse = vb.get("horse") or ""
                                if not horse:
                                    auto_skipped["no_horse"] += 1
                                    continue
                                raw_edge = vb.get("edge_percent") or vb.get("edge") or vb.get("edge_percentage") or vb.get("estimated_edge") or 0
                                edge = float(raw_edge)
                                if 0 < edge < 1:
                                    edge *= 100
                                if edge < min_edge:
                                    auto_skipped["edge"] += 1
                                    continue
                                odds = resolve_auto_bet_odds(vb)
                                if odds is None:
                                    auto_skipped["odds"] += 1
                                    logger.info(
                                        "Auto-bet skip %s R%s: no bettable market odds for %s",
                                        track, race.get("race_number", 0), horse,
                                    )
                                    continue
                                # Punter's form budget: hot streaks earn more
                                # tickets, cold streaks tighten. Stakes stay
                                # cautious regardless.
                                _ok_budget, _budget_why = self.bankroll.within_budget()
                                if not _ok_budget:
                                    auto_skipped["budget"] = auto_skipped.get("budget", 0) + 1
                                    logger.info("Auto-bet skip %s: %s", horse, _budget_why)
                                    continue
                                bet = self.place_bet(
                                    horse=horse,
                                    track=track,
                                    race_number=race.get("race_number", 0),
                                    odds=odds,
                                    edge_percent=edge,
                                    confidence="AUTO",
                                )
                                if bet:
                                    auto_bets_placed += 1
                                else:
                                    # Governor wall / duplicate / cap — place_bet logs why.
                                    auto_skipped["governor"] += 1

                    # Auto-bet exotic plays
                    if exotic_plays:
                        ticket_cost = float(settings.get("exotic_ticket_cost", 1.2))

                        def _meeting_started(_track: str, _legs: list) -> bool:
                            """True when any leg of this pool has already run.

                            Supersede safety (Oct-2026): replacing an earlier
                            ticket after its races have started could void a
                            winner that simply has not settled yet. Unreadable
                            off time => assume started, so we never supersede.
                            """
                            from datetime import timezone, timedelta
                            from core_agent.core.adaptive_odds_monitor import (
                                _parse_race_off_time,
                            )
                            _sast = timezone(timedelta(hours=2))
                            _now = datetime.now(_sast)
                            _races = all_results.get(_track) or []
                            _want = {int(x) for x in _legs if str(x).isdigit()}
                            _seen = False
                            for _r in _races:
                                try:
                                    _rn = int(_r.get("race_number"))
                                except (TypeError, ValueError):
                                    continue
                                if _rn not in _want:
                                    continue
                                _raw = (
                                    _r.get("race_time") or _r.get("time")
                                    or _r.get("start_time") or ""
                                )
                                _off = (
                                    _parse_race_off_time(str(_raw), _now)
                                    if _raw else None
                                )
                                if _off is None:
                                    return True
                                _seen = True
                                if _off <= _now:
                                    return True
                            return False if _seen else True

                        for play in exotic_plays:
                            pool = play.get("pool", "UNKNOWN")
                            legs = play.get("legs", [])
                            combos = play.get("combinations", [])
                            estimated_div = play.get("estimated_dividend")
                            if not isinstance(estimated_div, (int, float)) or estimated_div <= 0:
                                estimated_div = _pool_estimate_dividend(play.get("pool"), legs)
                            play_track = play.get("_track", list(all_results.keys())[0])
                            if not combos:
                                continue
                            # A ticket for a LATER meeting (TAB publishes the
                            # next card weeks ahead) stays on the board under
                            # its own date, but the bankroll never bets it:
                            # the tote program for that meeting is not open
                            # yet, and a ticket dated today could only ever
                            # settle against the wrong day's card.
                            _play_date = str(play.get("event_date") or "")[:10]
                            if not play.get("_meeting_known", True):
                                # The meeting's day is unknown, so no date can
                                # be trusted on the ticket. Placing one would
                                # produce a ticket that can never settle
                                # (Nov-2026: 22 tickets dated today for
                                # Thursday/Friday/Saturday meetings).
                                print(
                                    f"[AUTO-BET] Skipped {pool} @ {play_track}: "
                                    f"the meeting's date is unknown"
                                )
                                continue
                            if _play_date and _play_date != _today_iso:
                                print(
                                    f"[AUTO-BET] Skipped {pool} @ {play_track}: "
                                    f"the meeting is on {_play_date}, not today"
                                )
                                continue
                            bet = self.bankroll.record_exotic_bet(
                                track=play_track,
                                pool_type=pool,
                                pool_legs=legs,
                                combinations=combos,
                                ticket_cost=ticket_cost,
                                estimated_dividend=estimated_div,
                                supersede=not _meeting_started(play_track, legs),
                                source=_scan_source,
                            )
                            if bet:
                                exotic_bets_placed += 1

                    # Visibility: one telemetry line per scan so Live Ops shows
                    # WHY nothing was placed (Sep-2026: silent 0-single days).
                    try:
                        from core_agent.core.telemetry import emit
                        emit(
                            "governor",
                            f"🎯 Auto-bet: {auto_bets_placed} single(s) + {exotic_bets_placed} exotic(s) "
                            f"| skipped edge {auto_skipped['edge']}, odds {auto_skipped['odds']}, "
                            f"governor/dupe {auto_skipped['governor']}, budget {auto_skipped.get('budget', 0)}, "
                            f"no-horse {auto_skipped['no_horse']}",
                        )
                    except Exception:
                        pass

                    if auto_bets_placed or exotic_bets_placed or any(auto_skipped.values()):
                        msg = f"🤖 <b>Daily Scan Auto-Bets</b>\n\n"
                        if auto_bets_placed:
                            msg += f"Placed {auto_bets_placed} value bet(s)\n"
                        if exotic_bets_placed:
                            msg += f"Placed {exotic_bets_placed} exotic play(s)\n"
                        skipped_total = sum(auto_skipped.values())
                        if skipped_total:
                            msg += (
                                f"Skipped {skipped_total} "
                                f"(edge {auto_skipped['edge']}, odds {auto_skipped['odds']}, "
                                f"governor/dupe {auto_skipped['governor']}, "
                                f"budget {auto_skipped.get('budget', 0)})"
                            )
                        print(
                            f"[AUTO-BET] Placed {auto_bets_placed} win + {exotic_bets_placed} exotic bets "
                            f"| skipped: {auto_skipped}"
                        )
                        if self.telegram:
                            await self.telegram.send_message(msg)
        except Exception as e:
            print(f"[ERR] Auto-bet placement failed: {e}")

        print(
            f"\n[OK] Scan complete! Found {total_value_bets} value bets across all tracks"
        )
        return {
            "date": date.today().isoformat(),
            "tracks_scanned": len(tracks),
            "total_value_bets": total_value_bets,
            "auto_bets_placed": auto_bets_placed,
            "results": all_results,
        }

    def _build_uk_single_race_exotics(
        self, track: str, races: List[Dict], jurisdiction: Optional[str] = None
    ) -> List[Dict]:
        """UK single-race exotics (Forecast/Tricast) for one meeting.

        UK meetings do not carry SA's multi-leg tote pools (Bipot/PA/Pick 6),
        but they do offer single-race Forecast (exacta) and Tricast (trifecta)
        at essentially every meeting. Built deterministically from the card so
        UK punters see something on the exotics tab instead of nothing. Marked
        analysis-only (no money moves) until a real UK pool feed is wired.

        ``jurisdiction`` is the TAB manifest's own region for the meeting and
        beats the track-name guess: tracks missing from the league's canonical
        map resolve to "OTHER", which the HUD filter hides (Nov-2026:
        Huntingdon and Catterick tickets were built but invisible).
        """
        plays: List[Dict] = []
        if not races or len(races) < 2:
            return plays
        jur = (jurisdiction or _jurisdiction_for_track(track) or "UK").upper()

        for race in races:
            try:
                rn_int = int(race.get("race_number"))
            except (ValueError, TypeError):
                continue
            runners = [str(r) for r in (race.get("runners") or []) if r]
            if len(runners) < 3:
                continue
            vbs = race.get("value_bets") or []
            anchors = [vb.get("horse") for vb in vbs if isinstance(vb, dict) and vb.get("horse")]
            banker = anchors[0] if anchors else runners[0]
            savers = (anchors[1:3] if len(anchors) > 1 else runners[1:3])
            if not savers:
                savers = runners[1:3]
            anchor_odds = None
            for vb in vbs:
                if not isinstance(vb, dict) or str(vb.get("horse") or "") != str(banker):
                    continue
                try:
                    anchor_odds = float(
                        vb.get("odds_decimal") or vb.get("odds") or 0
                    ) or None
                except (TypeError, ValueError):
                    anchor_odds = None
                break

            # Tricast (trifecta): banker 1st + 2 savers for 2nd/3rd.
            plays.append({
                "pool": "TRIFECTA",
                "legs": [rn_int],
                "combinations": [{"race": rn_int, "banker": banker, "savers": list(savers)}],
                "estimated_combinations": 1 + len(savers),
                "estimated_dividend": _pool_estimate_dividend(
                    "TRIFECTA", [rn_int], len(runners), anchor_odds
                ),
                "reasoning": "UK single-race tricast (Forecast/Tricast) — analysis only.",
                "_track": track,
                "source": "uk-single-race",
                "jurisdiction": jur,
            })
            # Forecast (exacta): banker + 1 saver.
            plays.append({
                "pool": "EXACTA",
                "legs": [rn_int],
                "combinations": [{"race": rn_int, "banker": banker, "savers": [savers[0]]}],
                "estimated_combinations": 2,
                "estimated_dividend": _pool_estimate_dividend(
                    "EXACTA", [rn_int], len(runners), anchor_odds
                ),
                "reasoning": "UK single-race forecast (exacta) — analysis only.",
                "_track": track,
                "source": "uk-single-race",
                "jurisdiction": jur,
            })

        # One Pick 3 on the first three consecutive races.
        triple: List[int] = []
        for race in races:
            try:
                triple.append(int(race.get("race_number")))
            except (ValueError, TypeError):
                pass
            if len(triple) == 3:
                break
        if len(triple) == 3 and triple[1] == triple[0] + 1 and triple[2] == triple[1] + 1:
            combos = []
            _fields: List[int] = []
            for rn_int in triple:
                race = next((r for r in races if int(r.get("race_number", 0) or 0) == rn_int), None)
                runners = [str(r) for r in ((race or {}).get("runners") or []) if r]
                banker = runners[0] if runners else "—"
                combos.append({"race": rn_int, "banker": banker, "savers": runners[1:3]})
                _fields.append(len(runners))
            plays.append({
                "pool": "PICK 3",
                "legs": triple,
                "combinations": combos,
                "estimated_combinations": 3 * 3 * 3,
                "estimated_dividend": _pool_estimate_dividend(
                    "PICK 3", triple, max(_fields) if _fields else None
                ),
                "reasoning": "UK single-race Pick 3 — analysis only.",
                "_track": track,
                "source": "uk-single-race",
                "jurisdiction": jur,
            })
        return plays

    def _region_paper_staking_config(self) -> tuple:
        """``(auto_bet_enabled, auto_bet_min_edge)`` for UK/IRE paper staking."""
        import json as _json
        import os as _os

        enabled, min_edge = True, 5.5
        try:
            settings_path = _os.path.join(self.data_dir, "settings.json")
            if _os.path.exists(settings_path):
                with open(settings_path) as f:
                    _settings = _json.load(f)
                enabled = bool(_settings.get("auto_bet_enabled", True))
                min_edge = float(_settings.get("auto_bet_min_edge", 5.5) or 5.5)
        except Exception as e:
            print(f"[WARN] Could not read staking settings: {e}")
        return enabled, min_edge

    def _stake_region_paper_bets(
        self,
        all_results: Dict,
        jurisdictions: Optional[Dict[str, str]] = None,
    ) -> Dict[tuple, float]:
        """Stake the UK/IRE leg of a region scan as paper tickets.

        Dec-2026 user decision: the UK/IRE leg is no longer analysis-only. It
        used to be appended to ``bet_history.json`` by hand with ``stake: 0.0``
        ("UK paper value bet (analysis only)"), which bypassed the governor and
        the daily cap — so every UK ticket showed R0.00 and returned R0.00,
        and the Telegram alert said "Analysis only — not staked."

        Each flag now goes through ``place_bet`` like an SA auto-bet: sized from
        the real bankroll's Kelly cap, trimmed by the shared paper daily ceiling
        (R2,500), gated by the same edge/delusion/duplicate checks, and stamped
        ``is_paper`` so no real money moves. Stakes are R100-R190 per ticket on
        the current book, well inside the R2,500 day.

        The USA leg stays analysis-only by decision: it is reported, never
        staked and never recorded (no R0 tickets).

        Args:
            all_results: meeting -> analysed races, as returned by the scan.
            jurisdictions: optional meeting -> manifest region map. Meetings
                absent from the map fall back to ``_jurisdiction_for_track``.

        Returns:
            ``{(track_lower, race_number, horse_lower): stake}`` for every bet
            that was actually placed. A missing key means "not staked", which
            is exactly what the alert must then say.
        """
        if getattr(self, "bankroll", None) is None:
            print("[REGION] No bankroll manager — UK/IRE value bets will not be staked")
            return {}

        # Only the UK/IRE leg moves money (paper). Everything else in a
        # multi-region scan (USA, AUS, ...) is reported, never recorded.
        recordable = {"UK", "IRE", "GB"}
        jur_by_track = {
            str(k).strip().lower(): str(v or "").upper()
            for k, v in (jurisdictions or {}).items()
        }

        _enabled, min_edge = self._region_paper_staking_config()
        if not _enabled:
            print(
                "[REGION] auto_bet_enabled is off — UK/IRE value bets "
                "are reported but not staked"
            )
            return {}
        placed: Dict[tuple, float] = {}
        total_staked = 0.0
        staked = 0
        refused = 0
        skipped_regions = set()
        for track, races in (all_results or {}).items():
            jur = jur_by_track.get(str(track).strip().lower()) or _jurisdiction_for_track(track)
            if jur not in recordable:
                skipped_regions.add(jur or "OTHER")
                continue
            for race in (races or []):
                if not isinstance(race, dict):
                    continue
                try:
                    rn_int = int(race.get("race_number"))
                except (ValueError, TypeError):
                    rn_int = 0
                if rn_int <= 0:
                    continue
                # Phantom-value guard, same as the SA auto-bet path: a field
                # priced entirely at the old 5.0 placeholder is not a market.
                _vb_odds = [
                    float(vb.get("odds_decimal") or vb.get("odds") or 0)
                    for vb in (race.get("value_bets") or [])
                    if isinstance(vb, dict)
                ]
                _real = [o for o in _vb_odds if o > 0]
                if _real and all(o == 5.0 for o in _real):
                    print(f"[REGION] {track} R{rn_int}: all odds are 5.0 placeholder — not staked")
                    continue
                for vb in (race.get("value_bets") or []):
                    if not isinstance(vb, dict):
                        continue
                    horse = str(vb.get("horse") or "").strip()
                    if not horse:
                        continue
                    try:
                        edge = float(vb.get("edge_percent") or vb.get("edge") or 0)
                    except (ValueError, TypeError):
                        edge = 0.0
                    if 0 < edge < 1:
                        edge *= 100
                    if edge < min_edge:
                        refused += 1
                        continue
                    odds = resolve_auto_bet_odds(vb)
                    if odds is None:
                        refused += 1
                        print(f"[REGION] {track} R{rn_int}: no bettable odds for {horse} — not staked")
                        continue
                    bet = self.place_bet(
                        track=str(track),
                        race_number=rn_int,
                        horse=horse,
                        odds=odds,
                        edge_percent=edge,
                        confidence=str(vb.get("confidence") or "VALUE"),
                        distance=race.get("distance"),
                        # The per-bet value alert carries the stake; a second
                        # "Bet Placed" message for the same horse is noise.
                        notify=False,
                    )
                    if not bet:
                        # Governor wall / duplicate / daily cap — logged there.
                        refused += 1
                        continue
                    stake = float(bet.get("stake") or 0.0)
                    if stake <= 0:
                        refused += 1
                        continue
                    placed[(str(track).strip().lower(), rn_int, horse.lower())] = stake
                    # Annotate the analysed value bet so the digest can show
                    # the ticket size next to the price (additive field only).
                    vb["stake_placed"] = stake
                    vb["is_paper"] = True
                    total_staked += stake
                    staked += 1

        if staked:
            print(
                f"[LEDGER] Staked {staked} UK/IRE paper bet(s) totalling "
                f"R{total_staked:.2f} (shared R2,500 daily cap)"
            )
        if refused:
            print(f"[LEDGER] {refused} UK/IRE value bet(s) left unstaked (edge/odds/governor/cap)")
        if skipped_regions:
            print(
                "[LEDGER] Analysis-only regions not recorded (no paper row): "
                + ", ".join(sorted(skipped_regions))
            )
        return placed

    def _meetings_including_snapshot(
        self, meetings: List[Dict], regions: List[str]
    ) -> List[Dict]:
        """Manifest meetings plus the meetings today's live card proves exist.

        The TAB manifest only carries the meetings TAB publishes a sheet for
        (today: Belmont Park and Gulfstream Park for the USA). The monitor's
        card also carries Fair Grounds, Woodbine, Charles Town, Mountaineer,
        Remington and Turfway — all priced — so a USA scan that trusted the
        manifest alone covered 2 of 8 meetings. Every added entry comes from a
        race on the snapshot: no meeting is ever invented.
        """
        import json as _json
        import os as _os

        try:
            from core_agent.skills.league.regions import region_of
        except Exception:
            return meetings
        want = {str(r).upper() for r in regions}
        try:
            with open(_os.path.join(self.data_dir, "market_snapshot_latest.json")) as f:
                snap = _json.load(f)
        except Exception:
            return meetings
        today_iso = date.today().isoformat()
        # Same day proof the race reader uses: an event's own absolute stamp
        # first, else the snapshot's write stamp. A snapshot left over from
        # yesterday proves nothing about today, so its meetings are never added
        # (the local snapshot on this host is exactly that case).
        snap_day = _snapshot_sast_day(snap)
        out = list(meetings)
        have = [
            (str(m.get("region") or "").upper(), _norm_text(m.get("meeting")))
            for m in out
        ]
        added = 0
        for ev in (snap.get("events") or {}).values():
            if not isinstance(ev, dict) or ev.get("isFinished"):
                continue
            day = str(ev.get("race_day") or ev.get("bf_event_date") or "")[:10]
            if day:
                if day != today_iso:
                    continue
            elif snap_day != today_iso:
                continue
            course = str(ev.get("course") or ev.get("en") or "").split(":")[-1].strip()
            if not course:
                continue
            code = str(region_of(course) or "OTHER").upper()
            codes = {"UK", "IRE"} if code == "UK_IE" else {code}
            if not (codes & want):
                continue
            key = _norm_text(course)
            # Same venue under another name: the manifest slugs a meeting
            # ("gulfstream_park") while the card uses the venue ("Gulfstream").
            if any(
                reg in codes and k and (key == k or key in k or k in key)
                for reg, k in have
            ):
                continue
            out.append({
                "meeting": course,
                "region": "UK" if code == "UK_IE" else code,
                "date": today_iso.replace("-", "."),
                "tag": "snapshot",
                "path": "",
            })
            have.append((("UK" if code == "UK_IE" else code), key))
            added += 1
        if added:
            print(
                f"[REGION] Added {added} live-card meeting(s) the TAB manifest "
                f"does not name"
            )
        return out

    async def run_region_scan(
        self,
        regions: List[str],
        progress_callback: Optional[callable] = None,
        min_edge: float = 5.0,
        max_per_race: int = 2,
    ) -> Dict:
        """Region scan (Oct-2026 international work): today's TAB-manifest
        meetings for the given regions (e.g. ["UK", "IRE"]) — never a
        brute-force sweep. Stage 2: Europe digest + individual value alerts
        (same Telegram format/gates as SA, stake shown 0.00 paper). NO
        auto-bets, NO placement, NO memory writes (SA RAG stays clean).

        Quality gates: value flags below min_edge are dropped and each race
        keeps only its top max_per_race flags — uncalibrated international
        edges over-flag otherwise (Oct-2026: 135 flags on 5 meetings).
        """
        from core_agent.skills.parsers.tab_content import (
            fetch_manifest,
            meetings_for_regions,
        )
        from datetime import timedelta, timezone

        _scan_time = datetime.now(
            timezone(timedelta(hours=2))
        ).strftime("%d %b %Y, %H:%M SAST")
        print("\n" + "=" * 60)
        print("STRIKE TIPS - Regional Scan: " + ",".join(regions))
        print("=" * 60)
        manifest = await fetch_manifest()
        meetings = meetings_for_regions(manifest, regions)
        # The TAB manifest names only the meetings it publishes a sheet for
        # (today: Belmont Park + Gulfstream Park in the USA). The monitor's own
        # card also carries Fair Grounds, Woodbine, Charles Town, Mountaineer,
        # Remington and Turfway, all priced. Add those so a USA scan covers the
        # card the HUD actually shows instead of two meetings.
        meetings = self._meetings_including_snapshot(meetings, regions)
        print(f"[REGION] {len(meetings)} meetings for {regions} (manifest + live card)")
        all_results: Dict[str, List[Dict]] = {}
        for i, m in enumerate(meetings):
            name = m["meeting"]
            try:
                races = await self.scrape_and_analyze_track(name)
                # Report order must follow the card: the live feeds return
                # races in event-insertion order (Ascot R1,R2,R3,R6,R4,R5).
                races = [r for r in (races or []) if isinstance(r, dict)]

                def _race_num_key(_r: Dict) -> tuple:
                    try:
                        _n = int(_r.get("race_number") or 0)
                    except (TypeError, ValueError):
                        _n = 0
                    return (0, _n) if _n > 0 else (1, 0)

                races.sort(key=_race_num_key)
                # Quality gate: floor + top-N per race (uncalibrated edges).
                # Keep the best below-floor flag as metadata so the digest can
                # say "0 matched ≥5% (best +4.2% R2 Big Win)" instead of a bare
                # "no value found".
                for race in races:
                    vbs = race.get("value_bets", []) or []
                    kept = []
                    _below = []
                    for vb in vbs:
                        if not isinstance(vb, dict):
                            continue
                        try:
                            _e = float(vb.get("edge_percent") or vb.get("edge") or 0)
                        except (ValueError, TypeError):
                            continue
                        if 0 < _e < 1:
                            _e *= 100
                        if _e >= min_edge:
                            kept.append(vb)
                        elif _e > 0:
                            _below.append((_e, vb))
                    kept.sort(key=lambda vb: float(
                        vb.get("edge_percent") or vb.get("edge") or 0),
                        reverse=True)
                    race["value_bets"] = kept[:max_per_race]
                    if _below:
                        _best_e, _best_vb = max(_below, key=lambda pair: pair[0])
                        race["below_floor_best"] = {
                            "horse": (
                                _best_vb.get("horse")
                                or _best_vb.get("name")
                                or _best_vb.get("horse_name")
                                or ""
                            ),
                            "edge_percent": round(_best_e, 2),
                            "odds_decimal": (
                                _best_vb.get("odds_decimal")
                                or _best_vb.get("odds")
                            ),
                        }
                        race["below_floor_count"] = len(_below)
                    else:
                        race.pop("below_floor_best", None)
                        race.pop("below_floor_count", None)
                # Oct-2026: always record the meeting, even when the scrape
                # returns nothing. Omitting it here meant a totally-failed
                # meeting (provider quota → empty response) never reached the
                # digest at all — the Europe report showed 1 of 5 meetings.
                all_results[name] = races or []
                if progress_callback:
                    await progress_callback(name, i + 1, len(meetings))
            except Exception as e:
                print(f"[ERR] Region scan {name}: {e}")
                all_results[name] = []
        total_value_bets = sum(
            len(r.get("value_bets", []))
            for races in all_results.values()
            for r in races if isinstance(r, dict)
        )
        print(f"\n[OK] Region scan complete! {total_value_bets} value bets, "
              f"{len(all_results)} meetings")
        # The manifest knows each meeting's region for real; use it so a track
        # absent from the league's canonical map cannot land on "OTHER" and
        # vanish from the HUD's jurisdiction filter. Built here (not later) so
        # the ledger guard below judges each meeting the same way the HUD does.
        _region_by_track = {
            str(m.get("meeting", "")).strip().lower(): str(m.get("region") or "").upper()
            for m in meetings
        }
        # Stake the UK/IRE value bets as paper tickets (Dec-2026: the leg is no
        # longer analysis-only). Real Kelly sizing, shared R2,500 daily cap, the
        # governor's edge/duplicate gates — and no real money, because paper
        # mode stamps every row. USA stays analysis-only: reported, never staked.
        _staked_by_bet: Dict[tuple, float] = {}
        try:
            _staked_by_bet = self._stake_region_paper_bets(
                all_results, jurisdictions=_region_by_track
            )
        except Exception as e:
            print(f"[WARN] UK/IRE paper staking failed: {e}")
        # A UK/IRE flag that kept its ≥5.0% scan floor but sits under the
        # paper-stake gate (5.5% by default) is a watch-list candidate, not a
        # ticket. Mark it so the digest says so instead of leaving the reader
        # to wonder why "3 selections" produced no paper stake.
        _, _stake_min_edge = self._region_paper_staking_config()
        for _track, _races in all_results.items():
            _jur = (
                _region_by_track.get(str(_track).strip().lower())
                or _jurisdiction_for_track(_track)
                or ""
            )
            if _jur not in ("UK", "IRE", "GB"):
                continue
            for _race in _races or []:
                if not isinstance(_race, dict):
                    continue
                for _vb in _race.get("value_bets", []) or []:
                    if not isinstance(_vb, dict):
                        continue
                    try:
                        _e = float(_vb.get("edge_percent") or _vb.get("edge") or 0)
                    except (ValueError, TypeError):
                        _e = 0.0
                    if 0 < _e < 1:
                        _e *= 100
                    try:
                        _placed_now = float(_vb.get("stake_placed") or 0.0)
                    except (ValueError, TypeError):
                        _placed_now = 0.0
                    if _e < _stake_min_edge and _placed_now <= 0:
                        _vb["watchlist_only"] = True
        # Persist the regional card's off-times for the settlement tracker.
        # result_tracker cannot see a UK/IRE race in the SA market snapshot or
        # the SA daily scan, so its off-time gate failed closed and every
        # paper bet waited until the next morning to settle (Dec-2026). The
        # sidecar is merged, not overwritten: two regional scans on one day
        # must both survive.
        try:
            _times_path = os.path.join(
                self.data_dir, f"region_scan_{date.today().isoformat()}.json"
            )
            _times: Dict[str, Dict[str, str]] = {}
            if os.path.exists(_times_path):
                try:
                    with open(_times_path) as _f:
                        _existing = json.load(_f)
                    if isinstance(_existing, dict):
                        _times = {
                            str(k): dict(v)
                            for k, v in _existing.items()
                            if isinstance(v, dict)
                        }
                except Exception:
                    _times = {}
            for _tname, _races in (all_results or {}).items():
                for _r in _races or []:
                    if not isinstance(_r, dict):
                        continue
                    _rt = str(_r.get("race_time") or _r.get("time") or "").strip()
                    if ":" not in _rt:
                        continue
                    try:
                        _rn = int(_r.get("race_number"))
                    except (TypeError, ValueError):
                        continue
                    _times.setdefault(str(_tname), {})[str(_rn)] = _rt[:5]
            if _times:
                _tmp = _times_path + ".tmp"
                with open(_tmp, "w") as _f:
                    json.dump(_times, _f, indent=2)
                    _f.flush()
                    os.fsync(_f.fileno())
                os.replace(_tmp, _times_path)
                print(
                    f"[REGION] Wrote off-times for {len(_times)} meeting(s) to "
                    f"{os.path.basename(_times_path)}"
                )
        except Exception as e:
            print(f"[WARN] Region off-time sidecar failed: {e}")
        # UK single-race exotics (Forecast/Tricast) — restore visibility on
        # the exotics tab. Jurisdiction set per play; finalised through the
        # same choke point so SA guards apply correctly (non-SA passes).
        try:
            exotic_plays: List[Dict] = []
            for _track, _races in all_results.items():
                if not _races:
                    continue
                # Forecast/Tricast is a UK/IRE single-race bet type with UK
                # wording. A USA meeting has no such pool here, so building
                # one for it would put a false "UK tricast" on the exotics tab.
                _jur = _region_by_track.get(str(_track).strip().lower()) or ""
                if _jur not in ("UK", "IRE", "GB"):
                    continue
                exotic_plays.extend(
                    self._build_uk_single_race_exotics(
                        _track,
                        _races,
                        jurisdiction=_jur,
                    )
                )
            if exotic_plays:
                exotic_plays = _finalise_exotic_plays(
                    exotic_plays, all_results, {}, {}, {}
                )
            if exotic_plays:
                merged = _merge_exotic_history(
                    self.data_dir, date.today().isoformat(), exotic_plays
                )
                exotic_file = os.path.join(self.data_dir, "exotics_latest.json")
                with open(exotic_file, "w") as f:
                    json.dump(merged, f, indent=2, default=str)
                print(f"[EXOTIC] UK single-race: {len(exotic_plays)} play(s)")
        except Exception as e:
            print(f"[WARN] UK exotic build/save failed: {e}")
        if self.telegram:
            # One scan can now cover more than Europe (USA was added Dec-2026),
            # so the digest is titled for what it actually contains instead of
            # calling a Gulfstream card "Europe".
            _codes = {str(r).upper() for r in regions}
            _title = (
                "Europe Intelligence Report"
                if _codes <= {"UK", "IRE", "GB"}
                else "International Intelligence Report"
            )
            try:
                await self.telegram.send_daily_tips(
                    all_results,
                    title=_title,
                    scan_time=_scan_time,
                    min_edge=min_edge,
                    stake_min_edge=_stake_min_edge,
                )
            except Exception as e:
                print(f"[ERR] Europe report send failed: {e}")
            # Individual value alerts. UK/IRE flags were staked above, so the
            # alert carries the stake that was actually placed and says so —
            # "Analysis only — not staked" is now only true for the legs that
            # really are analysis-only (USA) or that the governor/cap refused.
            try:
                _sp = os.path.join(self.data_dir, "settings.json")
                _te, _po = True, False
                if os.path.exists(_sp):
                    with open(_sp) as _f:
                        _s = json.load(_f)
                    _te = _s.get("telegramEnabled", True)
                    _po = _s.get("valueBetAlerts", False)
                if _te:
                    for _track, _races in all_results.items():
                        _jur2 = (
                            _region_by_track.get(str(_track).strip().lower())
                            or _jurisdiction_for_track(_track)
                            or "INTL"
                        )
                        for _race in _races:
                            if not isinstance(_race, dict):
                                continue
                            for _vb in _race.get("value_bets", []) or []:
                                _horse = _vb.get("horse") or ""
                                if not _horse:
                                    continue
                                _edge = float(_vb.get("edge_percent") or _vb.get("edge") or 0)
                                if 0 < _edge < 1:
                                    _edge *= 100
                                if _po and _edge < 15.0:
                                    continue
                                try:
                                    _odds = float(
                                        _vb.get("odds_decimal") or _vb.get("odds") or 0
                                    )
                                except (ValueError, TypeError):
                                    _odds = 0.0
                                if _odds <= 1.0:
                                    # Never alert a price we do not have. The
                                    # old 2.0 sentinel invented a 50% implied
                                    # chance and a fake edge.
                                    continue
                                _conf = "STRONG_VALUE" if _edge >= 15.0 else "VALUE" if _edge >= 8.0 else "MARGINAL"
                                try:
                                    _rn2 = int(_race.get("race_number") or 0)
                                except (ValueError, TypeError):
                                    _rn2 = 0
                                _stake2 = float(
                                    _staked_by_bet.get(
                                        (str(_track).strip().lower(), _rn2, str(_horse).lower()),
                                        0.0,
                                    )
                                    or 0.0
                                )
                                _reason2 = _vb.get("reasoning") or (
                                    f"{_jur2} value flag."
                                    if _stake2 > 0
                                    else f"{_jur2} value flag (analysis only — not staked)."
                                )
                                await self.telegram.send_value_bet(
                                    horse=_horse, track=_track,
                                    race_number=_rn2,
                                    race_time=_race.get("race_time", "TBD"),
                                    odds=_odds, edge_percent=_edge, stake=_stake2,
                                    confidence=_conf,
                                    reasoning=_reason2,
                                    # UK/IRE keep the established "EUR-" reference
                                    # (Europe); a USA alert is tagged for what it
                                    # is so the two never read alike.
                                    ref=f"{'EUR' if _jur2 in ('UK', 'IRE', 'GB') else _jur2[:3]}-{_track[:3].upper()}",
                                    is_paper=True,
                                )
            except Exception as e:
                print(f"[ERR] Europe individual alerts failed: {e}")
        return {
            "date": date.today().isoformat(),
            "scanned_at": _scan_time,
            "min_edge": min_edge,
            "stake_min_edge": _stake_min_edge,
            "regions": regions,
            "meetings_scanned": len(all_results),
            "total_value_bets": total_value_bets,
            "results": all_results,
        }

    def generate_report(self, report_date: Optional[str] = None) -> str:
        """Generate daily report for a date (default: today).

        The 07:00 morning recap passes yesterday's ISO date.
        """
        return self.bankroll.generate_daily_report(report_date=report_date)

    async def evaluate_race(
        self,
        track: str,
        race_number: int,
        horse_probabilities: Optional[Dict[str, float]] = None,
    ) -> Dict:
        """Evaluate a specific race for value opportunities."""
        if not horse_probabilities:
            # 🛡️ Recursion Check: If we're already processing this track, don't trigger another full scrape_and_analyze
            today_iso = date.today().isoformat()
            track_key = f"{track}_{today_iso}"

            if track_key in self._processing_tracks:
                # Try to get from cache if it exists, otherwise return a wait/busy message
                if track_key in self._track_data_cache:
                    races = self._track_data_cache[track_key]
                    for race in races:
                        if race.race_number == race_number:
                            return {
                                "status": "DATA_READY",
                                "message": f"Data for {track} R{race_number} is available. Suggesting analysis on cached card.",
                                "race_card": asdict(race),
                            }
                return {
                    "status": "BUSY",
                    "message": f"Track {track} is currently under analysis. Please wait 10 seconds.",
                }

            results = await self.scrape_and_analyze_track(track)
            for race in results:
                if race.get("race_number") == race_number:
                    return {
                        "status": (
                            "VALUE_FOUND" if race.get("value_bets") else "NO_VALUE"
                        ),
                        "top_selection": (
                            race["value_bets"][0] if race.get("value_bets") else None
                        ),
                        "all_selections": race.get("value_bets", []),
                        "insight": race.get("ai_insight", ""),
                    }
            return {
                "status": "NO_VALUE",
                "message": f"Race {race_number} at {track} not found",
            }

        # If they ARE provided (e.g. from an LLM estimate), run the edge analyzer
        # This part requires creating a temporary RaceCard
        # For simplicity, we'll use the existing analyzer logic
        from core_agent.skills.race_analysis.analyzer import RaceCard, Runner

        # We'd need actual odds here, but we'll assume current market odds if possible
        # For now, return a placeholder or use form-based estimates
        return {"status": "ANALYSIS_COMPLETE", "track": track, "race": race_number}

    async def get_odds_snapshot(self, track: Optional[str] = None) -> Dict:
        """Get the latest odds snapshot for a track or all tracks."""
        snapshot_path = os.path.join(self.data_dir, "market_snapshot_latest.json")
        if os.path.exists(snapshot_path):
            try:
                with open(snapshot_path, "r") as f:
                    data = json.load(f)
                    if track:
                        # Filter for specific track if provided
                        return {track: data.get(track, [])}
                    return data
            except Exception as e:
                logger.error(f"Error reading odds snapshot: {e}")

        return {"status": "no_snapshot_available"}

    async def verify_race_event(self, track: str, race_num: int) -> bool:
        """Verify if a specific race is scheduled for today via Betway."""
        logger.info(f"Verifying race {race_num} at {track}")
        try:
            races = await self.betway.get_races()
            for race in races:
                if track.lower() in race.track.lower() and race.race_number == race_num:
                    return True
            return False
        except Exception as e:
            logger.error(f"Error verifying race {race_num} at {track}: {e}")
            return False

    async def close(self):
        """Clean up resources"""
        if self.digester:
            await self.digester.stop()
        if _PENDING_TG_TASKS:
            await asyncio.gather(*_PENDING_TG_TASKS, return_exceptions=True)
            _PENDING_TG_TASKS.clear()
        await self.scraper.close()
        if self.telegram:
            await self.telegram.close()


async def main_async():
    """CLI interface"""
    parser = argparse.ArgumentParser(
        description="Strike Tips - SA Horse Racing Intelligence"
    )
    parser.add_argument(
        "command",
        choices=["scan", "track", "bet", "settle", "status", "report", "chat"],
        help="Command to run",
    )
    parser.add_argument("--track", "-t", help="Track name (for track command)")
    parser.add_argument("--region", help="Region filter for scan (e.g. UK,IRE) — manifest-only meetings")
    parser.add_argument("--date", "-d", help="Date (YYYY-MM-DD)")
    parser.add_argument("--horse", help="Horse name (for bet command)")
    parser.add_argument("--race", "-r", type=int, help="Race number")
    parser.add_argument("--odds", type=float, help="Odds (for bet command)")
    parser.add_argument("--edge", type=float, help="Edge percent (for bet command)")
    parser.add_argument("--stake", type=float, help="Stake amount (optional)")
    parser.add_argument("--bet-id", help="Bet ID (for settle command)")
    parser.add_argument(
        "--won", action="store_true", help="Bet won (for settle command)"
    )
    parser.add_argument("--no-telegram", action="store_true", help="Disable Telegram")

    args = parser.parse_args()

    # Initialize Strike Tips
    strike = StrikeTips(enable_telegram=not args.no_telegram)

    try:
        if args.command == "scan":
            if getattr(args, "region", None):
                regions = [r.strip().upper() for r in args.region.split(",") if r.strip()]
                result = await strike.run_region_scan(regions)
            else:
                result = await strike.run_daily_scan()
            print(json.dumps(result, indent=2, default=str))

        elif args.command == "track":
            if not args.track:
                print("[ERR] --track required")
                sys.exit(1)
            result = await strike.scrape_and_analyze_track(args.track, args.date)
            print(json.dumps(result, indent=2, default=str))

        elif args.command == "bet":
            if not all([args.track, args.race, args.horse, args.odds]):
                print("[ERR] --track, --race, --horse, --odds required")
                sys.exit(1)

            result = strike.place_bet(
                track=args.track,
                race_number=args.race,
                horse=args.horse,
                odds=args.odds,
                edge_percent=args.edge or 0,
                confidence="VALUE",
                override_stake=args.stake,
            )
            print(json.dumps(result, indent=2, default=str))

        elif args.command == "settle":
            if not args.bet_id:
                print("[ERR] --bet-id required")
                sys.exit(1)

            result = strike.settle_bet(args.bet_id, args.won)
            print(json.dumps(result, indent=2, default=str))

        elif args.command == "status":
            result = strike.get_bankroll_status()
            print(json.dumps(result, indent=2, default=str))

        elif args.command == "report":
            print(strike.generate_report())

        elif args.command == "chat":
            print("\n Strike Tips AI - Interactive Mode")
            print("=" * 50)
            print("Type 'exit' or 'quit' to end session.")

            from core_agent.agent.providers.task_router import TaskRouter
            router = TaskRouter()

            while True:
                try:
                    user_input = input("\n> ").strip()
                    if user_input.lower() in ["exit", "quit"]:
                        break
                    if not user_input:
                        continue

                    messages = [
                        {"role": "system", "content": "You are Strike Tips AI, expert horse racing analyst."},
                        {"role": "user", "content": user_input},
                    ]
                    print("\n[AI] ", end="", flush=True)
                    async for chunk in router.stream(messages, None, None):
                        print(chunk, end="", flush=True)
                    print()
                except KeyboardInterrupt:
                    break
                except Exception as e:
                    print(f"[ERR] Chat error: {e}")

    finally:
        await strike.close()


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
