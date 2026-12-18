"""
Telegram Notifications Skill
Sends value bet alerts, bet confirmations, results, and daily summaries
via Telegram Bot API.

All public send_* methods broadcast to the admin (TELEGRAM_CHAT_ID) AND
every authorized user in the whitelist (users who authenticated via PIN).
Call `send_message(text, admin_only=True)` for sensitive messages (errors).
"""

import logging
import os
from html import escape
import httpx
import asyncio
from typing import Dict, List, Optional

logger = logging.getLogger("telegram-notifier")

# Chats that blocked the bot (Telegram 403). Kept on the data volume so one
# dead recipient can never fail a whole broadcast again (Sep-2026: a single
# blocked subscriber kept every digest in "retry forever" and the user saw
# the same 20 alerts every cycle).
QUARANTINE_FILENAME = "telegram_blocked.json"
# Backstop TTL (Oct-2026): a quarantine is a spam guard, not a life sentence.
# Proof-of-life (any inbound message / successful link) clears immediately;
# anything older than this expires on read.
QUARANTINE_TTL_SECS = 7 * 24 * 3600


def _meeting_label(name: str) -> str:
    """Report-facing meeting name ("Gulfstream_Park" -> "Gulfstream Park").

    The manifest slug was printed raw, so a USA row read like a database key.
    """
    txt = str(name or "").replace("_", " ").strip()
    if not txt:
        return ""
    return " ".join(
        w if (w.isupper() and len(w) <= 3) else w.capitalize() for w in txt.split()
    )


def _analysis_unavailable_reason(races: List[Dict]) -> str:
    """Short, honest reason for a meeting with no insight and no value bets.

    "analysis unavailable" alone was indistinguishable from a broken feed, a
    card with no prices, and a model that simply returned nothing (Dec-2026:
    a whole morning of UK races reported the same opaque line). Name the
    actual gap so the report tells the operator what to fix.
    """
    if not races:
        return "no races returned"
    dicts = [r for r in races if isinstance(r, dict)]
    if dicts and all(r.get("prices_available") is False for r in dicts):
        # Dec-2026: a USA card can be read in full and still have no market.
        # Say that, rather than blaming the model.
        return "no prices yet"
    runners = 0
    dict_runners = 0
    priced = 0
    for race in races:
        if not isinstance(race, dict):
            continue
        # Scan results store runners as plain names, so a live price is only
        # observable when the caller passes richer runner dicts. Never claim
        # "no live prices" from a shape that cannot carry one.
        for runner in race.get("runners") or []:
            if isinstance(runner, dict):
                dict_runners += 1
                try:
                    odds = float(runner.get("odds") or 0)
                except (TypeError, ValueError):
                    odds = 0.0
                if odds > 1.0:
                    priced += 1
            elif str(runner).strip():
                runners += 1
    if runners == 0 and dict_runners == 0:
        return "no runners"
    if dict_runners and priced == 0:
        return "no live prices"
    return "model returned nothing"


def _clean_digest_text(text) -> str:
    """Make dynamic digest text safe for Telegram HTML.

    Drops unpaired surrogates/control characters (which Telegram clients
    render as a replacement glyph), normalises narrow/non-breaking spaces and
    hyphens to ASCII, and collapses whitespace so an insight stays on one line.
    """
    if text is None:
        return ""
    raw = str(text)
    try:
        raw = raw.encode("utf-8", "ignore").decode("utf-8")
    except Exception:
        pass
    raw = (
        raw.replace("\u202f", " ")
        .replace("\u00a0", " ")
        .replace("\u2011", "-")
        .replace("\u2010", "-")
    )
    raw = "".join(
        ch
        for ch in raw
        if ch in (" ", "\n", "\t")
        or (ord(ch) >= 32 and not (0xD800 <= ord(ch) <= 0xDFFF))
    )
    return " ".join(raw.split())


def _truncate_insight(text, limit: int = 150) -> str:
    """Clip an insight at a sentence/word boundary instead of mid-word."""
    s = _clean_digest_text(text)
    if len(s) <= limit:
        return s
    cut = s[:limit]
    # Prefer the last complete sentence that fits in the budget.
    sentence_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if sentence_end >= limit // 2:
        return cut[: sentence_end + 1].rstrip()
    # Otherwise end on a whole word and mark the clip.
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    cut = cut.rstrip(" ,;:-")
    return (cut + "…") if cut else s[:limit].rstrip() + "…"


def _race_sort_key(race: Dict) -> tuple:
    try:
        rn = int(race.get("race_number") or race.get("raceNumber") or 0)
    except (TypeError, ValueError):
        rn = 0
    return (0, rn) if rn > 0 else (1, 0)


def _best_below_floor(races: List[Dict]) -> Optional[Dict]:
    """Best priced selection that missed the scan's edge floor."""
    best = None
    for race in races:
        cand = race.get("below_floor_best")
        if not isinstance(cand, dict):
            continue
        try:
            edge = float(cand.get("edge_percent") or cand.get("edge") or 0)
        except (TypeError, ValueError):
            continue
        if 0 < edge < 1:
            edge *= 100
        if edge <= 0:
            continue
        if best is None or edge > best["edge_percent"]:
            best = {
                "horse": _clean_digest_text(cand.get("horse") or ""),
                "edge_percent": edge,
                "race_number": race.get("race_number"),
            }
    return best


def _quarantine_path() -> Optional[str]:
    try:
        from core_agent.config.paths import DATA_DIR

        return str(DATA_DIR / QUARANTINE_FILENAME)
    except Exception:
        return None


def _quarantined_ids() -> set:
    path = _quarantine_path()
    if not path:
        return set()
    try:
        import json
        import time

        with open(path) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return set()
        now = time.time()
        live = set()
        expired = []
        for k, v in data.items():
            ts = float((v or {}).get("ts", 0)) if isinstance(v, dict) else 0
            if ts and now - ts > QUARANTINE_TTL_SECS:
                expired.append(k)
            else:
                live.add(str(k))
        if expired:
            try:
                for k in expired:
                    data.pop(k, None)
                with open(f"{path}.tmp", "w") as f:
                    json.dump(data, f)
                os.replace(f"{path}.tmp", path)
            except Exception:
                pass
            logger.info("Telegram quarantine TTL-expired chats released: %s", expired)
        return live
    except Exception:
        return set()


def _quarantine_chat(chat_id: str, reason: str) -> None:
    path = _quarantine_path()
    if not path:
        return
    try:
        import json
        import time

        try:
            with open(path) as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        data[str(chat_id)] = {"reason": reason, "ts": time.time()}
        tmp = f"{path}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        logger.warning(
            "Telegram chat %s quarantined (%s) — skipped in future broadcasts", chat_id, reason
        )
        try:
            from core_agent.core.telemetry import emit
            emit("system", f"🔇 Telegram chat quarantined ({reason}) — broadcasts paused for it")
        except Exception:
            pass
    except Exception as e:
        logger.debug("Quarantine persist failed: %s", e)


def clear_quarantine(chat_id: str | int) -> bool:
    """Remove a chat from quarantine. Returns True if it was listed.

    Call on proof-of-life: any inbound message or successful passcode link
    proves the chat receives, so broadcasts must resume. Also emits
    telemetry so the release is visible, not silent.
    """
    path = _quarantine_path()
    if not path:
        return False
    try:
        import json

        try:
            with open(path) as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return False
        except Exception:
            return False
        key = str(chat_id)
        if key not in data:
            return False
        reason = (data.get(key) or {}).get("reason", "?") if isinstance(data.get(key), dict) else "?"
        data.pop(key, None)
        tmp = f"{path}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        logger.warning("Telegram chat %s released from quarantine (was: %s)", key, reason)
        try:
            from core_agent.core.telemetry import emit
            emit("system", f"🔓 Telegram chat released from quarantine (was: {reason})")
        except Exception:
            pass
        return True
    except Exception as e:
        logger.debug("Quarantine release failed: %s", e)
        return False


def _get_whitelist_ids() -> set[int]:
    """Load the set of authorized chat_ids from whitelist.json on disk."""
    try:
        from core_agent.core.access_control import _load_whitelist
        return _load_whitelist()
    except Exception as e:
        logger.warning("Could not load whitelist: %s", e)
        return set()


def _clip_reasoning(text: str, limit: int = 200) -> str:
    """Clip reasoning to a sentence boundary (never mid-sentence).

    Cuts at the last sentence end within the limit, appending an ellipsis.
    Falls back to a hard cut when no boundary exists.
    """
    t = str(text or "").strip()
    if len(t) <= limit:
        return t
    cut = max(t.rfind(". ", 0, limit), t.rfind("! ", 0, limit), t.rfind("? ", 0, limit))
    if cut > 40:
        return t[: cut + 1].strip() + " …"
    return t[:limit].rstrip() + " …"


class TelegramNotifier:
    """
    Asynchronous Telegram Bot interface for Strike Tips notifications.
    Requires TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars.
    """

    BASE_URL = "https://api.telegram.org/bot{token}"

    def __init__(self):
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

        if not self.token or not self.chat_id:
            raise ValueError(
                "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set in .env"
            )

        self._base = self.BASE_URL.format(token=self.token)
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop_id: Optional[int] = None
        logger.info("TelegramNotifier initialized (admin=%s)", self.chat_id)

    async def _get_client(self) -> httpx.AsyncClient:
        current_loop = asyncio.get_running_loop()
        if (
            self._client is None
            or self._client.is_closed
            or id(current_loop) != self._client_loop_id
        ):
            if self._client is not None and not self._client.is_closed:
                await self._client.aclose()
            # Pre-resolve api.telegram.org to avoid ~33% DNS failures in Docker
            try:
                from core_agent.core.http_client import _resolve_host
                _resolve_host("api.telegram.org")
            except Exception:
                pass
            self._client = httpx.AsyncClient(timeout=10.0)
            self._client_loop_id = id(current_loop)
        return self._client

    async def _send_to_chat(self, chat_id: str, text: str, parse_mode: str = "HTML") -> bool:
        """Send a message to a single chat ID."""
        try:
            client = await self._get_client()
            response = await client.post(
                f"{self._base}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": parse_mode,
                },
            )
            if response.status_code == 200:
                return True
            body = response.text or ""
            if response.status_code == 403 and "blocked" in body.lower():
                _quarantine_chat(str(chat_id), "blocked by user")
            else:
                logger.warning("Telegram send to %s failed: %s", chat_id, body[:200])
            return False
        except Exception as e:
            logger.error("Telegram error for %s: %s", chat_id, e)
            return False

    async def send_message(self, text: str, parse_mode: str = "HTML", admin_only: bool = False) -> bool:
        """Send a message.

        If *admin_only* is True, only the admin receives it (for errors, stack traces).
        Otherwise, it broadcasts to all authorized users.
        """
        if admin_only:
            return await self._send_to_chat(self.chat_id, text, parse_mode)
        await self.broadcast(text, parse_mode)
        return True

    async def send_photo(self, photo_bytes: bytes, caption: Optional[str] = None, parse_mode: str = "HTML", admin_only: bool = False) -> bool:
        """Send a photo."""
        if admin_only:
            return await self._send_photo_to_chat(self.chat_id, photo_bytes, caption, parse_mode)
        targets: list[str] = [self.chat_id]
        for cid in _get_whitelist_ids():
            sid = str(cid)
            if sid not in targets:
                targets.append(sid)
        for t in targets:
            try:
                await self._send_photo_to_chat(t, photo_bytes, caption, parse_mode)
            except Exception:
                pass
        return True

    async def _send_photo_to_chat(self, chat_id: str, photo_bytes: bytes, caption: Optional[str] = None, parse_mode: str = "HTML") -> bool:
        try:
            client = await self._get_client()
            files = {"photo": ("chart.png", photo_bytes, "image/png")}
            data = {"chat_id": chat_id, "parse_mode": parse_mode}
            if caption:
                data["caption"] = caption
            response = await client.post(
                f"{self._base}/sendPhoto",
                data=data,
                files=files,
            )
            return response.status_code == 200
        except Exception as e:
            logger.error("Telegram photo error for %s: %s", chat_id, e)
            return False

    async def send_value_bet(
        self,
        horse: str,
        track: str,
        race_number: int,
        race_time: str,
        odds: float,
        edge_percent: float,
        stake: float,
        confidence: str,
        reasoning: str,
        ref: str = "",
        is_paper: bool = False,
    ) -> bool:
        """Send a value bet alert asynchronously

        ``stake`` is the stake that was actually placed. Zero means nothing
        was staked (analysis-only leg, or the governor/daily cap refused), and
        the alert says so. A non-zero stake on a paper ticket is shown with a
        paper footer, so a sized paper bet never reads as real money.
        """
        confidence_emoji = {
            "STRONG_VALUE": "🔥",
            "VALUE": "✅",
            "MARGINAL": "💛",
        }.get(confidence, "📊")
        # Paper/analysis-only alerts (stake 0.00) must never wear Kelly sizing
        # language — it implies money is moving.
        paper = stake == 0.0

        text = (
            f"{confidence_emoji} <b>STRIKE TIPS - {confidence.replace('_', ' ')}</b>\n\n"
            f"📍 <b>{track.title()} - Race {race_number}</b> ({race_time})\n"
            f"🐎 <b>{horse}</b>\n"
            f"💰 Odds: {odds} | Edge: +{edge_percent:.1f}%\n"
            + (f"💵 {'Paper stake' if is_paper else 'Advised Stake'}: R{stake:.2f}\n\n"
               if not paper else "📊 <i>Analysis only — not staked.</i>\n\n")
            + f"📝 <i>{_clip_reasoning(reasoning)}</i>\n\n"
            + ("⚠️ Bet responsibly. 📝 Paper ticket — sized like real money, no money moved."
               if (not paper and is_paper) else
               "⚠️ Bet responsibly. Sized by Kelly × DSI (odds-capped)."
               if not paper else
               "⚠️ Bet responsibly. Paper flag — no money moved.")
            + (f"\n<code>{ref}</code>" if ref else "")
        )
        await self.broadcast(text)
        return True

    async def send_bet_result(
        self,
        horse: str,
        track: str,
        race_number: int,
        won: bool,
        stake: float,
        returns: float,
        profit_loss: float,
        ref: str = "",
    ) -> bool:
        """Send a bet result notification asynchronously"""
        emoji = "🎉" if won else "❌"
        status = "WON" if won else "LOST"
        pl_str = (
            f"+R{profit_loss:.2f}" if profit_loss >= 0 else f"-R{abs(profit_loss):.2f}"
        )

        text = (
            f"{emoji} <b>Race Result - {status}</b>\n\n"
            f"🐎 {horse} | {track.title()} R{race_number}\n"
            f"💵 Stake: R{stake:.2f} | Returns: R{returns:.2f}\n"
            f"📊 P&L: <b>{pl_str}</b>"
        )
        if ref:
            text += f"\n<code>{ref}</code>"
        await self.broadcast(text)
        return True

    async def broadcast(self, text: str, parse_mode: str = "HTML") -> bool:
        """Send to the admin + every authorized whitelisted user, chunking at 4000 chars.

        Returns True only when every chunk reached every target. Digest
        retry logic depends on this signal (Sep-2026: swallowed failures
        marked alerts as delivered while nothing arrived).
        """
        targets: list[str] = [self.chat_id]
        for cid in _get_whitelist_ids():
            sid = str(cid)
            if sid not in targets:
                targets.append(sid)
        quarantined = _quarantined_ids()
        if quarantined:
            skipped = [t for t in targets if t in quarantined]
            if skipped:
                logger.info("Broadcast skipping quarantined chats: %s", skipped)
            targets = [t for t in targets if t not in quarantined]
        # Split on line boundaries, not mid-line. The hard grapheme cut used
        # here landed inside a report row ("... [WO|N] +R26.16") and inside
        # HTML entities, so Telegram rejected the tail chunk and the reader got
        # SA rows only — a UK row that settled was simply never shown
        # (Dec-2026). split_for_telegram keeps every line whole.
        try:
            from core_agent.agent.telegram_format import split_for_telegram

            chunks = split_for_telegram(text, max_length=3800)
        except Exception:
            chunks = [text[i:i+3800] for i in range(0, len(text), 3800)]
        if not chunks:
            chunks = [text]
        ok = True
        for t in targets:
            for chunk in chunks:
                try:
                    if not await self._send_to_chat(t, chunk, parse_mode):
                        ok = False
                except Exception as e:
                    ok = False
                    logger.warning("Telegram broadcast to %s failed: %s", t, e)
        return ok

    async def send_daily_tips(
        self,
        scan_results: Dict[str, List[Dict]],
        title: str = "Daily Intelligence Report",
        scan_time: Optional[str] = None,
        min_edge: Optional[float] = None,
        stake_min_edge: Optional[float] = None,
    ) -> bool:
        """Send a daily summary of all value bets found asynchronously.

        Optional scan metadata keeps the region digest honest about what the
        reader is looking at: when the scan ran, the edge floor it applied,
        and how many of the displayed picks actually passed the paper-stake
        gate (a 5.0-5.5% pick is watch-list only, never a staked ticket).
        """
        total_value_bets = 0
        staked_total = 0
        for races in scan_results.values():
            for r in (races or []):
                if not isinstance(r, dict):
                    continue
                for vb in (r.get("value_bets") or []):
                    if not isinstance(vb, dict):
                        continue
                    total_value_bets += 1
                    try:
                        if float(vb.get("stake_placed") or 0.0) > 0:
                            staked_total += 1
                    except (TypeError, ValueError):
                        pass

        lines = [f"🏇 <b>STRIKE TIPS - {title}</b>\n"]
        _meta = []
        if scan_time:
            _meta.append(f"🕒 {escape(_clean_digest_text(scan_time), quote=False)}")
        if min_edge is not None:
            _meta.append(f"edge floor ≥{min_edge:.1f}%")
        if stake_min_edge is not None:
            _meta.append(f"{staked_total} paper-staked")
        if _meta:
            lines.append(" · ".join(_meta) + "\n")
        lines.append(f"📊 Found <b>{total_value_bets}</b> value bet(s)\n")

        for track, races in scan_results.items():
            races = sorted(
                (r for r in (races or []) if isinstance(r, dict)),
                key=_race_sort_key,
            )
            vb_count = sum(len(r.get("value_bets", [])) for r in races)
            best_below = _best_below_floor(races)
            # Oct-2026: every scanned meeting is listed with its status. A
            # meeting whose AI analysis silently failed (provider quota
            # exhausted → empty responses) used to vanish from the digest
            # entirely, indistinguishable from "no value today" — the Europe
            # digest showed 1 of 5 meetings while the other 4 returned nothing.
            if vb_count > 0:
                lines.append(f"\n📍 <b>{_meeting_label(track)}</b> — {vb_count} selections")
            elif best_below:
                _floor_txt = f"{min_edge:.1f}%" if min_edge is not None else "5.0%"
                _best_txt = (
                    f"best +{best_below['edge_percent']:.1f}% "
                    f"R{best_below['race_number']}"
                )
                if best_below.get("horse"):
                    _best_txt += f" {escape(best_below['horse'], quote=False)}"
                lines.append(
                    f"\n📍 <b>{_meeting_label(track)}</b> — 0 matched ≥{_floor_txt} "
                    f"({_best_txt})"
                )
            elif any(str(r.get("ai_insight") or "").strip() for r in races):
                lines.append(f"\n📍 <b>{_meeting_label(track)}</b> — no value found")
            else:
                lines.append(
                    f"\n📍 <b>{_meeting_label(track)}</b> — ⚠️ analysis unavailable "
                    f"({_analysis_unavailable_reason(races)})"
                )
            for race in races:
                insight = race.get("ai_insight", "")
                # LLM sometimes returns a JSON blob instead of prose —
                # extract the summary so raw JSON never reaches Telegram.
                # Oct-2026: also arrives code-fenced (```json ... ```) or
                # as an already-parsed dict (Greyville R8 went out raw).
                if isinstance(insight, dict):
                    insight = insight.get("summary", "") or ""
                if isinstance(insight, str):
                    _s = insight.strip()
                    if _s.startswith("```"):
                        import re as _re
                        _s = _re.sub(r"^```(?:json)?\s*", "", _s)
                        _s = _re.sub(r"\s*```$", "", _s).strip()
                    if "{" in _s:
                        try:
                            import json as _json
                            _sub = _s[_s.find("{"): _s.rfind("}") + 1]
                            _parsed = _json.loads(_sub)
                            if isinstance(_parsed, dict):
                                _s = _parsed.get("summary", "") or ""
                        except Exception:
                            pass
                    insight = _s
                if insight:
                    _shown = _truncate_insight(insight, 150)
                    if _shown:
                        lines.append(
                            f"  R{race['race_number']}: 💡 {escape(_shown, quote=False)}"
                        )
                for vb in race.get("value_bets", [])[:2]:
                    horse_name = (
                        vb.get("horse")
                        or vb.get("name")
                        or vb.get("horse_name")
                        or "Unknown"
                    )
                    try:
                        edge = float(vb.get("edge_percent") or vb.get("edge") or 0)
                    except (ValueError, TypeError):
                        edge = 0.0
                    if 0 < edge < 1:
                        edge *= 100
                    badge = "🔥" if edge >= 15.0 else "✅" if edge >= 8.0 else "💛"
                    _staked_now = 0.0
                    try:
                        _staked_now = float(vb.get("stake_placed") or 0.0)
                    except (ValueError, TypeError):
                        _staked_now = 0.0
                    _stake_note = (
                        f" | 📝 paper R{_staked_now:.2f}" if _staked_now > 0 else ""
                    )
                    _watch_note = ""
                    if vb.get("watchlist_only") and _staked_now <= 0:
                        if stake_min_edge is not None:
                            _watch_note = (
                                f" | 👀 watch-list (under {stake_min_edge:.1f}% "
                                f"— not staked)"
                            )
                        else:
                            _watch_note = " | 👀 watch-list (not staked)"
                    # A TAB "price" is the meeting's forecast line, not a book
                    # quote. Say so, so nobody treats it as takeable.
                    _price_note = (
                        " <i>(forecast)</i>"
                        if str(vb.get("price_source") or "") == "tab_forecast"
                        else ""
                    )
                    lines.append(
                        f"  R{race['race_number']}: {badge} "
                        f"{escape(_clean_digest_text(horse_name), quote=False)} @ "
                        f"{vb.get('odds_decimal', '?')} "
                        f"(+{edge:.1f}%){_price_note}{_stake_note}{_watch_note}"
                    )

        if (
            stake_min_edge is not None
            and min_edge is not None
            and stake_min_edge > min_edge
        ):
            lines.append(
                f"\n👀 Watch-list = {min_edge:.1f}–{stake_min_edge:.1f}% edge "
                f"(below the {stake_min_edge:.1f}% paper-stake gate) — not staked."
            )
        lines.append("\n⚠️ Always bet responsibly.")
        await self.broadcast("\n".join(lines))
        return True

    async def send_exotic_plays(self, exotic_plays: List[Dict]) -> bool:
        """Send exotic pool play alerts"""
        lines = ["🎰 <b>Exotic Pool Plays Found</b>\n"]
        for play in exotic_plays:
            pool = play.get("pool", "UNKNOWN")
            legs = play.get("legs", [])
            combos = play.get("combinations", [])
            est_div = play.get("estimated_dividend", "?")
            lines.append(
                f"  🏆 <b>{pool}</b> — {len(legs)} legs, {len(combos)} combo(s)"
            )
            if legs:
                lines.append(f"    Legs: R{', R'.join(str(r) for r in legs)}")
            if est_div:
                lines.append(
                    f"    Est. Dividend: ~R{est_div} "
                    f"<i>(estimate only — not a pool quote)</i>"
                )
        await self.broadcast("\n".join(lines))
        return True

    async def send_error_notification(self, error: str, context: str = "") -> bool:
        """Send a system error alert (admin-only, no broadcast)."""
        text = f"🚨 <b>Strike Tips Error</b>\n\n"
        if context:
            text += f"Context: {context}\n"
        text += f"Error: <code>{error[:300]}</code>"
        return await self.send_message(text, admin_only=True)

    async def close(self):
        """Cleanup the async client"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
