"""Structured form evidence for Dream/analysis (UK + SA), cached per meeting.

Builds compact per-runner evidence from already-cached sources (snapshot
runner fields, Betfair form cache, harvested PDF text). The result is cached
to disk so it is not recomputed/re-fetched on every dream cycle.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from typing import Any, Dict, List

from core_agent.config.paths import DATA_DIR


CACHE_DIR = os.path.join(str(DATA_DIR), "form_evidence_cache")
CACHE_TTL_SECS = 6 * 3600


def _safe_name(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s or "").lower()).strip("_")[:60]


def _cache_path(track: str, race_number: Any, day: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    return os.path.join(CACHE_DIR, f"{_safe_name(track)}_r{_safe_name(race_number)}_{_safe_name(day)}.json")


def _load_pdf_text(track: str) -> str:
    """Best-effort: load cached Computaform/Tips PDF raw text for SA tracks."""
    pdf_dir = os.path.join(str(DATA_DIR), "pdf_cache")
    if not os.path.isdir(pdf_dir):
        return ""
    track_l = str(track or "").lower()
    best = ("", 0.0)
    for name in os.listdir(pdf_dir):
        if not name.endswith(".json") or "computaform" not in name.lower():
            continue
        if track_l and track_l not in name.lower():
            continue
        path = os.path.join(pdf_dir, name)
        try:
            mtime = os.path.getmtime(path)
            if time.time() - mtime > 48 * 3600:
                continue
            with open(path) as f:
                data = json.load(f)
            text = str(data.get("raw_text") or "")
            if len(text) > best[1]:
                best = (text, float(len(text)))
        except Exception:
            continue
    return best[0][:12000]


def _runner_pdf_snippet(pdf_text: str, runner_name: str) -> str:
    if not pdf_text or not runner_name:
        return ""
    name = str(runner_name).strip()
    if len(name) < 3:
        return ""
    # Find a window around the horse name mention.
    pat = re.compile(re.escape(name), re.IGNORECASE)
    m = pat.search(pdf_text)
    if not m:
        # try surname/last token
        parts = [p for p in re.split(r"\s+", name) if len(p) > 3]
        if not parts:
            return ""
        m = re.search(re.escape(parts[-1]), pdf_text, re.IGNORECASE)
    if not m:
        return ""
    start = max(0, m.start() - 120)
    end = min(len(pdf_text), m.end() + 420)
    snippet = " ".join(pdf_text[start:end].split())
    return snippet[:500]


def build_runner_evidence(track: str, race_number: Any, runners: List[Dict[str, Any]], *, day: str = "") -> Dict[str, Any]:
    day = day or datetime.now().strftime("%Y-%m-%d")
    path = _cache_path(track, race_number, day)
    try:
        if os.path.exists(path) and (time.time() - os.path.getmtime(path) < CACHE_TTL_SECS):
            with open(path) as f:
                cached = json.load(f)
            if isinstance(cached, dict) and cached.get("runners"):
                return cached
    except Exception:
        pass

    pdf_text = _load_pdf_text(track)
    evidence = []
    for r in (runners or [])[:16]:
        if not isinstance(r, dict):
            continue
        name = r.get("name") or r.get("horse") or ""
        item = {
            "name": name,
            "number": r.get("number"),
            "odds": r.get("odds"),
            "form": r.get("form") or r.get("recentForm"),
            "age": r.get("age"),
            "weight": r.get("weight"),
            "draw": r.get("draw") or r.get("stall"),
            "jockey": r.get("jockey") or r.get("jockeyName"),
            "trainer": r.get("trainer") or r.get("trainerName"),
            "or": r.get("official_rating") or r.get("rating"),
            "days_since_run": r.get("daysSinceRun"),
            "gear": r.get("gear"),
            "comment": (r.get("runner_comments") or r.get("comment") or r.get("timeForm") or "")[:280],
            "pdf_form_snippet": _runner_pdf_snippet(pdf_text, name),
        }
        # drop empty keys
        item = {k: v for k, v in item.items() if v not in (None, "", [])}
        if item.get("name"):
            evidence.append(item)

    payload = {
        "track": track,
        "race_number": race_number,
        "day": day,
        "generated_at": datetime.now().isoformat(),
        "source": "cached_racecard+betfair+pdf_text",
        "runners": evidence,
    }
    try:
        with open(path, "w") as f:
            json.dump(payload, f, indent=2, default=str)
    except Exception:
        pass
    return payload


def render_evidence_text(payload: Dict[str, Any], limit: int = 10) -> str:
    runners = (payload or {}).get("runners") or []
    lines = []
    for r in runners[:limit]:
        bits = [str(r.get("name", "?"))]
        for k in ("odds", "form", "or", "days_since_run", "draw", "weight", "jockey", "trainer", "gear"):
            v = r.get(k)
            if v not in (None, ""):
                bits.append(f"{k}={v}")
        comment = str(r.get("comment") or "").strip()
        if comment:
            bits.append(f"comment={comment[:160]}")
        pdf = str(r.get("pdf_form_snippet") or "").strip()
        if pdf:
            bits.append(f"pdf={pdf[:180]}")
        lines.append(" | ".join(bits))
    return "\n".join(lines)
