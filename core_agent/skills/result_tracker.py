"""
Result Tracker - Auto-settle open bets using search service (DDGS + direct SA scraper).
Uses fuzzy matching on horse names with date fallback (today → yesterday → no date).
"""

import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from html import unescape as _html_unescape
from typing import Any, Dict, List, Optional, Tuple

from core_agent.skills.settlement_diagnostics import record_pending as _record_pending

logger = logging.getLogger("result-tracker")

# South Africa has no daylight saving — fixed UTC+2, safe without tzdata.
_SAST = timezone(timedelta(hours=2))

# Words that generic snippets use around results ("1st choice", "the
# favourite won") but which are never actual horse names on their own.
# _extract_race_winner must reject single-word captures from this set —
# otherwise any snippet settles the bet LOST against a phantom winner.
_NON_NAME_WORDS = frozenset({
    "choice", "choices", "favourite", "favourites", "favorite", "favorites",
    "pick", "picks", "tip", "tips", "selection", "selections", "nap", "nb",
    "each", "way", "double", "treble", "yankee", "lucky", "patent", "trixie",
    "outsider", "longshot", "banker", "saver", "field", "rest", "others",
    "rival", "rivals", "danger", "dangers", "threat", "contender", "winner",
    "winners", "winning", "won", "first", "second", "third", "placed",
    "horse", "horses", "runner", "runners", "race", "races", "track",
    "south", "africa", "result", "results",
})

# Prose words that open a LOCATION, not a horse name. `_extract_race_winner`
# matches "1st <words>" in scraped text, so a line like "…finishes 1st at
# Belmont Stakes" captured the phrase "at Belmont Stakes" as if it were a
# winner (Nov-2026: that string — from a 2022 US reprint — settled Vaal R5
# LOST six minutes after the tip, four hours before the off). Rejecting the
# capture is the safe direction: the worst case is a bet that stays PENDING.
_LEADING_PROSE_WORDS = frozenset({
    "at", "in", "on", "from", "by", "for", "with", "of", "to", "the",
    "a", "an", "and", "but", "after", "before", "behind", "ahead",
})

# Grace period after scheduled off-time before a race counts as runnable for
# settlement (results need time to publish).
OFF_TIME_GRACE_MINUTES = 15


# Max age for AUTO-settlement. Older PENDING bets are left alone for manual
# review: settling a week-old bet against yesterday's results for the same
# track+race number would usually settle the WRONG race (usually as LOST).
MAX_SETTLE_AGE_DAYS = 3

# Singles get their finishing position from ATR ("this exists for the losers").
# ATR is Fastly-challenged from every egress we have, so a loser single could
# never be proven LOST and sat PENDING until the age cap expired it (Oct-2026:
# Vaal Hat's Queen / Astrophile stuck 2 days). Raceform is plain HTTP and
# carries the FULL field with positions, so it backs the ATR lookup for any
# day still inside the archive window.
RACEFORM_PLACING_MAX_AGE_DAYS = 21

# A failed Raceform fetch is cached only briefly: one transient timeout used to
# poison that URL for the whole container lifetime, turning a single blip into a
# day of "no_results". Retry after this many seconds.
RACEFORM_FAIL_RETRY_SECS = 120

# Exotics get a wider window than singles: the Raceform archive
# (/horse-racing-results/{track}/{date}, plain HTTP, no CF challenge) serves
# SA meetings by exact date ~2 weeks back, so a historical ticket is only
# ever scored against ITS OWN race day. Beyond this bound no source can prove
# that day anymore — the ticket is expired/deferred for manual review, never
# guessed.
EXOTIC_MAX_AGE_DAYS = 14


def _healing_event(
    action: str, details: str, agent: str = "ResultTracker", status: str = "SUCCESS"
) -> None:
    """Append a healing event so blockers show up in Live Ops instead of
    living only in container logs (e.g. a won exotic awaiting its dividend).
    Mirrors the monitor's event shape; never raises."""
    try:
        from core_agent.config.paths import DATA_DIR

        path = DATA_DIR / "healing_events.json"
        events = []
        if os.path.exists(path):
            try:
                with open(path) as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    events = loaded
            except Exception:
                events = []
        events.append({
            "id": f"{action.lower()}-{int(datetime.now().timestamp())}",
            "timestamp": datetime.now().isoformat(),
            "action": action,
            "details": details,
            "agent": agent,
            "status": status,
        })
        tmp = str(path) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(events[-50:], f, indent=2, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except Exception:
        pass


def _finish_ordinal(n) -> Optional[str]:
    """\"1st\"/\"2nd\"/\"3rd\"/... for a finishing position, None for non-finishers.

    Raceform stamps runners that did not complete with ``finish: 0`` — they
    can satisfy no pool requirement, so they get no ordinal (ATR-shaped
    runners carry \"\" for unknown/unplaced positions too).
    """
    try:
        n = int(n)
    except (ValueError, TypeError):
        return None
    if n <= 0:
        return None
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _norm_name(value: str) -> str:
    """Punctuation-insensitive name tokens.

    Books disagree on punctuation ("Captain's Elect" vs "Captains
    Elect"); overlap scoring must never hinge on an apostrophe —
    2026-09-23 Durbanville BIPOT was falsely LOST on exactly that.

    ATR pages append the saddle number to every runner ("Futurewolff (1)",
    "Gallic Victor (8)"); that is not part of the horse's name and it
    deflated the overlap score of every ONE-WORD name to exactly 0.500 —
    just under the 0.55 match bar ({"futurewolff","1"} vs {"futurewolff"}).
    Two-word names survived at 0.667, so the failure only ever showed on
    single-word runners (Nov-2026: Turffontein EXACTA banker Futurewolff).
    Only bracketed numbers are dropped — a bare number stays a name token.
    """
    cleaned = re.sub(r"\(\s*\d+\s*\)|\[\s*\d+\s*\]", " ", str(value or "").lower())
    # ATR/racing-post pages also stamp the horse's country of origin
    # ("Selhurst (FR) (6)", "Passerine (IRE)"). Those two extra letters are
    # not part of the name, and they cost exactly the same 0.500 score that
    # the saddle number did: {selhurst} vs {selhurst, fr}. 7 Dec 2026 — a
    # Wolverhampton R2 paper single sat PENDING with a blank placing it
    # should have read as UNPLACED, because the (FR) deflated the match.
    cleaned = re.sub(r"\(\s*(?!\d+\s*\))[a-z]{2,4}\s*\)", " ", cleaned)
    return re.sub(r"[^a-z0-9\s]", "", cleaned).strip()


def _track_key(value: Any) -> str:
    """Comparable track key: 'ffos_las', 'Ffos Las', 'Ffos-Las' -> 'ffoslas'.

    The ledger stores the bookmaker's slug (``ffos_las``) while the results
    feed prints the display name ("Ffos Las") and ATR appends the country
    ("Kenilworth (RSA)"). The cache matcher compared raw lowercased strings,
    so any slug containing an underscore could never match its own meeting:
    11 Ffos Las paper bets (7 Dec 2026) sat PENDING for a day while all
    seven races, with placings, were already in atr_results_snapshot.json.
    Collapsing everything to [a-z0-9] makes both shapes comparable.
    """
    s = str(value or "").lower()
    s = re.sub(r"\(\s*[a-z]{2,4}\s*\)", " ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _track_display(value: Any) -> str:
    """Track slug -> display-ish name for sources that title-case courses.

    Same bug class as ``_track_key``: ATR matches ``track_name.title()``
    against the course, so ``ffos_las`` became ``Ffos_Las`` and missed
    "Ffos Las". Passing words instead of a slug keeps that matcher honest.
    """
    return re.sub(r"[_\s]+", " ", str(value or "")).strip()


def _clean_runner_name(value) -> str:
    """Runner name without the trailing "(N)" saddle number or "(IRE)" flag.

    ATR appends the saddle number and, for foreign-bred runners, the country
    of origin ("Selhurst (FR) (6)"). Both belong to the card's metadata, not
    the name, and both deflated overlap scores below the 0.55 bar.
    """
    return re.sub(
        r"(?:\s*(?:\(\s*(?:\d+|[A-Za-z]{2,4})\s*\)|\[\s*\d+\s*\]))+\s*$",
        "",
        str(value or ""),
    ).strip()


def _log_settled_winner(bet, winner: str) -> None:
    """Append a confirmed winner for dream calibration.

    Best-effort JSONL ({date, track, race, winner}) on the first writable
    data dir found. Never raises.
    """
    try:
        data_dir = ""
        for cand in (os.environ.get("DATA_DIR", ""), "./data", "data",
                     "/app/data"):
            if cand and os.path.isdir(cand):
                data_dir = cand
                break
        if not data_dir:
            return
        with open(os.path.join(data_dir, "settled_winners.jsonl"), "a") as f:
            f.write(json.dumps({
                "date": str(getattr(bet, "date", "") or "")[:10],
                "track": str(getattr(bet, "track", "") or ""),
                "race": str(getattr(bet, "race_number", "") or ""),
                "winner": str(winner or ""),
            }) + "\n")
    except Exception as e:
        logger.debug(f"settled-winner log skipped: {e}")


def _bet_age_days(bet_date: Optional[str]) -> Optional[int]:
    """Age of a bet in days from its ISO date, or None if unparseable."""
    if not bet_date:
        return None
    try:
        return (date.today() - date.fromisoformat(str(bet_date)[:10])).days
    except (ValueError, TypeError):
        return None


def _is_exotic_bet(bet) -> bool:
    """Exotic pool tickets (PICK6:1-2-3..., confidence EXOTIC) can't be settled
    from single-winner results — they need pool dividends. Skip them here."""
    try:
        if str(getattr(bet, "confidence", "") or "").upper() == "EXOTIC":
            return True
        return ":" in str(getattr(bet, "horse", "") or "")
    except Exception:
        return False


def _rf_text(page: str) -> str:
    """Normalise a Raceform page for regex parsing.

    The same data appears twice: HTML-entity encoded inside Livewire
    ``wire:snapshot`` attributes (&quot;) and JSON-escaped in embedded JS
    (\\", \\/). Unescape both so one regex set matches either copy.
    """
    return _html_unescape(str(page or "")).replace("\\/", "/").replace('\\"', '"')


def _raceform_url(track: Optional[str], iso_date: Optional[str]) -> Optional[str]:
    """Raceform archive URL for one track+date, None when inputs are invalid.

    Path shape verified live (Sep-2026): /horse-racing-results/{track}/{date}
    returns the full meeting page as plain HTML — unlike ATR, which serves
    only today/yesterday labels and 404s on ISO dates behind a Fastly
    challenge (postmortem 2026-09-04).
    """
    t = str(track or "").strip().lower()
    d = str(iso_date or "")[:10]
    # Bookmaker slugs arrive with underscores ("ffos_las") while the archive
    # path uses hyphens. Fold only that, and keep the strict charset gate so a
    # junk track ("ascot;rm -rf") is still refused rather than URL-encoded into
    # a plausible-looking path.
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,24}", t):
        return None
    t = re.sub(r"[_-]+", "-", t).strip("-")
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,24}", t):
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return None
    return f"https://raceform.co.za/horse-racing-results/{t}/{d}"


# One pool is named many ways depending on who is speaking: the bookmaker
# board codes it ("PA", "BI1", "JP2", "P6"), the stored ticket keeps that code
# or a display label ("TRIFECTA Multi"), and Raceform's dividend table prints
# its own name ("Place Accumulator", "Trifecta"). Every dividend comparison
# runs through _pool_key, so the aliases live there and BOTH sides of the
# comparison collapse onto one key. (Nov-2026: a won TRIFECTA Multi and a won
# PA both reported "dividend not published" — Raceform's dividend was fetched
# and then discarded because the keys were TRIFECTAMULTI vs TRIFECTA and
# PA vs PLACEACCUMULATOR.)
_POOL_ALIASES = {
    "PA": "PLACEACCUMULATOR",
    "PLACEACC": "PLACEACCUMULATOR",
    "BI": "BIPOT",
    "BI1": "BIPOT",
    "BI2": "BIPOT",
    "JP1": "JACKPOT",
    "JP2": "JACKPOT",
    "JP3": "JACKPOT",
    "P3": "PICK3",
    "P6": "PICK6",
    "EXA": "EXACTA",
    "EXACTAMULTI": "EXACTA",
    "TRI": "TRIFECTA",
    "TRIMULTI": "TRIFECTA",
    "TRIFECTAMULTI": "TRIFECTA",
    "QUA": "QUARTET",
    "QUARTETMULTI": "QUARTET",
}


def _pool_key(pool_type) -> str:
    """Uppercase alphanumeric pool key with aliases collapsed.

    "Pick 6"/"PICK6"/"P6" -> PICK6, "PA"/"Place Accumulator" ->
    PLACEACCUMULATOR, "TRIFECTA Multi" -> TRIFECTA.
    """
    key = re.sub(r"[^A-Z0-9]", "", str(pool_type or "").upper())
    return _POOL_ALIASES.get(key, key)


def _raceform_page_date(page: str) -> Optional[str]:
    """The single racedate a Raceform results page actually serves, or None.

    CRITICAL: Raceform answers a no-meeting (track, date) URL with HTTP 200
    serving the NEAREST meeting instead of a 404 (verified live 2026-09:
    /vaal/2026-09-16 returned the full 2026-09-22 card). Every results /
    dividend consumer must check this against the requested date — scoring a
    ticket against the fallback day is the exact wrong-day bug this source
    exists to fix. None = ambiguous (several dates) or unreadable.

    Raceform no longer embeds the ``"racedate"`` JSON field (verified
    Nov-2026: the key is absent from the live page) — the page is
    server-rendered HTML now and the card header carries the meeting date.
    """
    try:
        from core_agent.skills.league.results_feed import meeting_date_from_html

        return meeting_date_from_html(page)
    except Exception as e:
        logger.debug("Raceform page date unreadable: %s", e)
        return None


def _rf_float(raw) -> Optional[float]:
    """Parse a dividend amount to float (>0), None on anything unparseable.

    SA format: space thousands, comma decimals (\"1 234,50\") or plain dots
    in Raceform's JSON (\"53.500\") — mirrors _extract_pool_dividend.
    """
    try:
        val = float(str(raw).strip().replace(" ", "").replace(",", "."))
        return val if val > 0 else None
    except (ValueError, TypeError):
        return None


def _rf_rendered_amount(raw) -> Optional[float]:
    """Parse a rendered Rand amount ("R2,431.70", "R654.20", "R23.30").

    Raceform prints SA Rand with a COMMA for thousands and a dot for cents
    ("R2,431.70"). The JSON path's parser assumes a comma decimal separator,
    so every four-figure dividend (quartets, jackpots, pick 6) became a
    parse error and the ticket never found its payout.
    """
    s = str(raw or "").strip().replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = f"{head.replace(',', '')}.{tail}" if len(tail) in (1, 2) else s.replace(",", "")
    try:
        val = float(s)
    except ValueError:
        return None
    return val if val > 0 else None


def _parse_raceform_results(page: str, track: str, iso_date: str) -> List[Dict]:
    """Parse a Raceform archive page into ATR-shaped race dicts.

    Raceform is server-rendered HTML now — the embedded runner JSON this
    used to read (``"raceno"``/``"horsename"``/``"finish"``) is gone
    (verified live Nov-2026: none of those keys appear in the page any
    more), so every Raceform lookup silently returned zero races and the
    bankroll never settled a South African ticket.

    The league's table parser is the one that still reads the page, and it
    carries the same information: every runner of every race with its
    finishing position and SP. The output mirrors
    AtTheRacesAPI.get_results() so ``_race_runners_by_number`` (which
    matches titles like \"N HH:MM ...\") and the leg scorer work unchanged:
        [{\"course\", \"date\", \"time\", \"title\", \"runners\": [{name, position}]}]
    Returns [] when nothing parseable — callers treat that as no-evidence
    (ticket stays PENDING), never as a result.
    """
    if not page:
        return []
    # Wrong-day guard: reject Raceform's silent nearest-meeting fallback —
    # a no-meeting URL serves another day's card with HTTP 200.
    if _raceform_page_date(page) != iso_date:
        logger.info(
            "[RACEFORM] %s %s: page serves another meeting (or none) — rejected",
            track, iso_date,
        )
        return []
    try:
        from core_agent.skills.league.results_feed import parse_meeting_html

        rows = parse_meeting_html(page, track, iso_date)
    except Exception as e:
        logger.info("[RACEFORM] %s %s: parse failed: %s", track, iso_date, e)
        return []
    races: List[Dict] = []
    for row in rows:
        try:
            raceno = int(str(row.get("race_number") or 0))
        except (TypeError, ValueError):
            continue
        if raceno <= 0:
            continue
        off = str(row.get("off_time") or "").strip()
        runners: List[Dict] = []
        for r in row.get("runners") or []:
            name = str(r.get("name") or "").strip()
            if not name:
                continue
            finish_raw = str(r.get("finish_raw") or "").strip().upper()
            # A SCRATCHED horse never ran (the card leaves the finish cell
            # empty). A faller ("F") or a pulled-up ("PU") DID run and
            # simply has no finishing position — they must never be
            # refunded as non-runners.
            scratched = finish_raw in ("", "0", "NR", "SCR", "SCRATCHED")
            runners.append({
                "name": name,
                "position": _finish_ordinal(r.get("position")) or "",
                "non_runner": scratched,
            })
        if not runners:
            continue
        races.append({
            "course": row.get("course") or str(track or "").title(),
            "date": iso_date,
            "time": off,
            # Title MUST carry "N HH:MM" — _race_runners_by_number keys on it.
            "title": f"{raceno} {off}".strip(),
            "runners": runners,
        })
    return races


def _legacy_parse_raceform_results(page: str, track: str, iso_date: str) -> List[Dict]:
    """The pre-Nov-2026 JSON parser, kept for reference (dead markup).

    Raceform embeds flat JSON runner objects in the page:
        {\"raceno\":1,\"finish\":2,\"horsename\":\"...\",\"racename\":\"...\", ...}
    plus meeting headers {\"raceno\":1,\"raceofftime\":\"12:15\", ...}. The
    output mirrors AtTheRacesAPI.get_results() so ``_race_runners_by_number``
    (which matches titles like \"N HH:MM ...\") and the leg scorer work
    unchanged:
        [{\"course\", \"date\", \"time\", \"title\", \"runners\": [{name, position}]}]
    Returns [] when nothing parseable — callers treat that as no-evidence
    (ticket stays PENDING), never as a result.
    """
    if not page:
        return []
    # Wrong-day guard: reject Raceform's silent nearest-meeting fallback —
    # a no-meeting URL serves another day's card with HTTP 200.
    if _raceform_page_date(page) != iso_date:
        logger.info(
            "[RACEFORM] %s %s: page serves another meeting (or none) — rejected",
            track, iso_date,
        )
        return []
    text = _rf_text(page)
    offtimes: Dict[int, str] = {}
    for m in re.finditer(r'"raceno":(\d+),"raceofftime":"(\d{2}:\d{2})"', text):
        offtimes[int(m.group(1))] = m.group(2)
    course = ""
    names: Dict[int, str] = {}
    runners: Dict[int, List[Dict]] = {}
    for m in re.finditer(r'\{[^{}]*"raceno":\d+[^{}]*\}', text):
        obj = m.group(0)
        if '"horsename"' not in obj or '"finish"' not in obj:
            continue  # meeting/race header, not a runner row
        try:
            raceno = int(re.search(r'"raceno":(\d+)', obj).group(1))
            fin = int(re.search(r'"finish":(\d+)', obj).group(1))
            nm = re.search(r'"horsename":"((?:[^"\\]|\\.)*)"', obj)
        except AttributeError:
            continue
        if not nm:
            continue
        rn = re.search(r'"racename":"((?:[^"\\]|\\.)*)"', obj)
        tk = re.search(r'"trackname":"((?:[^"\\]|\\.)*)"', obj)
        if tk and not course:
            course = tk.group(1)
        if rn and raceno not in names:
            names[raceno] = rn.group(1)
        runners.setdefault(raceno, []).append({
            "name": nm.group(1),
            "position": _finish_ordinal(fin) or "",
            # finish 0 = did not run (scratched/withdrawn): the card lists the
            # horse with no finishing position. Settlement refunds these
            # instead of scoring them LOST.
            "non_runner": fin <= 0,
        })
    races: List[Dict] = []
    for raceno in sorted(runners):
        off = offtimes.get(raceno, "")
        races.append({
            "course": course or str(track or "").title(),
            "date": iso_date,
            "time": off,
            # Title MUST carry \"N HH:MM\" — _race_runners_by_number keys on it.
            "title": f"{raceno} {off} {names.get(raceno, '')}".strip(),
            "runners": runners[raceno],
        })
    return races


def _parse_raceform_dividend(
    page: str, pool_type: str, pool_legs: Optional[List[int]] = None
) -> Optional[float]:
    """Tote dividend (R per R1) for one pool from a Raceform archive page.

    Primary: embedded JSON dividend rows (verified live Sep-2026):
        {"id":..,"RacesID":137185,"bet_type":"Bipot","selections":"4,7/2,3,6/...","dividend":"53.500"}
    A page carries one row per pool PER LEG-RANGE (e.g. two Jackpots when
    both R4-7 and R5-8 are offered) — first-match used to return the wrong
    pool's dividend (2026-09-23: R4-7's R496.50 paid out on the R5-8
    ticket instead of R2,257.40). When ``pool_legs`` is given, a row is
    accepted only if its leg range (end race from the RacesID→raceno map,
    length from the selections slashes) covers exactly those legs;
    otherwise None (callers keep the ticket PENDING, never guess).
    Fallback: the rendered table row ("Bipot 4,7/2,3,6/... R53.50").
    Returns None when the pool's dividend isn't published — callers must
    keep the ticket PENDING (never fabricate a payout).
    """
    want = _pool_key(pool_type)
    if not page or not want:
        return None
    text = _rf_text(page)
    legs_wanted = {int(x) for x in pool_legs} if pool_legs else None
    rid_to_race: Dict[str, int] = {}
    if legs_wanted:
        # Per-race results blocks look like
        # "results":[{"137185":[{"results":[[[{"raceno":6,... — map each
        # block's RacesID to the first raceno inside it (blocks are
        # per-race; bracket depth varies by page).
        block_pat = re.compile(r'"(\d{5,})"\s*:\s*\[\{"results"')
        blocks = list(block_pat.finditer(text))
        for _bi, _bm in enumerate(blocks):
            _end = blocks[_bi + 1].start() if _bi + 1 < len(blocks) else len(text)
            _rm = re.search(r'"raceno"\s*:\s*(\d+)', text[_bm.end():_end])
            if _rm:
                rid_to_race.setdefault(_bm.group(1), int(_rm.group(1)))
    first: Optional[float] = None
    row_pat = (
        r'(?:\"RacesID\"\s*:\s*(\d+)\s*,\s*)?'
        r'"bet_type"\s*:\s*"([A-Za-z0-9 ]+)"\s*,\s*'
        r'"selections"\s*:\s*"[^"]*"\s*,\s*'
        r'"dividend"\s*:\s*"([\d.,]+)"'
    )
    for m in re.finditer(row_pat, text):
        if _pool_key(m.group(2)) != want:
            continue
        val = _rf_float(m.group(3))
        if val is None:
            continue
        if legs_wanted is None:
            return val  # legacy: single-pool pages, first match
        if first is None:
            first = val
        rid = m.group(1) or ""
        end = rid_to_race.get(rid)
        if end is None:
            continue  # unattributable row — never guess the leg range
        sel = re.search(
            r'"selections"\s*:\s*"([^"]*)"',
            m.group(0),
        )
        nlegs = (sel.group(1).count("/") + 1) if sel else 0
        if legs_wanted is not None and len(legs_wanted) == 1 and end in legs_wanted:
            # Single-race pools (Exacta/Trifecta/Quartet, Oct-2026): the
            # selections count is HORSES, not legs — the range check below
            # can never match a singleton, so every single-race dividend
            # miss-attributed and no single-race winner ever settled (all
            # hung PENDING). Match the end race directly.
            return val
        if nlegs and set(range(end - nlegs + 1, end + 1)) == legs_wanted:
            return val
    if legs_wanted is None:
        # No leg range requested: the first rendered row for the pool is the
        # dividend (legacy behaviour).
        stripped = re.sub(r"<[^>]+>", " ", text)
        for m in re.finditer(
            r"\b(Bipot|Place Accumulator|Pick 6|Pick 3|Jackpot|Exacta|Trifecta|"
            r"Quartet|Double|Swinger)\s+([\d/,]+)\s+R\s*([\d.,]+)",
            stripped,
            flags=re.IGNORECASE,
        ):
            if _pool_key(m.group(1)) == want:
                val = _rf_rendered_amount(m.group(3))
                if val is not None:
                    return val
        if first is not None:
            return first
        return None
    # A leg range WAS requested: the rendered fallback attributes a dividend
    # to the race the pool settled in — "Bipot 3,10/2,3/... R654.20" in
    # Race 7's block (legs R2-R7), "Jackpot 6/2/6/7 R2,889.60" in Race 8's
    # block (legs R5-R8). The race number attributes a single-race pool (the
    # selections are HORSES there) and the selections' leg count attributes a
    # multi-leg one — the same rules the JSON path used. A dividend whose
    # range does not match the ticket is NEVER returned (the old code
    # returned None here, so no exotic ticket ever found its payout).
    stripped = re.sub(r"<[^>]+>", " ", text)
    blocks = re.split(r"\bRace\s+(\d+)\b", stripped)
    for _bi in range(1, len(blocks) - 1, 2):
        try:
            rn = int(blocks[_bi])
        except ValueError:
            continue
        for m in re.finditer(
            r"\b(Bipot|Place Accumulator|Pick 6|Pick 3|Jackpot|Exacta|Trifecta|"
            r"Quartet|Double|Swinger)\s+([\d,/]+)\s+R\s*([\d.,]+)",
            blocks[_bi + 1],
            flags=re.IGNORECASE,
        ):
            if _pool_key(m.group(1)) != want:
                continue
            val = _rf_rendered_amount(m.group(3))
            if val is None:
                continue
            if len(legs_wanted) == 1 and rn in legs_wanted:
                return val
            nlegs = m.group(2).count("/") + 1
            if nlegs and set(range(rn - nlegs + 1, rn + 1)) == legs_wanted:
                return val
    return None


# --- Exotic leg-based settlement -------------------------------------------
# Pool finishing requirements per leg (SA tote rules). Unknown pools default
# to the strictest (win-only) so a ticket is never wrongly marked LOST.
def _exotic_requirement(pool_type: str) -> frozenset:
    """Positions that satisfy one leg of the pool. BIPOT pays 1st/2nd,
    place pools pay 1st/2nd/3rd, win pools (Pick 6/3, Jackpot) need 1st."""
    p = str(pool_type or "").upper()
    if "BIPOT" in p or p.strip() in ("BI", "BI1", "BI2"):
        return frozenset({"1st", "2nd"})
    if "PLACE" in p or p.strip() in ("PA",):
        return frozenset({"1st", "2nd", "3rd"})
    return frozenset({"1st"})


def _placing_rank(value: Any) -> Optional[int]:
    """Ordinal placing ("1st") or bare number ("3") -> 1-based rank.

    None for anything that is not a finishing position (blank, "NR", "PU"),
    so a partial feed can never be read as a placing.
    """
    m = re.match(r"^\s*(\d{1,2})\s*(?:st|nd|rd|th)?\s*$", str(value or ""),
                 flags=re.IGNORECASE)
    if not m:
        return None
    n = int(m.group(1))
    return n if 1 <= n <= 40 else None


def _requirement_ranks(requirement: frozenset) -> set:
    """{"1st","2nd"} -> {1,2} for rank-based matching."""
    return {r for r in (_placing_rank(p) for p in requirement) if r}


def _dead_heat_ranks(runners: List[Dict]) -> Dict[str, set]:
    """Runner name -> every rank it occupies, dead heats included.

    When k runners share a placing they occupy ranks r..r+k-1 and EACH of
    them holds all of them: the tote pays every permutation of the group.
    Verified live 2026-11-29 Kenilworth R2 (two joint winners) — the page
    published Exacta 1/8 R9.50 AND 8/1 R13.60, Trifecta 1/8/9 and 8/1/9.
    Reading the raw strings ("1st","1st","3rd") instead made the missing
    "2nd" look like unpublished data, so every single-race exotic on a
    dead-heat race hung PENDING forever (2 tickets, ~370 cycles each).
    """
    groups: Dict[int, List[str]] = {}
    for r in runners or []:
        if not isinstance(r, dict):
            continue
        rank = _placing_rank(r.get("position"))
        if rank is None:
            continue
        name = str(r.get("name", ""))
        if name:
            groups.setdefault(rank, []).append(name)
    out: Dict[str, set] = {}
    for rank, names in groups.items():
        span = set(range(rank, rank + len(names)))
        for name in names:
            out.setdefault(name, set()).update(span)
    return out


def _covered_ranks(runners: List[Dict]) -> set:
    """Every rank the result table accounts for, dead heats expanded."""
    covered: set = set()
    for held in _dead_heat_ranks(runners).values():
        covered |= held
    return covered


def _placings_cover(runners: List[Dict], needed: set) -> bool:
    """True when the feed carries every rank a verdict depends on.

    Only the ranks the pool actually needs are required — a partial feed that
    lists 1st/3rd/5th is still enough to kill a win-pool leg (1st present),
    while a place-pool leg missing 2nd stays unknown. A dead heat expands a
    joint win to cover the absorbed rank, so a dead-heat race no longer looks
    like "2nd was never published" (2026-11-29 Kenilworth R2).
    """
    if not needed:
        return True
    return set(needed) <= _covered_ranks(runners)


def _parse_exotic_ticket(bet) -> Optional[Dict]:
    """Parse an exotic ticket into pool legs + named candidates per leg.

    Primary source is the notes JSON written by record_exotic_bet
    ({pool_type, pool_legs, combinations:[{race, banker, savers[]}]}).
    Falls back to the horse field ("POOL:r1-r2-...") for legs only —
    without names a ticket cannot be evaluated (returns None).
    """
    import json as _json

    pool_type = None
    pool_legs: List[int] = []
    combos: List[Dict] = []
    try:
        notes = getattr(bet, "notes", "") or ""
        if notes.strip().startswith("{"):
            try:
                data = _json.loads(notes)
            except Exception:
                # Void/retry tags ("... | VOID (...)") are appended as plain
                # text after the JSON by cancel/void paths (Oct-2026: this
                # silently un-settleable — every voided exotic stayed
                # PENDING forever because its notes no longer parsed).
                # Recover the leading JSON object.
                data = _json.loads(notes[: notes.rfind("}") + 1])
            pool_type = data.get("pool_type")
            pool_legs = [int(r) for r in (data.get("pool_legs") or [])]
            for c in (data.get("combinations") or []):
                if not isinstance(c, dict):
                    continue
                cands = []
                if c.get("banker"):
                    cands.append(str(c["banker"]))
                cands.extend(str(s) for s in (c.get("savers") or []) if s)
                if c.get("race") is not None and cands:
                    combos.append({"race": int(c["race"]), "candidates": cands})
    except Exception:
        pass
    if not pool_type:
        try:
            horse = str(getattr(bet, "horse", "") or "")
            if ":" in horse:
                pool_type, leg_str = horse.split(":", 1)
                pool_type = pool_type.strip() or None
                pool_legs = [int(x) for x in re.findall(r"\d+", leg_str)]
        except Exception:
            pass
    if not pool_type or not pool_legs:
        return None
    return {"pool_type": pool_type, "pool_legs": pool_legs, "combos": combos}


def _snapshot_favourite(track: str, race_number: int) -> Optional[str]:
    """Tote-favourite proxy: shortest live odds in the monitor snapshot —
    the same source the HUD MARKET LEADER cards read. Used for TAB
    favourite-substitution of scratched exotic candidates. None when the
    snapshot lacks the race (finished races are sanitized out) — callers
    must then flag PENDING, never guess. Never raises."""

    def _norm(value) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip().lower()

    try:
        from core_agent.config.paths import MARKET_SNAPSHOT_PATH
        with open(str(MARKET_SNAPSHOT_PATH)) as f:
            blob = json.load(f)
    except Exception:
        return None
    try:
        events = (blob.get("events") or {}).values()
    except AttributeError:
        return None
    want_track = _norm(track)
    best: Optional[str] = None
    best_odds = float("inf")
    for ev in events:
        if not isinstance(ev, dict):
            continue
        course = _norm(ev.get("course", ""))
        if not (want_track and (want_track in course or course in want_track)):
            continue
        try:
            rn = int(ev.get("raceNumber", ev.get("race_number", -1)))
        except (ValueError, TypeError):
            continue
        if rn != race_number:
            continue
        for r in (ev.get("runners") or []):
            if not isinstance(r, dict):
                continue
            try:
                o = float(r.get("odds"))
            except (TypeError, ValueError):
                continue
            if o > 0 and o < best_odds:
                best_odds = o
                best = str(r.get("name") or r.get("outcomeName") or "")
    return best or None


def _race_runners_by_number(races: List[Dict], race_number: int) -> Optional[List[Dict]]:
    """Find ATR result runners for a race number (title holds 'N HH:MM')."""
    for race in races or []:
        m = re.search(r"(\d+)\s+\d{2}:\d{2}", str(race.get("title", "")))
        if m and int(m.group(1)) == int(race_number):
            return race.get("runners") or []
    return None


def _extract_pool_dividend(text: str, pool_type: str) -> Optional[float]:
    """Best-effort tote dividend (Rand per R1) for a pool from results text.

    TAB result pages print lines like "JACKPOT PAYS R1 234,50". Returns the
    per-R1 Rand value, or None when no parseable dividend is present.
    """
    if not text or not pool_type:
        return None
    p = str(pool_type).upper().strip()
    aliases = {
        "BIPOT": r"BIP?OT",
        "PLACE ACCUMULATOR": r"PLACE\s*ACCUMULATOR",
        "PICK 6": r"PICK\s*6",
        "PICK 3": r"PICK\s*3",
        "JACKPOT": r"JACKPOT",
    }
    pat = aliases.get(p, re.escape(p))
    for m in re.finditer(
        rf"(?:{pat})\s*(?:PAYS|PAYOUT|POOL|DIVIDEND|WINS?)?\s*R\s*([\d\s.,]+)",
        str(text).upper(),
    ):
        raw = m.group(1).strip()
        try:
            # SA format: space thousands, comma decimals ("1 234,50").
            val = float(raw.replace(" ", "").replace(",", "."))
            if val > 0:
                return val
        except (ValueError, TypeError):
            continue
    return None


def atr_date_label(bet_date: Optional[str]) -> str:
    """Convert a BetRecord ISO date (YYYY-MM-DD) to the relative day label the
    ATR results pages understand (today/yesterday).

    Passing the raw ISO string used to build /results/2026-09-04 URLs that 404,
    silently killing the primary settlement source for every bet.
    """
    if not bet_date:
        return "yesterday"
    try:
        d = date.fromisoformat(str(bet_date)[:10])
    except (ValueError, TypeError):
        return "yesterday"
    delta = (date.today() - d).days
    if delta <= 0:
        return "today"
    return "yesterday"


def _find_race_time(
    base: str, track: str, race_number: int, bet_date: Optional[str]
) -> Optional[str]:
    """Best-effort HH:MM off-time for a race.

    Priority: (1) snapshot `bf_off_time` — the exact Betfair market startTime
    stamped by the merge, immune to TAB "12:00" placeholders; (2) the day's
    daily_scan race_time; (3) the region scan's own off-time sidecar (UK/IRE
    meetings never appear in the SA snapshot or scan); (4) live snapshot
    display time. Returns None when unknown (no gate applied).
    """
    import json
    import os

    def _snapshot_event():
        try:
            with open(os.path.join(base, "market_snapshot_latest.json")) as f:
                snap = json.load(f)
        except Exception:
            return None
        for e in (snap.get("events") or {}).values():
            if not isinstance(e, dict):
                continue
            try:
                enum = int(e.get("raceNumber", e.get("race_number", -1)))
            except (ValueError, TypeError):
                continue
            if enum != int(race_number):
                continue
            if str(e.get("course", "")).lower() != str(track or "").lower():
                continue
            return e
        return None

    # 1. Exact Betfair off-time stamped by the merge.
    ev = _snapshot_event()
    if ev:
        off = ev.get("bf_off_time")
        if off and ":" in str(off):
            return str(off).strip()[:5]

    try:
        day = str(bet_date)[:10] if bet_date else date.today().isoformat()
    except Exception:
        day = date.today().isoformat()
    try:
        with open(os.path.join(base, f"daily_scan_{day}.json")) as f:
            scan = json.load(f)
        if isinstance(scan, dict):
            for tname, races in scan.items():
                if not isinstance(races, list):
                    continue
                if str(tname).lower() != str(track or "").lower():
                    continue
                for r in races:
                    if not isinstance(r, dict):
                        continue
                    try:
                        if int(r.get("race_number", -1)) != int(race_number):
                            continue
                    except (ValueError, TypeError):
                        continue
                    rt = r.get("race_time")
                    if rt:
                        return str(rt).strip()[:5]
    except Exception:
        pass
    # 3. Regional (UK/IRE) off-times. A region scan's meetings are not in the
    # SA market snapshot or the SA daily scan, so without this the gate above
    # failed closed and every UK/IE paper bet waited until the next morning to
    # settle (Dec-2026). The sidecar is written by run_region_scan for the day
    # it scanned; a missing or unreadable file simply leaves the time unknown.
    try:
        with open(os.path.join(base, f"region_scan_{day}.json")) as f:
            regional = json.load(f)
        if isinstance(regional, dict):
            for tname, races in regional.items():
                if str(tname).lower() != str(track or "").lower():
                    continue
                if not isinstance(races, dict):
                    continue
                rt = races.get(str(int(race_number)))
                if rt and ":" in str(rt):
                    return str(rt).strip()[:5]
    except Exception:
        pass
    # Fallback: live snapshot display time (only meaningful for today's races).
    ev = _snapshot_event()
    if ev:
        t = ev.get("t") or ev.get("st")
        if t:
            return str(t).strip()[:5]
    return None


def _scan_only_time(
    base: str, track: str, race_number: int, bet_date: Optional[str]
) -> Optional[datetime]:
    """Off-time from the bet day's daily_scan file only (date-correct).

    Used when the live snapshot carries a different meeting edition — the
    snapshot's times then say nothing about the bet, but the scan file does.
    """
    import json
    import os

    try:
        day = date.fromisoformat(str(bet_date)[:10]) if bet_date else date.today()
    except (ValueError, TypeError):
        return None
    try:
        with open(os.path.join(base, f"daily_scan_{day.isoformat()}.json")) as f:
            scan = json.load(f)
    except Exception:
        return None
    if not isinstance(scan, dict):
        return None
    for tname, races in scan.items():
        if not isinstance(races, list):
            continue
        if str(tname).lower() != str(track or "").lower():
            continue
        for r in races:
            if not isinstance(r, dict):
                continue
            try:
                if int(r.get("race_number", -1)) != int(race_number):
                    continue
            except (ValueError, TypeError):
                continue
            rt = r.get("race_time")
            if rt and ":" in str(rt):
                try:
                    h, m = int(str(rt).strip().split(":")[0]), int(str(rt).strip().split(":")[1])
                    return datetime(day.year, day.month, day.day, h, m, tzinfo=_SAST)
                except (ValueError, IndexError):
                    return None
    return None


def _iter_dates() -> List[str]:
    """Return date strings to try: today, yesterday, day-before, then bare."""
    today = date.today()
    return [
        today.strftime("%d %B %Y"),
        (today - timedelta(days=1)).strftime("%d %B %Y"),
        (today - timedelta(days=2)).strftime("%d %B %Y"),
    ]


class ResultTracker:
    """
    Automatically settles open bets by searching for race results
    via unified SearchService + direct SA scraper.
    """

    def __init__(self, bankroll_governor=None):
        self.governor = bankroll_governor
        # {(track_lower, atr_date_label): races} — one ATR scrape per
        # track/day no matter how many singles settle from it.
        self._atr_track_cache: Dict = {}

    async def _raceform_page(self, track: str, iso_date: str) -> Optional[str]:
        """Raw Raceform archive HTML for one track+date (plain HTTP — no CF
        challenge, unlike ATR/TAB). Cached per instance so the leg scorer and
        the dividend lookup share one fetch per meeting per sweep; failures
        are cached with a short backoff (see RACEFORM_FAIL_RETRY_SECS). None on
        any failure or on a date outside the archive (404).
        """
        url = _raceform_url(track, iso_date)
        if not url:
            return None
        # Test instances may be built via __new__ — create the cache lazily.
        cache = getattr(self, "_raceform_cache", None)
        if cache is None:
            cache = {}
            self._raceform_cache = cache
        if url in cache:
            # A failure is retried after a short backoff: caching it forever
            # let one transient timeout poison every later lookup for the
            # life of the container (Oct-2026: a day of no_results).
            if cache[url] is not None:
                return cache[url]
            if time.time() - getattr(self, "_raceform_fail_ts", {}).get(url, 0) \
                    < RACEFORM_FAIL_RETRY_SECS:
                return None
        try:
            from core_agent.core.http_client import get_async_client
            client = get_async_client(timeout=15)
            resp = await client.get(url, headers={"Accept": "text/html"})
            page = resp.text if getattr(resp, "status_code", 0) == 200 else None
            if page and len(page) < 20_000:
                page = None  # stub/error shell, not the ~600KB results page
        except Exception as e:
            logger.debug(f"Raceform fetch failed for {url}: {e}")
            page = None
        cache[url] = page
        if page is None:
            if getattr(self, "_raceform_fail_ts", None) is None:
                self._raceform_fail_ts = {}
            self._raceform_fail_ts[url] = time.time()
        return page

    async def _raceform_results(self, track: str, iso_date: str) -> List[Dict]:
        """ATR-shaped results for an exact race day from the Raceform archive.

        Refuses a page whose served racedate isn't the requested day: the
        archive silently falls back to the nearest meeting, so trusting the
        URL alone files another day's card under this track (``_raceform_dividend``
        has always checked; this path did not).
        """
        page = await self._raceform_page(track, iso_date)
        if not page:
            return []
        served = _raceform_page_date(page)
        if served and served != iso_date:
            logger.info(
                "[RACEFORM] %s: archive served %s, wanted %s — refusing page",
                track, served, iso_date,
            )
            return []
        races = _parse_raceform_results(page, track, iso_date)
        logger.info("[RACEFORM] %s %s: %d races", track, iso_date, len(races))
        return races

    async def _raceform_dividend(
        self, track: str, iso_date: str, pool_type: str,
        pool_legs: Optional[List[int]] = None,
    ) -> Optional[float]:
        """Tote dividend (R per R1) for one pool from the Raceform archive.

        Refuses pages whose served racedate isn't the requested day (the
        archive silently falls back to the nearest meeting) — a dividend
        from another day must never settle this ticket. ``pool_legs``
        restricts the dividend to the row covering exactly the ticket's
        legs (a page holds one row per offered leg-range).
        """
        page = await self._raceform_page(track, iso_date)
        if not page or _raceform_page_date(page) != iso_date:
            return None
        return _parse_raceform_dividend(page, pool_type, pool_legs)

    def _monitor_cached_results(self, track: str, iso_date: str) -> List[Dict]:
        """Results the odds-monitor already scraped — the exact data the HUD
        shows (``atr_results_snapshot.json`` written by the monitor's own
        Fastly-solved ATR fetch). Reusing it means zero contention with the
        headless-Chromium throttle slot and zero CF challenge risk.

        The file may hold ATR's "today/yesterday" labels, which shift meaning
        across midnight, so a label is resolved against the SNAPSHOT'S OWN day
        (its ``timestamp``), not against today. Requiring a snapshot from
        today discarded real data for 48h while ATR was blocked (Oct-2026: 492
        results sat on disk unused, so every exotic recorded "no_results").

        Since Nov-2026 the monitor rewrites those labels to absolute ISO days
        on write, so BOTH shapes are accepted: an ISO stamp is compared as-is
        and a legacy label still resolves through the snapshot calendar.
        A label-only gate silently dropped every record once the writer moved
        to ISO days (Nov-2026: ten UK/IRE paper singles sat PENDING forever
        while the league picks — which read ISO directly — settled fine).
        Never raises; [] on any miss.
        """
        try:
            from core_agent.config.paths import ATR_RESULTS_PATH
            if not os.path.exists(ATR_RESULTS_PATH):
                return []
            with open(ATR_RESULTS_PATH) as f:
                blob = json.load(f)
            try:
                ts_day = date.fromisoformat(str(blob.get("timestamp") or "")[:10])
            except (TypeError, ValueError):
                return []
            # A clock-skewed future stamp would shift the labels forward.
            if ts_day > date.today():
                ts_day = date.today()
            cal = {
                "today": ts_day.isoformat(),
                "yesterday": (ts_day - timedelta(days=1)).isoformat(),
            }
            out = []
            want = _track_key(track)
            if not want:
                return []
            for race in blob.get("results") or []:
                if not isinstance(race, dict):
                    continue
                raw_day = str(race.get("date") or "").strip()
                if re.match(r"^\d{4}-\d{2}-\d{2}", raw_day):
                    day_iso = raw_day[:10]
                else:
                    day_iso = cal.get(raw_day.lower())
                if day_iso != iso_date:
                    continue
                if want not in _track_key(race.get("course")):
                    continue
                out.append(race)
            return out
        except Exception as e:
            logger.debug(f"Monitor results cache read failed: {e}")
            return []

    async def _exotic_leg_races(
        self, track: str, bet_date: Optional[str]
    ) -> List[Dict]:
        """Results for the bet's OWN race day — never another day's card.

        Sources are MERGED per race (union of runners by name), not
        first-non-empty-wins: the monitor cache / ATR lists only placed
        horses and truncates 3rd+ (Sep-2026: Greyville PA sat PENDING with
        R6/R7 "unknown" because Scandalize 3rd and What A Classic 3rd were
        cut, while the full-field Raceform page was never consulted).
        1. Monitor cache — the Fastly-solved ATR data the HUD already shows;
           read while the bet is today/yesterday (ATR label semantics hold)
           and the snapshot is fresh.
        2. Raceform archive — date-addressable plain-HTTP source covering
           ~2 weeks back with full fields.
        3. ATR live — only when the merged view is still empty and
           ``atr_date_label`` maps to the bet's calendar day (delta <= 1).

        Empty list = no evidence; the caller must leave the ticket PENDING.
        """
        try:
            iso = str(bet_date)[:10] if bet_date else date.today().isoformat()
            delta = (date.today() - date.fromisoformat(iso)).days
            if delta < 0:  # future-dated input: treat as today
                iso, delta = date.today().isoformat(), 0
        except (ValueError, TypeError):
            iso, delta = date.today().isoformat(), 0
        merged: Dict[int, Dict[str, Dict]] = {}
        titles: Dict[int, str] = {}

        def _fold(races: Optional[List[Dict]]) -> None:
            for race in races or []:
                m = re.search(r"(\d+)\s+\d{2}:\d{2}", str(race.get("title", "")))
                if not m:
                    continue
                rn = int(m.group(1))
                titles.setdefault(rn, str(race.get("title", "")))
                slot = merged.setdefault(rn, {})
                for r in race.get("runners") or []:
                    key = _norm_name(str(r.get("name", "")))
                    if not key:
                        continue
                    pos = str(r.get("position", "") or "").strip()
                    # A scratched runner carries no placing and CGI's
                    # ``finish:0`` flag. The merge used to rebuild each row
                    # with name+position only, so the proof of a scratch was
                    # dropped before settlement could act on it (Nov-2026:
                    # a Turffontein EXACTA banker was flagged
                    # ``non_runner: true`` on the card and still read as
                    # "unreadable" — the ticket could be neither voided nor
                    # settled).
                    nr = bool(r.get("non_runner")) and not pos
                    _name = _clean_runner_name(r.get("name", ""))
                    prev = slot.get(key)
                    if prev is None:
                        slot[key] = {
                            "name": _name,
                            "position": pos,
                            "non_runner": nr,
                        }
                    elif pos and not prev.get("position"):
                        # A placing beats a blank row — and a horse that
                        # placed plainly ran, so any stale scratch flag goes.
                        slot[key] = {
                            "name": _name,
                            "position": pos,
                            "non_runner": False,
                        }
                    elif nr:
                        prev["non_runner"] = True

        if delta <= 1:
            _fold(self._monitor_cached_results(track, iso))
        _fold(await self._raceform_results(track, iso))
        if not merged and delta <= 1:
            try:
                from core_agent.skills.parsers.attheraces_api import AtTheRacesAPI
                _fold(await AtTheRacesAPI().get_results_for_track(
                    _track_display(track), date=atr_date_label(iso)
                ))
            except Exception as e:
                logger.debug(f"Exotic ATR lookup failed for {track} {iso}: {e}")
        return [
            {
                "course": track,
                "date": iso,
                "title": titles[rn],
                "runners": list(merged[rn].values()),
            }
            for rn in sorted(merged)
        ]

    async def _raceform_non_runner(self, track: str, iso_date: str,
                                   race_number: int, horse: str) -> bool:
        """True when the horse was scratched on its own race day.

        The Raceform archive lists withdrawn horses on the card with
        ``"finish":0`` and no position, so a scratched single is provably a
        non-runner even while ATR is challenged. False on any doubt —
        unknown must never void a live ticket.
        """
        if not horse or ":" in str(horse) or not iso_date or not race_number:
            return False
        try:
            races = await self._raceform_results(track, iso_date)
            runners = _race_runners_by_number(races, int(race_number))
            # Pre-off cards parse with every finish at 0. Only a race that
            # already has a real finisher can mark anyone scratched —
            # otherwise today's live tickets would be voided.
            if not any(str(x.get("position", "")).strip() for x in runners):
                return False
            for x in runners:
                if self._fuzzy_match(str(x.get("name", "")), horse) >= 0.55:
                    return bool(x.get("non_runner")) and not str(
                        x.get("position", "")).strip()
        except Exception as e:
            logger.debug(f"Raceform NR lookup failed for {horse}: {e}")
        return False

    async def _atr_placing(self, track: str, race_number: int, horse: str,
                           bet_date: Optional[str] = None) -> Optional[str]:
        """Official finishing position for one single.

        Winners are already known ("1st"); this exists for the losers —
        a LOST ticket that ran 2nd is place-pool signal, not noise.
        ATR first (cheap, cached per track/day), then the Raceform archive so
        a blocked/challenged ATR never strands a loser single as PENDING.
        None on any failure (never blocks settling).
        """
        if not horse or ":" in str(horse):
            return None
        try:
            key = (str(track or "").lower(), atr_date_label(bet_date))
            if key not in self._atr_track_cache:
                from core_agent.skills.parsers.attheraces_api import AtTheRacesAPI
                atr = AtTheRacesAPI()
                self._atr_track_cache[key] = (
                    await atr.get_results_for_track(
                        _track_display(track), date=key[1]
                    )
                ) or []
            runners = _race_runners_by_number(
                self._atr_track_cache[key], int(race_number or 0)
            )
            if runners:
                for r in runners:
                    if self._fuzzy_match(str(r.get("name", "")), horse) >= 0.55:
                        placing = str(r.get("position", "")).strip()
                        if placing:
                            return placing
        except Exception as e:
            logger.debug(f"ATR placing lookup failed for {horse}: {e}")

        # Fallback: full-field Raceform archive for the bet's OWN race day.
        iso = str(bet_date)[:10] if bet_date else ""
        age = _bet_age_days(iso)
        if not iso or age is None or age < 0 or age > RACEFORM_PLACING_MAX_AGE_DAYS:
            return None
        try:
            races = await self._raceform_results(track, iso)
            for r in _race_runners_by_number(races, int(race_number or 0)):
                if self._fuzzy_match(str(r.get("name", "")), horse) >= 0.55:
                    placing = str(r.get("position", "")).strip()
                    if placing:
                        logger.info(
                            "[RACEFORM] placing for %s %s R%s: %s (%s)",
                            horse, track, race_number, placing, iso,
                        )
                        return placing
        except Exception as e:
            logger.debug(f"Raceform placing lookup failed for {horse}: {e}")
        return None

    def _fuzzy_match(self, name_a: str, name_b: str) -> float:
        a = set(_norm_name(name_a).split())
        b = set(_norm_name(name_b).split())
        if not a or not b:
            return 0.0
        intersection = len(a & b)
        return intersection / max(len(a), len(b))

    async def _structured_placing(
        self, track: str, race_number: int, horse: str,
        bet_date: Optional[str] = None,
    ) -> Optional[tuple]:
        """Official (position, winner) for one single from merged day results.

        Same day-scoped sources the exotic scorer uses (monitor cache +
        Raceform archive, ATR live backstop) — structured proof beats the
        DDGS text search below it. (Sep-2026: nine Greyville singles sat
        PENDING 29h+ because ATR structured was throttle-starved and DDGS
        text confirmed nothing, while the results sat in the snapshot.)
        Returns (position, winner_name) with position like "1st", or None
        when the horse isn't found — never fabricate.

        A card that carries ALL FOUR placings proves that any horse it also
        lists with a blank position finished outside the top 4 — a proven
        LOSS for a single, reported as ``("unplaced", winner)``. A card
        carrying only some placings proves nothing (the blank horse may be
        2nd, 3rd or 4th), so it still returns None. (Nov-2026: Dangerous
        Touch ran in Windsor R5, the card held 1st-4th and listed it blank,
        and the bet hung PENDING until the 3-day cap expired it.)
        """
        if not horse or ":" in str(horse):
            return None
        try:
            races = await self._exotic_leg_races(track, bet_date)
            runners = _race_runners_by_number(races, int(race_number or 0))
            if not runners:
                return None
            winner = next(
                (str(r.get("name", "")) for r in runners
                 if str(r.get("position", "")).strip() == "1st"),
                "",
            )
            # A blank position only means "outside the placings" once the
            # card has published the placings — otherwise it means "unread".
            _placed = {str(r.get("position", "")).strip() for r in runners}
            _card_covers_top4 = {"1st", "2nd", "3rd", "4th"} <= _placed
            for r in runners:
                if self._fuzzy_match(str(r.get("name", "")), horse) >= 0.55:
                    pos = str(r.get("position", "")).strip() or None
                    if pos:
                        return (pos, winner)
                    if _card_covers_top4:
                        return ("unplaced", winner)
                    return None
        except Exception as e:
            logger.debug(f"Structured placing lookup failed for {horse}: {e}")
        return None

    async def _search_result(self, track: str, race_number: int, bet_date: Optional[str] = None) -> Optional[str]:
        """Search for race result text — tries ATR first, then DDGS + direct SA sites."""
        # Primary: ATR structured results (most reliable for SA racing)
        try:
            from core_agent.skills.parsers.attheraces_api import AtTheRacesAPI
            atr = AtTheRacesAPI()
            atr_date = atr_date_label(bet_date)
            winner = await atr.get_winner_for_bet(track, race_number, date=atr_date)
            if winner:
                logger.info(
                    "[RESULT] ATR winner: %s at %s R%s (odds %s)",
                    winner["horse"], track, race_number, winner.get("odds", "?"),
                )
                return f"Winner: {winner['horse']} (1st) in race {race_number} at {track}"
        except Exception as e:
            logger.debug(f"ATR lookup failed for {track} R{race_number}: {e}")

        # Fallback: DDGS with each date, then bare
        from core_agent.skills.search_service import search_racing
        for dt_str in _iter_dates():
            query = f"{track} Race {race_number} result winner {dt_str} South Africa horse racing"
            try:
                result = await search_racing(query, limit=5)
                snippets = [r.get("snippet", "") for r in result.get("results", [])]
                text = " ".join(snippets)
                if text and len(text) > 60:
                    return text
            except Exception as e:
                logger.debug(f"DDGS attempt failed ({dt_str}): {e}")

        # Bare query — no date
        try:
            query = f"{track} Race {race_number} result winner South Africa horse racing"
            result = await search_racing(query, limit=5)
            snippets = [r.get("snippet", "") for r in result.get("results", [])]
            text = " ".join(snippets)
            if text and len(text) > 60:
                return text
        except Exception as e:
            logger.debug(f"DDGS bare attempt failed: {e}")

        return await self._scrape_sa_results_direct(track, race_number)

    async def _scrape_sa_results_direct(
        self, track: str, race_number: int
    ) -> Optional[str]:
        """Direct scrape of known SA racing results pages as last resort."""
        from core_agent.core.http_client import get_async_client

        track_code_map = {
            "vaal": "XVA",
            "turffontein": "XTD",
            "fairview": "XFA",
            "scottsville": "XED",
            "kenilworth": "XCP",
            "durbanville": "XDU",
            "greyville": "XGR",
        }

        yesterday = (date.today() - timedelta(days=1)).isoformat()
        code = track_code_map.get(track.lower())
        if not code:
            return None

        urls = [
            f"https://www.tab4racing.com/results/{yesterday}",
            f"https://www.tab.co.za/tabs/horse/all/{yesterday}/{code}",
            f"https://www.racingvitesse.co.za/results?track={code}&date={yesterday}",
            "https://raceform.co.za/cards-results",
        ]

        client = get_async_client(timeout=8)
        for url in urls:
            try:
                r = await client.get(url, headers={"Accept": "text/html"},
                                     allow_redirects=True)
                final = str(getattr(r, "url", "") or url)
                if r.status_code != 200:
                    logger.debug(
                        "[RESULT] Direct SA fetch skipped: %s -> %s",
                        url, r.status_code,
                    )
                    continue
                if not self._results_page_usable(r.text):
                    # Nov-2026: tab4racing.com/results/* began 301-ing to
                    # tab.co.za and answers a ~68-char stub. The old
                    # `len(text) > 200` check passed it, so the sweep logged
                    # "Direct SA fetch OK" and returned a page with no
                    # results — every later source went untried.
                    logger.info(
                        "[RESULT] Direct SA fetch unusable (stub/challenge): "
                        "%s -> %s (%d raw chars)",
                        url, final, len(r.text or ""),
                    )
                    continue
                cleaned = self._clean_html(r.text)
                logger.info(
                    "[RESULT] Direct SA fetch OK: %s (%d chars)",
                    final, len(cleaned),
                )
                if cleaned:
                    return cleaned
            except Exception as e:
                logger.debug(f"Direct fetch failed {url}: {e}")

        return None

    @staticmethod
    def _results_page_usable(raw: str) -> bool:
        """False for redirect stubs, challenge pages and empty shells.

        A real SA results page carries hundreds of words; a redirect stub,
        a Cloudflare interstitial or a JS shell does not. Rejecting them
        here lets the caller fall through to the next source instead of
        treating a stub as a successful fetch.
        """
        body = re.sub(r"<script[^>]*>.*?</script>", " ", str(raw or ""),
                      flags=re.DOTALL | re.IGNORECASE)
        body = re.sub(r"<style[^>]*>.*?</style>", " ", body,
                      flags=re.DOTALL | re.IGNORECASE)
        body = re.sub(r"<[^>]+>", " ", body)
        body = re.sub(r"\s+", " ", body).strip()
        if len(body) < 400:
            return False
        low = body.lower()
        for marker in (
            "just a moment",
            "attention required",
            "checking your browser",
            "object moved",
            "this page has moved",
            "access denied",
            "403 forbidden",
        ):
            if marker in low:
                return False
        return True

    @staticmethod
    def _clean_html(html: str) -> str:
        html = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.DOTALL)
        html = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL)
        html = re.sub(r"<[^>]+>", " ", html)
        html = re.sub(r"&[a-z]+;", " ", html)
        html = re.sub(r"\s+", " ", html).strip()
        lines = [l.strip() for l in html.split("\n") if len(l.strip()) > 30]
        return "\n".join(lines)[:3000]

    def _extract_winner(
        self, text: str, candidates: List[str]
    ) -> Tuple[Optional[str], float]:
        """
        Try to find one of the candidate horse names as the WINNER in result text.
        Returns (horse_name, confidence_score).
        Uses position indicators to avoid marking non-winners as wins.
        """
        if not text:
            return None, 0.0

        text_lower = text.lower()

        for candidate in candidates:
            cl = candidate.lower()
            # Patterns 1-4 are anchored (position token BEFORE the name) and
            # sentence-bounded — high confidence. Pattern 5 is name-first, so
            # it gets the same sentence bound plus reduced confidence: a name
            # pages away from any result token must never score 1.0
            # (Oct-2026 hardening: unanchored .*? matched across races).
            anchored = [
                rf'(?:^|\s)1st\s+[^.?!]*?\b{re.escape(cl)}\b',
                rf'(?:^|\s)1\.\s*[^.?!]*?\b{re.escape(cl)}\b',
                rf'(?:^|\s)winner:?\s*[^.?!]*?\b{re.escape(cl)}\b',
                rf'(?:^|\s)won\s+by\s+[^.?!]*?\b{re.escape(cl)}\b',
            ]
            for pat in anchored:
                if re.search(pat, text_lower):
                    return candidate, 1.0
            if re.search(rf'\b{re.escape(cl)}\b[^.?!]*?\b1st\b', text_lower):
                return candidate, 0.6

        return None, 0.0

    def _extract_race_winner(self, text: str) -> Optional[str]:
        """Extract the confirmed winning horse name from result text if present."""
        if not text:
            return None
        patterns = [
            r'Winner:\s*([A-Za-z0-9\'\-\s]+?)(?:\s*\(1st\)|\s+in\s+race|$|\.)',
            r'(?:^|\s)1st\s+([A-Za-z0-9\'\-\s]{3,30})(?:\s*\(|\s+odds|\s+sp|$|\.|\,)',
            r'won\s+by\s+([A-Za-z0-9\'\-\s]{3,30})(?:\s*\(|\s+odds|$|\.|\,)',
        ]
        for pat in patterns:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if m:
                w = m.group(1).strip()
                if w and len(w) >= 3 and not any(kw in w.lower() for kw in ["race", "track", "south africa", "result", "winner"]):
                    # Reject captures containing generic result words anywhere
                    # ("1st choice by two lengths", "the favourite won").
                    # Over-rejection only leaves a bet PENDING (safe);
                    # under-rejection fabricates LOST results (harmful).
                    words = set(w.lower().split())
                    if words & _NON_NAME_WORDS:
                        continue
                    # A capture that OPENS with a preposition/article is a
                    # place, not a name ("1st at Belmont Stakes").
                    if w.lower().split()[0] in _LEADING_PROSE_WORDS:
                        continue
                    return w
        return None

    @staticmethod
    def _race_off_datetime(
        track: str, race_number: int, bet_date: Optional[str], data_dir: Optional[str] = None
    ) -> Optional[datetime]:
        """Scheduled off-time for a race, or None if unknown.

        Prefers the Betfair-stamped exact off-time (bf_off_time) but ONLY
        when the stamped meeting date matches the bet date — otherwise the
        market belongs to a different edition of the race and its time says
        nothing about the bet. Falls back to scan/snapshot display times.
        Never raises. ``None`` means unknown: the CALLER decides what that
        costs, and since Nov-2026 it fails closed for races dated today or
        later (an empty snapshot used to remove the pre-race gate entirely).
        """
        try:
            from core_agent.config.paths import DATA_DIR as _default_dir
        except Exception:
            _default_dir = None
        base = data_dir or (str(_default_dir) if _default_dir else None) or "./data"
        try:
            bet_day = date.fromisoformat(str(bet_date)[:10]) if bet_date else date.today()
        except (ValueError, TypeError):
            return None

        import json
        import os

        try:
            with open(os.path.join(base, "market_snapshot_latest.json")) as f:
                snap = json.load(f)
            for e in (snap.get("events") or {}).values():
                if not isinstance(e, dict):
                    continue
                try:
                    enum = int(e.get("raceNumber", e.get("race_number", -1)))
                except (ValueError, TypeError):
                    continue
                if enum != int(race_number):
                    continue
                if str(e.get("course", "")).lower() != str(track or "").lower():
                    continue
                off = e.get("bf_off_time")
                mdate = e.get("bf_event_date")
                if off and ":" in str(off) and mdate:
                    # Only trust the stamp for the bet's own meeting.
                    if str(mdate)[:10] != bet_day.isoformat():
                        return _scan_only_time(base, track, race_number, bet_date)
                    h, m = int(str(off).strip().split(":")[0]), int(str(off).strip().split(":")[1])
                    return datetime(bet_day.year, bet_day.month, bet_day.day, h, m, tzinfo=_SAST)
        except Exception:
            pass

        time_str = _find_race_time(base, track, race_number, bet_date)
        if not time_str or ":" not in time_str:
            return None
        try:
            day = date.fromisoformat(str(bet_date)[:10]) if bet_date else date.today()
        except (ValueError, TypeError):
            return None
        try:
            h, m = int(time_str.strip().split(":")[0]), int(time_str.strip().split(":")[1])
            return datetime(day.year, day.month, day.day, h, m, tzinfo=_SAST)
        except (ValueError, IndexError):
            return None

    async def _settle_exotic_ticket(
        self, bet, gov, brain, dry_run: bool = False
    ) -> Optional[Dict]:
        from core_agent.core.correlation import tag as _tag
        """Settle one exotic pool ticket from ATR placed results.

        Leg logic (conservative — a ticket is only settled on proof):
        - each combination leg passes when the banker OR a saver finished
          inside the pool requirement (win pools: 1st; Bipot: 1st/2nd;
          Place Accumulator: 1st/2nd/3rd), fuzzy-matched like singles.
        - a combination is dead only when a leg's results are confirmed AND
          every candidate is accounted for outside the requirement. Unknown
          (missing results, unmatched names) keeps the ticket PENDING.
        - LOST when at least one combination exists and ALL are dead.
        - WON when some combination passes every leg — but only settled with
          a scraped tote dividend (settle_exotic_bet math needs real Rand).
          Without a dividend the ticket stays PENDING ("awaiting dividend").
        Returns the settled record dict, or None when left PENDING.
        """
        # Shadow scoring (read-only audit of VOID/superseded tickets, Oct-2026)
        # re-walks every VOID ticket each sweep. It must never write settlement
        # diagnostics: its undecidable legs used to bury the real settlement
        # picture — 692 of 3 244 rows were unknown_legs/no_results against just
        # 12 already-VOID bet_ids, one repeated 183 times. Live diagnostics
        # answer "why is money still open?"; a voided ticket is not open money.
        def _diag(bet_id: str, reason: str, detail: str = "",
                  track: str = "", pool_type: str = "") -> None:
            if dry_run:
                return
            _record_pending(bet_id, reason, detail, track, pool_type)

        # ATR only serves today/yesterday result pages and the Raceform
        # archive covers ~2 weeks back — beyond EXOTIC_MAX_AGE_DAYS no source
        # can prove the ticket's own day, so scoring would mean matching
        # against some OTHER day's races. Until then honestly PENDING.
        try:
            if (_bet_age_days(getattr(bet, "date", None)) or 0) > EXOTIC_MAX_AGE_DAYS:
                _diag(
                    bet.bet_id, "age_expired",
                    f"older than {EXOTIC_MAX_AGE_DAYS}d — no day-scoped source can prove it",
                    getattr(bet, "track", ""),
                )
                return None
        except Exception:
            pass
        ticket = _parse_exotic_ticket(bet)
        if not ticket or not ticket["combos"]:
            _diag(
                bet.bet_id, "unparseable", "no combinations in stored legs",
                getattr(bet, "track", ""),
            )
            return None
        requirement = _exotic_requirement(ticket["pool_type"])
        legs = ticket["pool_legs"]

        # Gate on the last leg's off-time BEFORE any result-source lookup
        # (Nov-2026). The lookup used to run first, so every settle sweep
        # walked Raceform + ATR /results for 13-16 tickets whose races had
        # not run yet and then logged "no_results": ~695 junk rows/day in
        # settlement_diagnostics (983 rows, 174 KB) and one uncached ATR
        # /results hit per ticket per sweep — the strongest candidate for
        # the 6h breaker trips that blinded ATR. A ticket cannot be dead
        # before its final leg has run. Unknown off-time still falls
        # through — evidence alone settles, and only on proof.
        try:
            last_off = self._race_off_datetime(
                getattr(bet, "track", ""), legs[-1], getattr(bet, "date", None)
            )
        except Exception:
            last_off = None
        if last_off is not None:
            if last_off.tzinfo is None:
                last_off = last_off.replace(tzinfo=_SAST)
            if datetime.now(_SAST) < last_off + timedelta(minutes=OFF_TIME_GRACE_MINUTES):
                _diag(
                    bet.bet_id, "before_off_time",
                    f"final leg off {last_off.isoformat()} + {OFF_TIME_GRACE_MINUTES}m grace",
                    getattr(bet, "track", ""), ticket["pool_type"],
                )
                return None

        try:
            # Merged day-scoped sources (cache + Raceform + ATR backstop);
            # always the bet's OWN race day, never a collapsed label.
            races = await self._exotic_leg_races(
                getattr(bet, "track", ""), getattr(bet, "date", None)
            )
        except Exception as e:
            logger.debug(f"Exotic results lookup failed for {bet.bet_id}: {e}")
            _diag(bet.bet_id, "no_results", f"lookup error: {e}"[:200],
                            getattr(bet, "track", ""), ticket["pool_type"])
            return None
        if not races:
            _diag(bet.bet_id, "no_results", "no day-scoped result source",
                            getattr(bet, "track", ""), ticket["pool_type"])
            return None

        flagged_sub: List[str] = []

        def single_race_status(entry: Dict, runners: List[Dict],
                               pool_name: str) -> str:
            """Order-aware verdict for single-race EXACTA/TRIFECTA/QUARTET
            (Oct-2026): banker must be 1st and savers must cover the minor
            placings — a ticket whose banker ran 4th is a LOSS even when a
            saver won. The old any-first rule paid full tote dividends on
            such tickets. Missing place data (e.g. no 4th listed) stays
            unknown, never guessed."""
            cands = entry["candidates"]
            needed_ranks = {2}
            if "TRIFECTA" in pool_name:
                needed_ranks = {2, 3}
            elif "QUARTET" in pool_name:
                needed_ranks = {2, 3, 4}
            ranks = _dead_heat_ranks(runners)

            def _lookup(name: str):
                """(found, ranks held, raw placing, non-runner flag).

                (ii) A listed runner with no placing is "not published yet",
                not "proven unplaced" (Oct-2026): the docstring rule
                "missing place data stays unknown, never guessed" applies
                here too. Returning "" made a blank banker a hard FAIL.
                "NR" is different: the scorer flagged the horse a
                non-runner, which is proof it never took part.
                """
                for r in runners:
                    if not isinstance(r, dict):
                        continue
                    if self._fuzzy_match(str(r.get("name", "")), str(name)) >= 0.55:
                        return (
                            True,
                            ranks.get(str(r.get("name", "")), set()),
                            str(r.get("position", "")).strip(),
                            bool(r.get("non_runner")),
                        )
                return (False, set(), "", False)

            if not cands:
                return "unknown"
            found, banker_ranks, banker_pos, banker_nr = _lookup(cands[0])
            if banker_pos == "NR" or (found and banker_nr and not banker_pos):
                # Banker scratched: this combination was never struck on a
                # live runner and single-race pools have no TAB substitution,
                # so the book refunds it. VOID — never LOST, never PENDING.
                # (Nov-2026: Turffontein R1 EXACTA banker Futurewolff was
                # `non_runner: true`; the ticket hung until the 3-day cap.)
                return "void"
            if not found or not banker_pos:
                return "unknown"  # banker absent from the card: single pools
                                  # refund via VOID path, never auto-verdict
            if 1 not in banker_ranks:
                return "fail"     # banker ran, and did not win its race
            # Minor placings can only be judged when the feed carries every
            # rank the pool needs: a blank cell is "not published", never
            # "missed". Dead heats are handled by rank coverage (see
            # _dead_heat_ranks), so a missing "2nd" label after a joint win
            # no longer reads as missing data.
            if not _placings_cover(runners, needed_ranks):
                return "unknown"
            saver_ranks: set = set()
            for s in cands[1:]:
                s_found, s_ranks, s_pos, s_nr = _lookup(s)
                if not s_found or (not s_pos and not s_nr):
                    # A saver absent from the result field is unpublished, not
                    # proven unplaced (truncated feed): stay unknown, never
                    # call a LOST on data we do not have.
                    return "unknown"
                if s_nr and not s_pos:
                    continue      # scratched saver never held a placing
                saver_ranks |= s_ranks
            if needed_ranks <= saver_ranks:
                return "pass"
            return "fail"

        def _cand_positions(entry: Dict) -> Dict[str, str]:
            """candidate -> confirmed placing ("" when the feed lists the name
            but no position). Diagnostic only: recorded in settlement notes so
            a wrong verdict stays provable after the day's sources rotate."""
            runners = _race_runners_by_number(races, entry["race"]) or []
            out: Dict[str, str] = {}
            for cand in entry.get("candidates", []):
                best = ""
                for r in runners:
                    if self._fuzzy_match(
                            str(r.get("name", "")), str(cand)) >= 0.55:
                        best = str(r.get("position", "")).strip() or best
                out[str(cand)] = best
            return out

        def leg_status(entry: Dict) -> str:
            runners = _race_runners_by_number(races, entry["race"])
            if not runners:
                return "unknown"            # Finality guard (Oct-2026: Greyville PA sat 7/7 Friday night and
            # was buried LOST because R4-R8 legs evaluated against pre-race
            # field listings with no positions — matched names, no confirmed
            # winner anywhere. A leg whose race shows NO confirmed winner in
            # the data is not final: unknown, never fail. LOST verdicts can
            # only rest on finished races.)
            if not any(
                str(r.get("position", "")).strip() == "1st" for r in runners
            ):
                return "unknown"
            # Single-race pools are order-sensitive (banker-1st + placed
            # savers); multi-leg pools use pool-requirement semantics below.
            _pname = str(ticket.get("pool_type", "")).upper()
            if len(ticket.get("pool_legs") or []) == 1 and any(
                k in _pname for k in ("EXACTA", "TRIFECTA", "QUARTET")
            ):
                return single_race_status(entry, runners, _pname)
            # TAB substitution (Oct-2026 rulebook: Bipot/PA/P6/Jackpot/P3
            # scratched horses are replaced with the tote favourite — no
            # refunds, ticket lives). A candidate ABSENT from the result
            # field never ran (scratched): the ticket is deemed to hold the
            # favourite there, read from the same live snapshot the HUD
            # dashboard's MARKET LEADER cards use. Strictly additive: the
            # substitute can only PASS a leg (fave placed = sub placed),
            # never fail one — every other verdict follows the listed
            # candidates exactly as before.
            field_names = [str(r.get("name", "")) for r in runners]
            ran_cands = []
            missing_cands = []
            for cand in entry["candidates"]:
                if any(
                    self._fuzzy_match(rn, str(cand)) >= 0.55
                    for rn in field_names if rn
                ):
                    ran_cands.append(cand)
                else:
                    missing_cands.append(cand)
            effective_cands = list(ran_cands)
            if missing_cands:
                fav = _snapshot_favourite(
                    getattr(bet, "track", ""), entry["race"])
                if fav and not any(
                    self._fuzzy_match(fav, str(c)) >= 0.55
                    for c in ran_cands
                ):
                    logger.info(
                        "Exotic %s R%s: scratched %s → TAB substitute (tote "
                        "favourite) %s",
                        getattr(bet, "bet_id", "?"), entry["race"],
                        ", ".join(str(c) for c in missing_cands), fav,
                    )
                    effective_cands.append(fav)
                else:
                    flagged_sub.append(
                        f"R{entry['race']}: "
                        f"{', '.join(str(c) for c in missing_cands)} "
                        f"scratched? (absent from results)"
                    )
            best: Optional[str] = None
            matched_any = False
            req_ranks = _requirement_ranks(requirement) or {1}
            ranks = _dead_heat_ranks(runners)
            for cand in effective_cands:
                for r in runners:
                    if self._fuzzy_match(str(r.get("name", "")), cand) >= 0.55:
                        matched_any = True
                        pos = str(r.get("position", "")).strip()
                        if ranks.get(str(r.get("name", "")), set()) & req_ranks:
                            return "pass"
                        best = pos or best
            if matched_any and not missing_cands:
                # Completeness guard (2026-10-16 Fairview Bipot: an official
                # 6/6 R174.20 ticket was buried LOST). A place-pool leg may
                # only be declared DEAD when the data actually carries every
                # placing the pool requires. A partial feed (winner recorded,
                # 2nd/3rd still blank) matched our candidates by name with
                # EMPTY positions, and the old code read blank as "missed".
                # Missing placings => unknown, never a fabricated dead leg.
                # Dead heats absorb a rank (1,1,3 ...), so coverage is tested
                # against ranks, not against the literal label.
                if not _placings_cover(runners, req_ranks):
                    return "unknown"
                return "fail"  # all listed candidates ran and missed
            if missing_cands and not matched_any:
                # Nothing listed ran — outcome hinges on the TAB
                # favourite-substitution. Never guess.
                return "unknown"
            if missing_cands:
                # Listed runners missed, but a scratched candidate's TAB
                # sub is unverified: hold fresh races for recheck (results
                # and dividends still landing), judge only mature data.
                try:
                    _off = self._race_off_datetime(
                        getattr(bet, "track", ""), entry["race"],
                        getattr(bet, "date", None))
                    _now = datetime.now(_SAST)
                    _off_a = _off if (_off is not None and _off.tzinfo) \
                        else (_off.replace(tzinfo=_SAST) if _off is not None else None)
                    if _off_a is not None and _off_a <= _now and \
                            (_now - _off_a) < timedelta(hours=3):
                        return "unknown"
                except Exception:
                    pass
            # No candidate found in results. For win pools a confirmed
            # different winner still kills the leg; for place pools the
            # candidate could have placed unlisted, so stay unknown.
            if requirement == frozenset({"1st"}):
                winners = [r for r in runners if str(r.get("position", "")) == "1st"]
                if winners:
                    return "fail"
            return "unknown"

        all_dead = True
        any_won_combo = False
        # Each stored entry is one leg (banker + savers); the ticket is one
        # logical combination across all legs.
        legs_state = [leg_status(e) for e in ticket["combos"]]
        if flagged_sub:
            # Loud flag: a scratched candidate leaves this ticket hinging on
            # the TAB favourite-substitution — needs human eyes on the
            # official result, never a silent verdict.
            _healing_event(
                "EXOTIC_SCRATCH_SUB",
                f"Exotic {bet.bet_id} @{getattr(bet, 'track', '?')}: "
                + "; ".join(flagged_sub),
                agent="ResultTracker",
                status="WARN",
            )
        # A scratched banker in a single-race pool (EXACTA/TRIFECTA/QUARTET)
        # means the combination was never struck on a live runner: the book
        # refunds the stake. Single-race pools have no TAB favourite
        # substitution, and `single_race_status` reports it as "void" instead
        # of an eternal "unknown". (Nov-2026: Turffontein R1 EXACTA banker
        # Futurewolff was a non-runner — the ticket could neither settle nor
        # be voided, and would have silently expired with the stake gone.)
        if "void" in legs_state:
            _void_races = ", ".join(
                f"R{ticket['combos'][i].get('race')}"
                for i, s in enumerate(legs_state) if s == "void"
            ) or "?"
            notes = (
                f"Void (banker scratched — non-runner in {_void_races}); "
                "stake refunded"
            )
            if dry_run:
                return {
                    "bet_id": bet.bet_id,
                    "won": None,
                    "void": True,
                    "pool_return": 0.0,
                    "notes": notes,
                    "dry_run": True,
                }
            ok = gov.cancel_pending_bet(bet.bet_id, notes) if gov else False
            if not ok:
                _record_pending(
                    bet.bet_id, "settle_failed",
                    "governor refused void (refund) write",
                    getattr(bet, "track", ""), ticket["pool_type"],
                )
                return None
            logger.info(
                "Auto-voided exotic: %s @%s (%s)",
                bet.horse, getattr(bet, "track", "?"), notes,
            )
            return {
                "bet_id": bet.bet_id,
                "horse": bet.horse,
                "track": getattr(bet, "track", ""),
                "race_number": getattr(bet, "race_number", 0),
                "won": None,
                "void": True,
                "notes": notes,
            }
        # A confirmed dead leg kills the (single) combination outright: a
        # multi-leg pool only wins when EVERY leg passes, so one proven
        # "fail" is a sound LOST even while another leg is still unknown.
        # (Oct-2026: a scratched-candidate leg held a provably dead
        # Durbanville BiPot — and 4 Fairview losers — PENDING until the
        # 3-day expiry. Unknown legs may hold a ticket, never a dead one.)
        if any(s == "fail" for s in legs_state):
            all_dead = True
        elif any(s == "unknown" for s in legs_state):
            _unknown = [i for i, st in enumerate(legs_state) if st == "unknown"]
            _diag(
                bet.bet_id, "unknown_legs",
                f"legs without confirmed placing: {_unknown}",
                getattr(bet, "track", ""), ticket["pool_type"],
            )
            return None
        elif all(s == "pass" for s in legs_state):
            any_won_combo = True
            all_dead = False
        else:
            # Mixed pass/fail across legs of a single combination ticket:
            # a failed leg kills the only combination.
            all_dead = True

        if any_won_combo:
            div_text = await self._scrape_sa_results_direct(
                getattr(bet, "track", ""), legs[0]
            )
            div = _extract_pool_dividend(div_text or "", ticket["pool_type"])
            if div is None:
                # The TAB-format scrape above only sees sources that still
                # serve plain HTML (tab4racing/tab.co.za are JS shells now).
                # Raceform's archive carries every SA pool's dividend for any
                # past date — structured JSON in the page, no CF challenge.
                _bd = str(getattr(bet, "date", "") or "")[:10]
                try:
                    date.fromisoformat(_bd)
                except (ValueError, TypeError):
                    _bd = date.today().isoformat()
                try:
                    div = await self._raceform_dividend(
                        getattr(bet, "track", ""), _bd, ticket["pool_type"],
                        ticket["pool_legs"],
                    )
                except Exception as rf_err:
                    logger.debug(f"Raceform dividend lookup failed: {rf_err}")
                    div = None
            if div is None:
                # Reported (not silent): a won ticket whose dividend isn't
                # published yet stays PENDING, and the reason is visible in
                # Live Ops via the healing log + telemetry.
                msg = (
                    f"Exotic {bet.bet_id} ({ticket['pool_type']} @ "
                    f"{getattr(bet, 'track', '?')}) all {len(legs_state)} legs "
                    f"placed, awaiting tote dividend"
                )
                logger.info(msg)
                _record_pending(
                    bet.bet_id, "no_dividend",
                    f"{ticket['pool_type']} dividend not published/found",
                    getattr(bet, "track", ""), ticket["pool_type"],
                )
                _healing_event(
                    "EXOTIC_AWAITING_DIVIDEND",
                    msg,
                    agent="ResultTracker",
                    status="WARN",
                )
                return None
            pool_return = round(div * float(getattr(bet, "stake", 0.0) or 0.0), 2)
            notes = (
                f"Auto-settled (WON all {len(legs_state)} legs, "
                f"tote dividend R{div:.2f}/R1)"
            )
            ok = True if dry_run else (
                gov.settle_exotic_bet(bet.bet_id, pool_return, notes) if gov else False
            )
            won = True
        elif all_dead:
            # Forensic verdict: name the dead leg(s) and the placings the
            # data actually carried. A bare "dead leg" note made the
            # 2026-10-16 Fairview Bipot unexplainable once the day's
            # sources rotated away.
            _dead = [
                ticket["combos"][i]
                for i, s in enumerate(legs_state) if s == "fail"
            ]
            _dead_races = ", ".join(f"R{d.get('race')}" for d in _dead) or "?"
            _evidence = "; ".join(
                "R{}: {}".format(
                    d.get("race"),
                    ", ".join(
                        "{}={}".format(c, p or "?")
                        for c, p in _cand_positions(d).items()
                    ),
                )
                for d in _dead
            )
            notes = (
                f"Auto-settled (LOST — dead leg(s) {_dead_races}, "
                f"requirement {sorted(requirement)} not met)"
                + (f" | evidence {_evidence}" if _evidence else "")
            )
            ok = True if dry_run else (
                gov.settle_exotic_bet(bet.bet_id, 0.0, notes) if gov else False
            )
            won = False
            pool_return = 0.0
        else:
            return None

        if not ok:
            _record_pending(
                bet.bet_id, "settle_failed",
                "governor refused settlement write",
                getattr(bet, "track", ""), ticket["pool_type"],
            )
            return None
        if dry_run:
            # Shadow mode (Oct-2026): return the verdict so a superseded
            # ticket can be scored read-only. No ledger movement, no notify.
            return {
                "bet_id": bet.bet_id,
                "won": won,
                "pool_return": pool_return,
                "notes": notes,
                "dry_run": True,
            }
        logger.info(
            "Auto-settled exotic: %s (%s) - %s (%s)",
            bet.horse, getattr(bet, "track", ""), "WON" if won else "LOST", notes,
        )
        try:
            _notify_exotic = True
            if gov and hasattr(gov, "mark_notified"):
                _notify_exotic = gov.mark_notified(bet.bet_id, won)
            if _notify_exotic and brain and brain.strike and brain.strike.telegram:
                await brain.strike.telegram.send_bet_result(
                    horse=bet.horse,
                    track=getattr(bet, "track", ""),
                    race_number=getattr(bet, "race_number", 0),
                    won=won,
                    stake=getattr(bet, "stake", 0.0),
                    returns=pool_return if won else 0.0,
                    profit_loss=(pool_return - float(getattr(bet, "stake", 0.0))) if won else -float(getattr(bet, "stake", 0.0)),
                    ref=_tag().strip("[]"),
                )
        except Exception as tg_err:
            logger.warning(f"{_tag()} Failed to dispatch Telegram exotic result: {tg_err}")
        return {
            "bet_id": bet.bet_id,
            "horse": bet.horse,
            "track": getattr(bet, "track", ""),
            "race_number": getattr(bet, "race_number", 0),
            "won": won,
            "notes": notes,
        }

    async def _shadow_score_superseded(self, gov, brain) -> int:
        """Score superseded exotic tickets read-only (Oct-2026).

        Supersede voids the earlier ticket *before* the replacement is
        recorded, so a daily pick that would have won vanishes from the
        ledger without a trace (21-Oct-2026 Durbanville: a 6/6 BIPOT worth
        R139.68 was replaced by a loser and the ledger only showed the
        void). Stamp what the voided row would have paid so the audit trail
        keeps it; compare against the replacement's result to see the real
        cost of the supersede (a shadow WON beside a replacement WON is not
        a loss and must never be summed into the ledger).

        Read-only: no bankroll movement, no Telegram. A ticket whose
        dividend is not published yet returns None and is retried next
        cycle. Returns the number of rows annotated.
        """
        scored = 0
        try:
            rows = list(getattr(gov, "_bets", []) or [])
        except Exception:
            return 0
        for bet in rows:
            try:
                if str(getattr(bet, "status", "")) != "VOID":
                    continue
                notes = str(getattr(bet, "notes", "") or "")
                if "superseded" not in notes.lower() or "shadow:" in notes:
                    continue
                if not hasattr(gov, "annotate_notes"):
                    return scored
                res = await self._settle_exotic_ticket(
                    bet, None, brain, dry_run=True
                )
                if not res:
                    continue
                if res.get("won"):
                    frag = f"shadow: WON R{float(res.get('pool_return') or 0.0):.2f}"
                else:
                    frag = "shadow: LOST"
                if gov.annotate_notes(bet.bet_id, frag):
                    scored += 1
                    logger.info(
                        "Shadow-scored superseded ticket %s: %s",
                        bet.bet_id, frag,
                    )
            except Exception as e:
                logger.debug(
                    f"Shadow scoring skipped for {getattr(bet, 'bet_id', '?')}: {e}"
                )
        return scored

    async def check_and_settle_open_bets(
        self, max_age_days: int = MAX_SETTLE_AGE_DAYS
    ) -> List[Dict]:
        """
        Main entry point: check all open bets and auto-settle if result found.
        Settles BOTH winning and losing bets once race results are confirmed.
        Bets older than max_age_days are DEFERRED (left PENDING for manual
        review) — settling them against recent results would usually hit the
        wrong race. Unparseable dates fail open (settled normally).
        Returns list of settled bet records.
        """
        try:
            from core_agent.core.strike_brain import brain
        except Exception as brain_import_err:
            logger.debug(f"strike_brain unavailable, using injected governor: {brain_import_err}")
            brain = None
        gov = self.governor or (brain.strike.bankroll if brain and brain.strike else None)
        if not gov:
            return []

        # Force a fresh volume view: long-lived/overlapping containers settle
        # from stale reads otherwise (Sep-2026: same bets settled+notified 2x).
        try:
            from core_agent.core.volume_sync import sync_volume

            sync_volume(max_age_secs=120)
        except Exception:
            pass

        # Shadow sweep (Oct-2026): runs even when the open book is empty, so
        # a superseded winner still gets its verdict recorded once the tote
        # dividend publishes. Read-only — no bankroll movement.
        try:
            await self._shadow_score_superseded(gov, brain)
        except Exception as _shadow_err:
            logger.debug(f"Shadow sweep skipped: {_shadow_err}")

        open_bets = gov.get_open_bets()
        if not open_bets:
            return []

        from core_agent.core.correlation import bind as _bind_cid, new_id as _new_cid, tag as _tag

        _bind_cid(_new_cid("settle"))
        logger.info(f"{_tag()} settle run: {len(open_bets)} open bets")

        settled = []
        deferred: List[str] = []
        _nr_cache = {}  # lazy {date: {(course, race, horse)}} scratched sets
        # Cheap expiry sweep FIRST (Oct-2026): the evaluation loop below is
        # newest-first with a time budget, so ancients at the tail were
        # never reached and never expired. This pass needs no network and
        # always runs to completion.
        try:
            for _b in list(open_bets):
                _age = _bet_age_days(getattr(_b, "date", None))
                _cap = 3 if _is_exotic_bet(_b) else max_age_days
                if _age is not None and _age > _cap:
                    if gov and hasattr(gov, "expire_stale_bet"):
                        gov.expire_stale_bet(_b.bet_id)
                        deferred.append(f"{_b.bet_id} (expired, {_age}d old)")
            open_bets = [b for b in gov.get_open_bets()] if gov and hasattr(gov, "get_open_bets") else open_bets
        except Exception as _exp_err:
            logger.debug(f"Expiry sweep failed: {_exp_err}")
        # Newest-first (Oct-2026): the loop used to chew oldest-first and a
        # few slow ancients burned the whole cycle budget, starving fresh
        # tickets forever. Plus a hard budget so one cycle can never wedge.
        _loop_start = datetime.now().timestamp()
        try:
            open_bets = sorted(
                open_bets,
                key=lambda b: (
                    str(getattr(b, "date", "") or ""),
                    str(getattr(b, "bet_id", "") or ""),
                ),
                reverse=True,
            )
        except Exception:
            pass
        for bet in open_bets:
            if datetime.now().timestamp() - _loop_start > 150:
                logger.info(
                    "%s settle budget exhausted, remainder drains next cycle",
                    _tag(),
                )
                break
            age = _bet_age_days(getattr(bet, "date", None))
            # Exotics go stale fast: ATR live covers today/yesterday and old
            # pool tickets evidently can't always be verified (Oct-2026:
            # week-old Jackpots clogged OPEN forever while tonight's card
            # needed the book clean). Cap exotics at 3 days pending.
            cap = 3 if _is_exotic_bet(bet) else max_age_days
            if age is not None and age > cap:
                # Over-age bets can never be verified (ATR serves today /
                # yesterday only) — expire them out of the open book instead
                # of letting PENDINGs pile up forever. No money moves.
                try:
                    if gov and hasattr(gov, "expire_stale_bet"):
                        gov.expire_stale_bet(bet.bet_id)
                except Exception as exp_err:
                    logger.debug(f"Expire failed for {bet.bet_id}: {exp_err}")
                deferred.append(f"{bet.bet_id} ({bet.horse} @ {bet.track} R{bet.race_number}, {age}d old)")
                continue
            # Pre-race guard (Oct-2026: Taking A Risk settled LOST hours before
            # Vaal R7 ran — stale snippets scored a future race). If the bet is
            # dated today and its off-time is still ahead, NO evidence can be
            # real; skip and leave PENDING. Unknown off-time fails open.
            try:
                _today_iso = date.today().isoformat()
                _bet_day = str(getattr(bet, "date", "") or "")[:10]
                if _bet_day and _bet_day >= _today_iso:
                    _base = getattr(gov, "data_dir", None)
                    _off = _find_race_time(
                        _base, getattr(bet, "track", ""),
                        getattr(bet, "race_number", 0),
                        getattr(bet, "date", None)) if _base else None
                    if _off and ":" in str(_off):
                        from datetime import datetime as _dt
                        try:
                            from zoneinfo import ZoneInfo as _ZI
                            _now = _dt.now(_ZI("Africa/Johannesburg")).strftime("%H:%M")
                        except Exception:
                            _now = _dt.now().strftime("%H:%M")
                        if f"{int(_hh):02d}:{int(_mm):02d}" > _now:
                            logger.info(
                                f"{_tag()} Pre-race skip: {bet.horse} @ {bet.track} "
                                f"R{bet.race_number} off {_off} (now {_now})")
                            continue
            except Exception as _pre_err:
                logger.debug(f"Pre-race check skipped for {bet.bet_id}: {_pre_err}")
            if _is_exotic_bet(bet):
                # Duplicate recordings (same track/date/ticket, e.g. from
                # overlapping monitor runs) — keep the earliest, cancel the
                # rest with stake refund. Same ticket means same bankers:
                # a rescan with different selections is a NEW ticket even on
                # identical pool+legs (Oct-2026: selections-blind cancel
                # would eat improved tickets).
                def _bankers(of) -> tuple:
                    try:
                        import json as _j
                        data = _j.loads(getattr(of, "notes", "") or "{}")
                        out = []
                        for c in (data.get("combinations") or []):
                            b = (c or {}).get("banker")
                            out.append(
                                b.get("name") if isinstance(b, dict) else str(b or "")
                            )
                        return tuple(out)
                    except Exception:
                        return ()
                try:
                    my_key = (
                        str(getattr(bet, "track", "") or "").lower(),
                        str(getattr(bet, "date", "") or ""),
                        str(getattr(bet, "horse", "") or ""),
                        _bankers(bet),
                    )
                    older = [
                        o for o in open_bets
                        if o is not bet
                        and (
                            str(getattr(o, "track", "") or "").lower(),
                            str(getattr(o, "date", "") or ""),
                            str(getattr(o, "horse", "") or ""),
                            _bankers(o),
                        ) == my_key
                        and str(getattr(o, "bet_id", "")) < str(getattr(bet, "bet_id", ""))
                    ]
                    if older and gov and hasattr(gov, "cancel_pending_bet"):
                        gov.cancel_pending_bet(
                            bet.bet_id,
                            f"duplicate of {older[0].bet_id} (same ticket recorded twice)",
                        )
                        logger.info(
                            "Cancelled duplicate exotic ticket %s (kept %s)",
                            bet.bet_id, getattr(older[0], "bet_id", "?"),
                        )
                        continue
                except Exception as dupe_err:
                    logger.debug(f"Dedupe check failed for {bet.bet_id}: {dupe_err}")
                # Leg-based exotic settlement (ATR placed results + tote
                # dividends). Settles LOST on dead legs, WON with a scraped
                # dividend, else honestly leaves PENDING.
                try:
                    exotic_rec = await self._settle_exotic_ticket(bet, gov, brain)
                except Exception as exo_err:
                    logger.debug(f"Exotic settle failed for {bet.bet_id}: {exo_err}")
                    exotic_rec = None
                if exotic_rec:
                    settled.append(exotic_rec)
                continue
            # Off-time gate: never settle a race that hasn't run yet. This is
            # what fabricated this morning's LOSTs for upcoming Vaal races.
            try:
                off = self._race_off_datetime(
                    bet.track, bet.race_number, getattr(bet, "date", None)
                )
            except Exception:
                off = None
            if off is None:
                # Fail CLOSED when the race is today or still to come. This
                # used to be "unknown off-time = no gate", so one empty
                # snapshot window (Nov-2026: Betway 403s blanked the card
                # between 05:00 and 08:00 UTC) removed the only thing standing
                # between a live card and a fabricated result. If we cannot
                # say when a race starts, we cannot say it has finished.
                #
                # Only an ISO-dated bet on/after today is gated: an older bet
                # has plainly run, and an unparseable date keeps the old
                # fail-open behaviour (see test_unparseable_date_fails_open).
                try:
                    _bd = date.fromisoformat(str(getattr(bet, "date", "") or "")[:10])
                except (ValueError, TypeError):
                    _bd = None
                if _bd is not None and _bd >= date.today():
                    logger.info(
                        "%s Off-time unknown for %s @ %s R%s (dated %s) — "
                        "cannot settle yet, staying PENDING",
                        _tag(), bet.horse, bet.track, bet.race_number, _bd,
                    )
                    continue
            else:
                if off.tzinfo is None:
                    off = off.replace(tzinfo=_SAST)
                if datetime.now(_SAST) < off + timedelta(minutes=OFF_TIME_GRACE_MINUTES):
                    logger.debug(
                        "Skipping %s (%s R%s): off %s, not run yet",
                        bet.bet_id, bet.track, bet.race_number, off.strftime("%H:%M"),
                    )
                    continue
            # Non-runner void: a scratched horse can neither win nor lose —
            # refund the stake (VOID) instead of fabricating a result.
            # (Sep-2026: Nkandla Gold + Got The Look scratched at Vaal while
            # the meeting stayed OPEN.) Exotics skip this: one scratched leg
            # candidate doesn't kill a multi-horse ticket.
            if not _is_exotic_bet(bet):
                try:
                    _bet_day = str(getattr(bet, "date", "") or "")[:10]
                    if _bet_day not in _nr_cache:
                        _nr_cache[_bet_day] = set()
                        _nr_data_dir = getattr(gov, "data_dir", None) or getattr(
                            getattr(brain, "strike", None), "data_dir", None)
                        if _nr_data_dir:
                            from core_agent.core.strike_tips import _snapshot_non_runners
                            _nr_cache[_bet_day] = _snapshot_non_runners(
                                _nr_data_dir, _bet_day)
                    _bt = _track_key(getattr(bet, "track", ""))
                    _br = int(getattr(bet, "race_number", 0) or 0)
                    _is_nr = any(
                        _track_key(c) == _bt and r == _br and self._fuzzy_match(h, str(bet.horse)) >= 0.55
                        for (c, r, h) in _nr_cache[_bet_day]
                    )
                except Exception as nr_err:
                    logger.debug(f"NR check skipped for {bet.bet_id}: {nr_err}")
                    _is_nr = False
                # Snapshot-only NR detection misses historical meetings (the
                # snapshot no longer lists yesterday's card), which stranded
                # scratched singles as PENDING until the age cap expired them
                # (Oct-2026: Vaal Hat's Queen / Astrophile, finish:0). The
                # Raceform archive still proves the scratch for its own day.
                if not _is_nr:
                    try:
                        _nr_iso = str(getattr(bet, "date", "") or "")[:10]
                        _nr_age = _bet_age_days(_nr_iso)
                        if (_nr_iso and _nr_age is not None
                                and 0 <= _nr_age <= RACEFORM_PLACING_MAX_AGE_DAYS):
                            _is_nr = await self._raceform_non_runner(
                                getattr(bet, "track", ""), _nr_iso,
                                int(getattr(bet, "race_number", 0) or 0),
                                str(bet.horse),
                            )
                    except Exception as nr_rf_err:
                        logger.debug(
                            f"Raceform NR check skipped for {bet.bet_id}: {nr_rf_err}")
                if _is_nr and gov and hasattr(gov, "cancel_pending_bet"):
                    try:
                        if gov.cancel_pending_bet(
                            bet.bet_id, f"scratched (non-runner) — stake refunded"):
                            logger.info(
                                f"{_tag()} Auto-void: {bet.horse} at {bet.track} "
                                f"R{bet.race_number} scratched (NR)")
                            settled.append({
                                "bet_id": bet.bet_id,
                                "horse": bet.horse,
                                "track": bet.track,
                                "race_number": bet.race_number,
                                "won": None,
                                "void": True,
                                "notes": "Scratched (NR) — stake refunded",
                            })
                    except Exception as void_err:
                        logger.debug(f"NR void failed for {bet.bet_id}: {void_err}")
                    continue
            # 0. Structured proof first: merged day results (monitor cache +
            # Raceform archive, ATR backstop). On a hit the DDGS text search
            # below is skipped entirely.
            settle_needed = False
            won = False
            notes = ""
            try:
                _structured = await self._structured_placing(
                    bet.track, bet.race_number, bet.horse, getattr(bet, "date", None)
                )
            except Exception as struct_err:
                logger.debug(f"Structured placing skipped for {bet.bet_id}: {struct_err}")
                _structured = None
            if _structured:
                _placed, _winner = _structured
                if _placed == "1st":
                    won = True
                    notes = "Auto-settled (WINNER confirmed, structured)"
                    _log_settled_winner(bet, bet.horse)
                else:
                    won = False
                    if _winner:
                        notes = f"Auto-settled (LOST - 1st was {_winner})"
                    else:
                        notes = f"Auto-settled (LOST - unplaced {_placed}, structured)"
                    _log_settled_winner(bet, _winner or bet.horse)
                settle_needed = True
            else:
                result_text = await self._search_result(bet.track, bet.race_number, bet_date=bet.date)
                if not result_text:
                    continue

                # 1. Text fallback — skipped when structured proof already spoke.
                if not settle_needed:
                    winner, confidence = self._extract_winner(result_text, [bet.horse])
                    settle_needed = False
                    won = False
                    notes = ""

                    if winner and confidence >= 0.55:
                        won = True
                        settle_needed = True
                        notes = f"Auto-settled (WINNER confirmed, confidence={confidence:.0%})"
                        _log_settled_winner(bet, winner)
                    else:
                        # 2. A DIFFERENT SPELLING of our own horse is still a
                        # win ("BE THE ONE" vs "Be The One"). Anything else in
                        # scraped text is NOT evidence of a loss.
                        #
                        # Free text may prove a WIN; it may never prove a LOSS
                        # (Nov-2026). `_search_result` returns whatever DDGS
                        # hands back — a soup of unrelated snippets. For Vaal
                        # R5 it returned a 2022 US reprint ending "Mo Donegal
                        # finishes 1st at Belmont Stakes"; the old code took
                        # that as "the winner was someone else" and settled the
                        # ticket LOST six minutes after the tip, four hours
                        # before the off. The text never mentioned South Africa
                        # — it matched "vaal" only through restaurant listings
                        # ("Vaal Mall", "Feathers Guesthouse").
                        #
                        # A LOST verdict now requires structured, date-scoped
                        # proof (monitor cache / Raceform archive / ATR), which
                        # `_structured_placing` above already provides.
                        confirmed_winner = self._extract_race_winner(result_text)
                        if confirmed_winner:
                            match_score = self._fuzzy_match(confirmed_winner, bet.horse)
                            if match_score >= 0.55:
                                won = True
                                settle_needed = True
                                notes = f"Auto-settled (WINNER: {confirmed_winner}, confidence={match_score:.0%})"
                                _log_settled_winner(bet, confirmed_winner)
                            else:
                                logger.info(
                                    "%s Unconfirmed winner %r for %s @ %s R%s — "
                                    "free text cannot prove a loss, staying PENDING",
                                    _tag(), confirmed_winner, bet.horse,
                                    bet.track, bet.race_number,
                                )

            if settle_needed:
                settled_ok = False
                placed = None
                try:
                    placed = await self._atr_placing(
                        bet.track, bet.race_number, bet.horse, getattr(bet, "date", None)
                    )
                except Exception as place_err:
                    logger.debug(f"Placing lookup skipped for {bet.bet_id}: {place_err}")
                try:
                    if brain and brain.strike:
                        # settle_bet returns a status dict (never raises on a
                        # failed settle) — honor its "settled" flag instead of
                        # assuming success, or we log/notify phantom settles.
                        _res = brain.strike.settle_bet(bet.bet_id, won=won, notes=notes, placed=placed)
                        settled_ok = bool(_res.get("settled")) if isinstance(_res, dict) else bool(_res)
                except Exception as brain_err:
                    logger.debug(f"Brain settle fallback to governor: {brain_err}")

                if not settled_ok and gov:
                    settled_ok = gov.settle_bet(bet.bet_id, won=won, notes=notes, placed=placed)

                if settled_ok:
                    logger.info(
                        f"{_tag()} Auto-settled: {bet.horse} at {bet.track} R{bet.race_number} - {'WON' if won else 'LOST'} ({notes})"
                    )
                    # Confirmed values only: the local bet object may be stale
                    # when settlement ran in another process (brain path), so
                    # never read actual_return off it (Sep-2026: WON posted
                    # with R0, LOST posted with the win amount).
                    _stake = float(getattr(bet, "stake", 0.0) or 0.0)
                    _returns = float(getattr(bet, "potential_return", 0.0) or 0.0) if won else 0.0
                    profit_loss = _returns - _stake if won else -_stake
                    try:
                        _notify = True
                        if gov and hasattr(gov, "mark_notified"):
                            _notify = gov.mark_notified(bet.bet_id, won)
                        if _notify and brain and brain.strike and brain.strike.telegram:
                            await brain.strike.telegram.send_bet_result(
                                horse=bet.horse,
                                track=bet.track,
                                race_number=bet.race_number,
                                won=won,
                                stake=_stake,
                                returns=_returns,
                                profit_loss=profit_loss,
                                ref=_tag().strip("[]"),
                            )
                    except Exception as tg_err:
                        logger.warning(f"{_tag()} Failed to dispatch Telegram result alert: {tg_err}")

                    settled.append(
                        {
                            "bet_id": bet.bet_id,
                            "horse": bet.horse,
                            "track": bet.track,
                            "race_number": bet.race_number,
                            "won": won,
                            "notes": notes,
                        }
                    )

        if deferred:
            logger.info(
                "Deferred %d stale bet(s) older than %dd for manual review: %s",
                len(deferred), max_age_days, "; ".join(deferred[:10]),
            )

        # D1 memory mirror: settled outcomes so search_past_races learns from
        # real results, not just cards. Best effort — never breaks settlement.
        if settled:
            try:
                from core_agent.core.cf_push import push_insight

                _by_id = {getattr(b, "bet_id", ""): b for b in open_bets}
                for _rec in settled:
                    if _rec.get("void"):
                        continue  # NR voids refund the stake; not a result
                    _b = _by_id.get(_rec.get("bet_id", ""))
                    _stake = float(getattr(_b, "stake", 0.0) or 0.0) if _b is not None else 0.0
                    _ret = float(getattr(_b, "actual_return", 0.0) or 0.0) if _b is not None else 0.0
                    _outcome = "WON" if _rec.get("won") else "LOST"
                    _trk = str(_rec.get("track", "") or "")
                    _rn = _rec.get("race_number", 0)
                    _dt = str(getattr(_b, "date", "") or "")[:10] if _b is not None else ""
                    await push_insight(
                        doc_id=f"result-{_dt or 'nodate'}-{_trk.lower()}-r{_rn}-{_rec.get('bet_id', '')}",
                        horse=str(_rec.get("horse", "")),
                        content=(
                            f"RESULT {_outcome}: {_rec.get('horse', '')} R{_rn} @ {_trk} "
                            f"(stake R{_stake:.2f}, return R{_ret:.2f}). {_rec.get('notes', '')}"
                        ),
                        insight_type="race_result",
                        track=_trk,
                        race_number=_rn,
                        date=_dt,
                    )
            except Exception as e:
                logger.debug(f"D1 result mirror skipped: {e}")
        return settled
