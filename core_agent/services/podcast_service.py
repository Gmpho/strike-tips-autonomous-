"""Swarm Podcast Service — Script Generation, Persistence & Autonomous Daily Producer.

Stores generated episodes (both user-triggered per-race and daily autonomous
multi-region roundups) on the persistent data volume (`/app/data/podcasts.json`),
synced across Modal containers via `volume_sync`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core_agent.config.paths import DATA_DIR
from core_agent.core.volume_sync import sync_volume
from core_agent.skills.league.regions import region_of

logger = logging.getLogger("podcast-service")

PODCASTS_PATH = DATA_DIR / "podcasts.json"
MAX_SAVED_EPISODES = 30
MAX_SYNTH_CHARS = 1000

GEMINI_SCRIPT_MODEL = "gemini-3.8-flash"
GEMINI_SAFE_MODEL = "gemini-2.5-flash"
GEMMA4_SCRIPT_MODEL = "gemma-4-31b-it"
GROQ_SCRIPT_MODEL = "openai/gpt-oss-120b"

SWARM_ROSTER: Dict[str, Dict[str, str]] = {
    "host": {"name": "Sipho Ndlovu", "title": "Lead Paddock Presenter", "voice": "Kore", "avatar": "🎙️"},
    "analyst": {"name": "Gareth Vance", "title": "Senior Form & Speed Analyst", "voice": "Charon", "avatar": "🏇"},
    "stats": {"name": "Dr. Elena Becker", "title": "Bayesian Edge & Kelly Modeler", "voice": "Zephyr", "avatar": "📊"},
    "scout": {"name": "Tebogo Molefe", "title": "Trackside Scout & Going Reporter", "voice": "Puck", "avatar": "🔍"},
}


def _commit_volume() -> None:
    if not os.getenv("MODAL_TASK_ID"):
        return
    try:
        import modal
        modal.Volume.from_name("strike-tips-data").commit()
    except Exception as exc:
        logger.debug("Podcast volume commit skipped: %s", exc)


def load_episodes() -> List[Dict[str, Any]]:
    """Load saved podcast episodes sorted newest-first."""
    try:
        sync_volume(max_age_secs=15)
    except Exception:
        pass
    if not PODCASTS_PATH.exists():
        return []
    try:
        data = json.loads(PODCASTS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            eps = data.get("episodes", [])
        elif isinstance(data, list):
            eps = data
        else:
            eps = []
        return [e for e in eps if isinstance(e, dict) and e.get("id")]
    except Exception as exc:
        logger.warning("Failed to read podcasts.json: %s", exc)
        return []


def save_episode(
    episode: Dict[str, Any],
    *,
    kind: str = "manual",
    regions: Optional[List[str]] = None,
    autonomous_date: Optional[str] = None,
    owner_user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist an episode to podcasts.json, deduplicating by id and keeping latest 30."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    episodes = load_episodes()

    ep_id = str(episode.get("id") or f"pod-{int(time.time() * 1000)}")
    record = {
        **episode,
        "id": ep_id,
        "kind": episode.get("kind") or kind,
        "regions": episode.get("regions") or (regions or []),
        "createdAt": episode.get("createdAt") or datetime.now(timezone.utc).isoformat(),
    }
    if owner_user_id and kind != "autonomous":
        record["owner_user_id"] = str(owner_user_id)
    if autonomous_date:
        record["autonomousDate"] = autonomous_date

    # Deduplicate by id (or autonomousDate for daily autonomous runs)
    filtered = [
        e for e in episodes
        if e.get("id") != ep_id
        and not (autonomous_date and e.get("kind") == "autonomous" and e.get("autonomousDate") == autonomous_date)
    ]
    updated = [record, *filtered][:MAX_SAVED_EPISODES]

    tmp_path = PODCASTS_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps({"episodes": updated}, indent=2), encoding="utf-8")
    tmp_path.replace(PODCASTS_PATH)
    _commit_volume()
    return record


def _parse_json_salvage(raw_text: str) -> Dict[str, Any]:
    """Parse LLM JSON output, salvaging truncated dialogue turns if token-capped."""
    cleaned = re.sub(r"```json\s*|```\s*", "", raw_text or "").strip()
    try:
        return json.loads(cleaned)
    except Exception:
        salvaged = re.sub(r",\s*\{[^{}]*$", "", cleaned)
        salvaged = re.sub(r',\s*"[^"]*$|,\s*\[[^\]]*$', "", salvaged)
        if not salvaged.endswith("}"):
            if '"dialogue"' in salvaged and not salvaged.rstrip().endswith("]"):
                salvaged = salvaged.rstrip().rstrip(",") + "]}"
            else:
                salvaged = salvaged.rstrip().rstrip(",") + "}"
        return json.loads(salvaged)


def _format_dialogue(raw_dialogue: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    turns: List[Dict[str, Any]] = []
    for turn in (raw_dialogue or [])[:10]:
        if not isinstance(turn, dict):
            continue
        role_key = str(turn.get("speaker") or "host").lower()
        if role_key not in SWARM_ROSTER:
            role_key = "host"
        meta = SWARM_ROSTER[role_key]
        text = str(turn.get("text") or "").strip()[:MAX_SYNTH_CHARS]
        if not text:
            continue
        turns.append({
            "speaker": role_key,
            "speakerName": meta["name"],
            "roleTitle": meta["title"],
            "voice": meta["voice"],
            "avatar": meta["avatar"],
            "text": text,
        })
    return turns


async def _call_gemini_script(prompt: str, model: str, api_key: str) -> Dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.7,
            "maxOutputTokens": 2400,
            "responseMimeType": "application/json",
        },
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini ({model}) HTTP {resp.status_code}: {resp.text[:250]}")
        data = resp.json()
    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return _parse_json_salvage(raw_text)


async def _call_groq_script(prompt: str, api_key: str) -> Dict[str, Any]:
    url = "https://api.groq.com/openai/v1/chat/completions"
    payload = {
        "model": GROQ_SCRIPT_MODEL,
        "messages": [
            {"role": "system", "content": "You are an award-winning racing podcast scriptwriter. Return ONLY valid JSON."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "max_tokens": 2000,
        "response_format": {"type": "json_object"},
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Groq HTTP {resp.status_code}: {resp.text[:250]}")
        data = resp.json()
    raw_text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "{}")
    return _parse_json_salvage(raw_text)


def _extract_race_num(race_number: Optional[str]) -> Optional[str]:
    if not race_number:
        return None
    m = re.search(r"(\d+)", str(race_number))
    return m.group(1) if m else None


def gather_swarm_pdf_and_scan_context(
    track: Optional[str] = None,
    race_number: Optional[str] = None,
    regions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Gather cached SA/UK PDF form, Daily Tipping Sheet, Telegram daily scan, and ATR signals."""
    try:
        sync_volume(max_age_secs=15)
    except Exception:
        pass

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pdf_dir = DATA_DIR / "pdf_cache"
    track_clean = re.sub(r"[^a-z0-9]", "", (track or "").lower())
    race_num = _extract_race_num(race_number)

    sections: List[str] = []
    counts = {
        "pdfTipsFound": 0,
        "computaformRunners": 0,
        "telegramScanBets": 0,
        "atrSignals": 0,
    }

    # 1. SA & UK TAB Daily Tipping Sheet (pdf_cache/any_daily_tips_*.json)
    if pdf_dir.exists():
        tips_path = pdf_dir / f"any_daily_tips_{today_str}.json"
        if not tips_path.exists():
            candidates = sorted(pdf_dir.glob("any_daily_tips_*.json"), reverse=True)
            tips_path = candidates[0] if candidates else tips_path
        if tips_path.exists():
            try:
                tips_data = json.loads(tips_path.read_text(encoding="utf-8"))
                tips_date = tips_data.get("date") or today_str
                raw_text = str(tips_data.get("raw_text") or "")
                parsed_tips = tips_data.get("parsed_tips") or []
                if parsed_tips:
                    counts["pdfTipsFound"] = len(parsed_tips)
                    sample_tips = [
                        f"{t.get('track', '')} R{t.get('race', '')}: {t.get('horse', '')} ({t.get('tipster', 'Tip')})"
                        for t in parsed_tips[:6] if isinstance(t, dict)
                    ]
                    if sample_tips:
                        sections.append(f"TAB PDF Tips ({tips_date}): " + "; ".join(sample_tips))
                elif raw_text:
                    # Extract matching track section or BEST BETS from tipping sheet text
                    snippet = ""
                    if track:
                        idx = raw_text.lower().find(track.lower())
                        if idx >= 0:
                            snippet = raw_text[idx : idx + 600].strip()
                    if not snippet:
                        best_idx = raw_text.upper().find("BEST BETS")
                        snippet = (raw_text[best_idx : best_idx + 500] if best_idx >= 0 else raw_text[:500]).strip()
                    if snippet:
                        counts["pdfTipsFound"] = 1
                        sections.append(f"TAB SA/UK Tipping Sheet ({tips_date}):\n{snippet}")
            except Exception as exc:
                logger.debug("PDF tipping sheet read failed: %s", exc)

        # 2. Computaform SA PDF racecard cache (*_computaform_sa_{today}.json)
        cf_files = []
        if track_clean:
            for p in pdf_dir.glob(f"*computaform*_{today_str}.json"):
                if track_clean in re.sub(r"[^a-z0-9]", "", p.name.lower()):
                    cf_files.append(p)
        else:
            cf_files = sorted(pdf_dir.glob(f"*computaform*_{today_str}.json"))[:2]

        for cf_path in cf_files[:2]:
            try:
                cf_data = json.loads(cf_path.read_text(encoding="utf-8"))
                races_map = cf_data.get("races") or {}
                target_race = races_map.get(str(race_num)) if race_num and str(race_num) in races_map else None
                runners_list = (target_race or {}).get("runners") if isinstance(target_race, dict) else cf_data.get("runners") or []
                if runners_list:
                    counts["computaformRunners"] += len(runners_list)
                    cf_lines = [
                        f"{r.get('name', '?')} (Form: {r.get('form', '-')}, Rating: {r.get('official_rating', r.get('rating', '-'))}, Gear: {r.get('gear', '-')})"
                        for r in runners_list[:6] if isinstance(r, dict)
                    ]
                    sections.append(f"Computaform SA PDF ({cf_data.get('track', track or 'SA')}): " + " | ".join(cf_lines))
            except Exception as exc:
                logger.debug("Computaform PDF read failed: %s", exc)

    # 3. Telegram Daily Scan (data/daily_scan_{today}.json)
    scan_path = DATA_DIR / f"daily_scan_{today_str}.json"
    if scan_path.exists():
        try:
            scan_data = json.loads(scan_path.read_text(encoding="utf-8"))
            scan_items: List[str] = []
            if isinstance(scan_data, dict):
                for t_name, races in scan_data.items():
                    if track_clean and track_clean not in re.sub(r"[^a-z0-9]", "", t_name.lower()):
                        continue
                    if not isinstance(races, list):
                        continue
                    for r_entry in races:
                        if not isinstance(r_entry, dict):
                            continue
                        if race_num and str(r_entry.get("race_number", "")) != str(race_num):
                            continue
                        bets = r_entry.get("value_bets") or r_entry.get("bets") or []
                        for b in bets[:3]:
                            if isinstance(b, dict):
                                scan_items.append(
                                    f"{t_name} R{r_entry.get('race_number', '?')}: {b.get('horse', '?')} @ {b.get('odds', '?')} (Edge {b.get('edge_percent', b.get('edge', '?'))}%)"
                                )
            if scan_items:
                counts["telegramScanBets"] = len(scan_items)
                sections.append("Telegram Daily Scan Value Picks: " + " | ".join(scan_items[:8]))
        except Exception as exc:
            logger.debug("Daily scan read failed: %s", exc)

    # 4. UK / IRE ATR Predictor & Market Movers
    atr_items: List[str] = []
    atr_pred_path = DATA_DIR / "atr_predictor_snapshot.json"
    if atr_pred_path.exists():
        try:
            pred_data = json.loads(atr_pred_path.read_text(encoding="utf-8"))
            preds = pred_data.get("predictions") or []
            for p in preds:
                if not isinstance(p, dict):
                    continue
                p_track = str(p.get("track") or p.get("course") or "")
                if track_clean and track_clean not in re.sub(r"[^a-z0-9]", "", p_track.lower()):
                    continue
                pick = p.get("selection") or p.get("horse") or p.get("winner")
                if pick:
                    atr_items.append(f"{p_track} R{p.get('race_number', '?')}: {pick}")
                if len(atr_items) >= 5:
                    break
        except Exception:
            pass
    atr_mov_path = DATA_DIR / "atr_movers_snapshot.json"
    if atr_mov_path.exists() and len(atr_items) < 6:
        try:
            mov_data = json.loads(atr_mov_path.read_text(encoding="utf-8"))
            movers = mov_data.get("movers") or []
            for m in movers:
                if not isinstance(m, dict):
                    continue
                m_track = str(m.get("track") or m.get("course") or "")
                if track_clean and track_clean not in re.sub(r"[^a-z0-9]", "", m_track.lower()):
                    continue
                atr_items.append(f"Mover {m.get('horse', '?')} ({m_track}): {m.get('old_odds', '?')}->{m.get('new_odds', '?')}")
                if len(atr_items) >= 6:
                    break
        except Exception:
            pass
    if atr_items:
        counts["atrSignals"] = len(atr_items)
        sections.append("UK/IRE ATR Intelligence: " + " | ".join(atr_items))

    summary_text = "\n".join(sections)[:2400]
    return {"summaryText": summary_text, **counts}


async def generate_podcast_script(
    *,
    track: str,
    race_number: str,
    topic: str,
    runners: List[Dict[str, Any]],
    engine: str = "gemini",
    regions: Optional[List[str]] = None,
    sa_dark_day: bool = False,
) -> Dict[str, Any]:
    """Generate a Swarm Podcast episode dict using Gemini 3.8 Flash, Gemma 4, or Groq."""
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()

    runners_lines = []
    for r in runners[:10]:
        line = f"- {r.get('name', 'Runner')}: Odds {r.get('odds', 'SP')}"
        if r.get("edge") is not None:
            line += f", Edge {r['edge']}%"
        if r.get("form"):
            line += f", Form {r['form']}"
        if r.get("region"):
            line += f" [{r['region']}]"
        runners_lines.append(line)
    runners_block = "\n".join(runners_lines) or "- Feature contenders pending final declarations."

    region_note = ""
    if regions:
        region_note = f"- Covered Jurisdictions: {', '.join(regions)}\n"
    if sa_dark_day:
        region_note += "- Note: South Africa has no meetings today (Mon/Tue dark day), so the Swarm is covering UK & USA cards.\n"

    intel_ctx = gather_swarm_pdf_and_scan_context(
        track=None if (regions and len(regions) > 1) else track,
        race_number=None if (regions and len(regions) > 1) else race_number,
        regions=regions,
    )
    intel_block = f"\nCached PDF Form, Tipping Sheets & Telegram Scan Intelligence:\n{intel_ctx['summaryText']}\n" if intel_ctx.get("summaryText") else ""

    prompt = (
        'You are producing an episode of the "Strike Swarm Racing Podcast" — an autonomous, lively thoroughbred racing intelligence show.\n'
        f"Show Context:\n"
        f"- Track / Slate: {track}\n"
        f"- Focus: {race_number} ({topic})\n"
        f"{region_note}"
        f"- Key Contenders:\n{runners_block}\n"
        f"{intel_block}\n"
        "The Swarm cast features 4 autonomous AI personalities:\n"
        '1. "host" (Sipho Ndlovu): Energetic paddock anchor, moderates the discussion, frames the odds, keeps banter tight.\n'
        '2. "analyst" (Gareth Vance): Veteran track analyst, studies draw bias, turn of foot, course geometry, and jockey strike rates.\n'
        '3. "stats" (Dr. Elena Becker): Quantitative Bayesian modeler, talks probability edges, Half-Kelly bankroll exposure, market implied prices.\n'
        '4. "scout" (Tebogo Molefe): Paddock scout reporting on the ground (going pen reading, sweat, pre-race parade demeanor, rail bias).\n\n'
        "Write an exciting, crisp 6 to 8 turn podcast dialogue discussing value, threats, and banker selections.\n"
        "Format your output as valid JSON matching this exact structure:\n"
        '{"title": "Short catchy episode title", "headline": "One sentence punchy summary", "summary": ["Key takeaway 1", "Key takeaway 2", "Key takeaway 3"], "dialogue": [{"speaker": "host", "text": "..."}, {"speaker": "analyst", "text": "..."}]}\n'
        "Output raw JSON only."
    )

    eng = (engine or "gemini").lower()
    parsed: Optional[Dict[str, Any]] = None
    last_err: Optional[Exception] = None

    # Honor the requested engine, then fall back through the live provider chain.
    # gemini-3.8-flash can return 503 UNAVAILABLE under load, so 2.5 Flash is the
    # always-available safety net before Groq.
    attempts: List[str] = []
    if eng == "groq":
        attempts = ["groq", "gemini", "gemini_safe"]
    elif eng == "gemma4":
        attempts = ["gemma4", "gemini", "gemini_safe"]
    else:
        attempts = ["gemini", "gemini_safe", "gemma4", "groq"]

    for attempt in attempts:
        try:
            if attempt == "groq" and groq_key:
                parsed = await _call_groq_script(prompt, groq_key)
                break
            if attempt == "gemma4" and gemini_key:
                parsed = await _call_gemini_script(prompt, GEMMA4_SCRIPT_MODEL, gemini_key)
                break
            if attempt == "gemini_safe" and gemini_key:
                parsed = await _call_gemini_script(prompt, GEMINI_SAFE_MODEL, gemini_key)
                break
            if attempt == "gemini" and gemini_key:
                parsed = await _call_gemini_script(prompt, GEMINI_SCRIPT_MODEL, gemini_key)
                break
        except Exception as exc:
            logger.warning("Podcast script attempt (%s) failed: %s", attempt, exc)
            last_err = exc

    if parsed is None:
        raise RuntimeError(str(last_err or "No AI provider keys configured for podcast generation"))

    dialogue = _format_dialogue(parsed.get("dialogue") or [])
    if not dialogue:
        raise RuntimeError("AI returned empty dialogue")

    return {
        "id": f"pod-{int(time.time() * 1000)}",
        "title": parsed.get("title") or f"{track} {race_number} Swarm Roundtable",
        "track": track,
        "raceFocus": race_number,
        "headline": parsed.get("headline") or "Autonomous racing agent consensus and value edge breakdown.",
        "durationEst": f"{max(1, round(len(dialogue) * 0.4))}m {(len(dialogue) * 24) % 60}s",
        "timestamp": datetime.now(timezone.utc).strftime("%H:%M UTC"),
        "dialogue": dialogue,
        "summary": (parsed.get("summary") or [
            "Positive probability edge identified against market consensus",
            "Disciplined Half-Kelly bankroll allocation recommended",
            "Conditions and pace map favor tactical speed",
        ])[:5],
    }


def _load_snapshot_events() -> Dict[str, Any]:
    """Load current market snapshot from disk."""
    try:
        sync_volume(max_age_secs=15)
    except Exception:
        pass
    for name in ("market_snapshot_latest.json", "market_snapshot.json"):
        p = DATA_DIR / name
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                events = data.get("events")
                if isinstance(events, dict) and events:
                    return events
            except Exception:
                continue
    return {}


def select_daily_multi_region_slate(events: Dict[str, Any]) -> Dict[str, Any]:
    """Bucket live snapshot races into SA, UK_IE, and USA and pick feature contenders.

    On Mondays/Tuesdays when SA has 0 meetings, `sa_dark_day` is True and the
    slate seamlessly continues with UK & USA races.
    """
    buckets: Dict[str, List[Dict[str, Any]]] = {"SA": [], "UK_IE": [], "USA": []}
    for eid, ev in (events or {}).items():
        if not isinstance(ev, dict) or ev.get("isFinished"):
            continue
        course = str(ev.get("course") or "").strip()
        if not course:
            continue
        reg = region_of(course)
        if reg not in buckets:
            continue
        runners = ev.get("runners") or []
        priced = [
            r for r in runners
            if isinstance(r, dict) and not r.get("non_runner")
            and isinstance(r.get("odds"), (int, float)) and float(r["odds"]) > 1.0
        ]
        if not runners:
            continue
        buckets[reg].append({
            "id": eid,
            "course": course,
            "raceNumber": ev.get("raceNumber") or "1",
            "t": ev.get("t") or "",
            "region": "UK" if reg == "UK_IE" else reg,
            "pricedCount": len(priced),
            "runners": priced if priced else runners,
        })

    # Sort each bucket to favor priced feature cards with solid fields
    for reg in buckets:
        buckets[reg].sort(key=lambda r: (r["pricedCount"], len(r["runners"])), reverse=True)

    active_regions: List[str] = []
    featured_runners: List[Dict[str, Any]] = []
    tracks_summary: List[str] = []

    sa_dark_day = len(buckets["SA"]) == 0
    order = ("SA", "UK_IE", "USA")
    for reg in order:
        picks = buckets[reg][:2]
        if not picks:
            continue
        label = "UK" if reg == "UK_IE" else reg
        active_regions.append(label)
        for race in picks:
            tracks_summary.append(f"{race['course']} R{race['raceNumber']} ({label})")
            # Top 2 contenders by lowest/best odds or edge
            top_runners = sorted(
                race["runners"],
                key=lambda r: (-(float(r.get("edge") or 0)), float(r.get("odds") or 999) if isinstance(r.get("odds"), (int, float)) else 999),
            )[:2]
            for r in top_runners:
                featured_runners.append({
                    "name": f"{r.get('name', 'Runner')} ({race['course']} R{race['raceNumber']})",
                    "odds": r.get("odds", "SP"),
                    "edge": r.get("edge"),
                    "form": r.get("form"),
                    "region": label,
                })

    return {
        "regions": active_regions,
        "sa_dark_day": sa_dark_day,
        "tracks_summary": tracks_summary,
        "runners": featured_runners,
    }


async def generate_daily_autonomous_podcast(force: bool = False) -> Optional[Dict[str, Any]]:
    """Generate and persist today's autonomous daily multi-region podcast (idempotent)."""
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    existing = load_episodes()
    if not force:
        for ep in existing:
            if ep.get("kind") == "autonomous" and ep.get("autonomousDate") == today_str:
                logger.info("Autonomous podcast for %s already exists (%s)", today_str, ep.get("id"))
                return ep

    events = _load_snapshot_events()
    slate = select_daily_multi_region_slate(events)
    if not slate["regions"]:
        logger.info("No SA/UK/USA races found in snapshot for autonomous podcast on %s", today_str)
        return None

    regions_label = " · ".join(slate["regions"])
    track_label = f"Daily Multi-Region ({regions_label})"
    race_focus = " / ".join(slate["tracks_summary"][:4]) or f"{regions_label} Feature Card"
    topic = (
        "UK & USA International Daily Roundup (SA Dark Day)"
        if slate["sa_dark_day"]
        else "SA, UK & USA Daily Mixed Value Briefing"
    )

    episode = await generate_podcast_script(
        track=track_label,
        race_number=race_focus,
        topic=topic,
        runners=slate["runners"],
        engine="gemini",
        regions=slate["regions"],
        sa_dark_day=slate["sa_dark_day"],
    )
    saved = save_episode(
        episode,
        kind="autonomous",
        regions=slate["regions"],
        autonomous_date=today_str,
    )
    logger.info("Autonomous daily podcast saved: %s (%s)", saved["id"], regions_label)
    return saved
