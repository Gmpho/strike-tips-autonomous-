"""
Strike Tips — Modal Cloud Deployment

Entry points:
  serve_api:         FastAPI ASGI app + Telegram webhook (always-on)
  run_scan:          One-shot daily scan (manual or cron)
  run_odds_monitor:  Continuous odds monitoring (runs until stopped)

Usage:
  modal run core_agent.core.modal_app:run_scan   # one-off scan
"""

import modal
import logging
import os
from typing import Optional

from core_agent.core.logging_setup import configure_logging

configure_logging()

logger = logging.getLogger("modal-app")


def scan_regions_for_arg(argtext: str) -> tuple[str, ...]:
    """Resolve the `/scan <arg>` suffix to region codes.

    Empty means the default SA daily scan. Token-based matching keeps
    `/scan usa` and `/scan europe` distinct (and avoids substring
    surprises like "australia" containing "us").
    """
    import re

    tokens = set(re.findall(r"[a-z]+", (argtext or "").lower()))
    if tokens & {"usa", "us", "america", "american"}:
        return ("USA",)
    if tokens & {"europe", "european", "uk", "ire", "ireland", "eu"}:
        return ("UK", "IRE")
    return ()


image = modal.Image.from_dockerfile("Dockerfile").env({
    # The ATR browser tier keeps its profile off the data volume so a browser
    # run can never block that volume's reload.
    "ATR_BROWSER_PROFILE": "/app/browser/profile",
})

app = modal.App("strike-tips-racing")

data_volume = modal.Volume.from_name("strike-tips-data", create_if_missing=True)

# The headless browser's profile lives on its OWN volume (Nov-2026).
# Modal refuses to reload a volume while ANY file in it is open, and
# Chromium keeps the profile's files open for the whole fetch — so a
# browser run blocked the DATA volume's reload, and prod then served a
# stale snapshot (plus a wall of log spam: the failure message carries
# Chromium's whole command line). The profile still persists across
# containers here, which is what keeps the solved Fastly challenge cookie
# alive between the 5-min cron cycles.
browser_volume = modal.Volume.from_name("strike-tips-browser", create_if_missing=True)
BROWSER_PROFILE_DIR = "/app/browser/profile"

# Every function that mounts the data volume also mounts the browser volume,
# so the ATR browser tier always writes its profile outside the data volume.
VOLUMES = {"/app/data": data_volume, "/app/browser": browser_volume}

secrets = [modal.Secret.from_name("strike-tips-secrets"), modal.Secret.from_name("strike-tips-api-key"), modal.Secret.from_name("strike-tips-search"), modal.Secret.from_name("supabase-strike-tips"), modal.Secret.from_name("cloudflare-kv"), modal.Secret.from_name("strike-tips-paystack")]


# ── ASGI: FastAPI + Telegram webhook ──────────────────────────────────
@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    # Football's Betway ZA feeds (feeds-za2.betwayafrica.com) WAF-block Modal's
    # default cloud egress with HTTP 403. The broad Africa region reaches the
    # ZA feed (directly and through the CF Worker), keeping live market boards
    # working even on a cold cache.
    region="af",
    memory=256,
    timeout=3600,
    env={"OLLAMA_HOST": os.getenv("OLLAMA_HOST", "https://gmpho--strike-tips-ollama-cloud-ollama.modal.run"),
         # Explicit (beats secrets): TWA must open the live Pages HUD, never the paused Vercel deploy.
         "TELEGRAM_TWA_URL": "https://strike-tips-hud.pages.dev",
         # Oct-2026: the in-app scheduler's europe_scan_job fires at 12:30 SAST
         # but never stamps .europe_scan_date, so the odds-monitor heartbeat
         # (~12:33, which does stamp) always ran a second Europe scan the same
         # day — twin Groq stampedes + two digests, and the second landed on an
         # exhausted provider quota (only the first meeting analysed). The
         # heartbeat is the documented owner; opt this side out as docker does.
         "SCHEDULER_DISABLE": "europe_scan"},
    # Keep one container warm so idle-tab returns don't hit a cold start
    # (football fixtures aggregate 6 leagues and can exceed the HUD timeout
    # on cold boot). scaledown_window keeps burst containers alive a bit longer.
    scaledown_window=300,
    startup_timeout=300,
    min_containers=1,
    max_containers=3,
)
@modal.concurrent(max_inputs=10)
@modal.asgi_app()
def serve_api():
    """Mount core_agent.api_pkg FastAPI app + inject /telegram-webhook route."""
    from core_agent.api_pkg import app as fastapi_app
    from fastapi import Request

    @fastapi_app.post("/telegram-webhook")
    async def telegram_webhook(request: Request):
        import asyncio
        import os
        import re
        import telegram
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        from core_agent.core.strike_brain import brain

        body = await request.json()
        msg = body.get("message", {})
        text = (msg.get("text", "") or "").strip()
        chat_id = msg.get("chat", {}).get("id")
        if not text or not chat_id:
            return {"ok": True}

        logger.info("Telegram from %s: %.80s", chat_id, text)
        brain.initialize()
        bot = telegram.Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])

        # Proof-of-life (Oct-2026): any inbound message proves the chat
        # receives, so release it from broadcast quarantine immediately.
        # A genuinely blocked chat re-quarantines on the next failed send.
        try:
            from core_agent.skills.notifications.telegram_bot import clear_quarantine
            clear_quarantine(chat_id)
        except Exception:
            pass

        # ── Access control ───────────────────────────────────────────
        from core_agent.config.settings import NOTIFICATIONS
        from core_agent.core.access_control import is_authorized, authorize

        owner_id = NOTIFICATIONS.telegram_chat_id
        pin = NOTIFICATIONS.access_pin

        if not is_authorized(chat_id, owner_id):
            try:
                # Passcode-first (Oct-2026): /start ST-XXXXX redeems INSIDE the
                # gate — strangers are unauthorized by definition, so a redeem
                # placed after the gate is unreachable (the original bug:
                # passcode only worked post-PIN). PIN stays as fallback below.
                _parts = text.split()
                if _parts and _parts[0].lower() == "/start" and len(_parts) > 1 \
                        and _parts[1].upper().startswith("ST-"):
                    from core_agent.core.telegram_gate import (
                        parse_start_code,
                        redeem_and_authorize,
                    )
                    _code = parse_start_code(text)
                    _username = (msg.get("from", {}) or {}).get("username")
                    _linked = redeem_and_authorize(_code, int(chat_id), _username) \
                        if _code else False
                    if _linked:
                        try:
                            _ac.authorize(int(chat_id))
                        except Exception:
                            pass
                        try:
                            _cq(chat_id)
                        except Exception:
                            pass
                        await bot.send_message(
                            chat_id=chat_id,
                            text=(f"✅ *Telegram linked!*\n\nWelcome — this chat now receives alerts for your account"
                                  f"{f' (@{_username})' if _username else ''}.\nAsk me anything, or try `/help`."),
                            parse_mode="Markdown",
                        )
                    else:
                        await bot.send_message(
                            chat_id=chat_id,
                            text=(
                                "⚠️ *That code didn't work.*\n\n"
                                "Codes are single-use and expire after 15 minutes.\n\n"
                                "1️⃣ Open the HUD and sign in with Google\n"
                                "2️⃣ Settings → Telegram Alerts → Refresh Code\n"
                                "3️⃣ Send the fresh `/start ST-XXXXX` here"
                            ),
                            parse_mode="Markdown",
                        )
                    return {"ok": True}
                if text.startswith("/auth"):
                    from core_agent.core.access_control import pin_locked, record_pin_attempt

                    if pin_locked(chat_id):
                        await bot.send_message(
                            chat_id=chat_id,
                            text="🔒 *Too many failed attempts.* Try again in 30 minutes.",
                            parse_mode="Markdown",
                        )
                        return {"ok": True}
                    parts = text.split()
                    if len(parts) == 2 and parts[1] == pin:
                        record_pin_attempt(chat_id, True)
                        authorize(chat_id)
                        await bot.send_message(
                            chat_id=chat_id,
                            text="✅ *Access granted!* You can now use the bot.",
                            parse_mode="Markdown",
                        )
                    else:
                        locked = record_pin_attempt(chat_id, False)
                        await bot.send_message(
                            chat_id=chat_id,
                            text="🔒 *Invalid PIN.* Access denied."
                            + (" *Locked out for 30 minutes.*" if locked else ""),
                            parse_mode="Markdown",
                        )
                else:
                    await bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "🔒 *Restricted Access*\n\n"
                            "This bot is linked to Strike Tips accounts.\n\n"
                            "1️⃣ Open the HUD and sign in with Google\n"
                            "2️⃣ Go to Settings → Telegram Alerts\n"
                            "3️⃣ Generate a passcode and send `/start ST-XXXXX` here\n\n"
                            f"Or send `/auth <PIN>` if you have one."
                        ),
                        parse_mode="Markdown",
                    )
            except telegram.error.BadRequest:
                logger.warning("Cannot reach chat_id %s (may not exist)", chat_id)
            return {"ok": True}

        _TAG_REPLACEMENTS = {
            "[RACE]": "🏇", "[LOC]": "📍", "[DATE]": "📅", "[STATS]": "📊",
            "[OK]": "✅", "[ERR]": "❌", "[WARN]": "⚠️", "[LOOKUP]": "🔍",
            "[BOT]": "🤖", "[CHAT]": "💬", "[START]": "🚀", "[SCAN]": "🔄",
            "[HIT]": "🎯", "[TIME]": "⏰", "[MAF]": "🧠", "[STOP]": "🛑",
            "[WORLD]": "🌍", "[SA]": "🇿🇦", "[UK]": "🇬🇧", "[AU]": "🇦🇺",
            "[US]": "🇺🇸", "[IE]": "🇮🇪", "[FR]": "🇫🇷", "[HK]": "🇭🇰",
            "[JP]": "🇯🇵", "[SAVE]": "💾", "[HEALTH]": "🏥", "[SEC]": "🔐",
            "[SIGNAL]": "📡", "[NO]": "🚫", "[IDEA]": "💡", "[PKG]": "📦",
            "[VASE]": "🏺", "[MSG]": "📨", "[FAST]": "⚡", "[RUN]": "🏃",
            "[LIST]": "📋", "[HI]": "👋", "[LINK]": "🔗", "[NOTE]": "📝",
            "[Y]": "✓", "[X]": "✗", "[INFO]": "ℹ️",
            "Status: online": "✅ Online",
        }

        def _clean(text: str) -> str:
            for tag, emoji in _TAG_REPLACEMENTS.items():
                text = text.replace(tag, emoji)
            return re.sub(r"\[([A-Z]{2,})\]", "", text).strip()

        try:
            # ── Command dispatch ────────────────────────────────────
            if text.startswith("/"):
                parts = text.split()
                cmd = parts[0].lower()

                if cmd == "/auth":
                    return {"ok": True}

                if cmd == "/start":
                    from core_agent.config.settings import NOTIFICATIONS
                    # Passcode link (CryptoPulse-style): /start ST-12345 binds
                    # this chat to the HUD account that minted the code.
                    if len(parts) > 1 and parts[1].upper().startswith("ST-"):
                        try:
                            from core_agent.db.repository import LedgerRepository
                            from core_agent.db.client import get_service_client
                            from core_agent.core import access_control as _ac
                            repo = LedgerRepository(get_service_client())
                            username = (msg.get("from", {}) or {}).get("username")
                            linked = repo.redeem_link_code(parts[1], int(chat_id), username)
                            if linked:
                                try:
                                    _ac.authorize(int(chat_id))
                                except Exception:
                                    pass
                                try:
                                    from core_agent.skills.notifications.telegram_bot import clear_quarantine as _cq
                                    _cq(chat_id)
                                except Exception:
                                    pass
                                await bot.send_message(
                                    chat_id=chat_id,
                                    text=(f"✅ *Telegram linked!*\n\nThis chat now receives alerts for your account"
                                          f"{f' (@{username})' if username else ''}. Open Settings → Telegram Alerts to verify."),
                                    parse_mode="Markdown",
                                )
                            else:
                                await bot.send_message(
                                    chat_id=chat_id,
                                    text="⚠️ *That code didn't work.*\n\nCodes are single-use and expire after 15 minutes. Generate a fresh one in HUD Settings → Telegram Alerts → Refresh Code.",
                                    parse_mode="Markdown",
                                )
                        except Exception as e:
                            logger.warning("link redeem failed: %r", e)
                            await bot.send_message(
                                chat_id=chat_id,
                                text="⚠️ *Linking is unavailable right now.* Please try again in a minute.",
                                parse_mode="Markdown",
                            )
                        return {"ok": True}
                    welcome = (
                        "🏇 *Strike Tips Agent*\n\n"
                        "I'm your AI Racing Data Analyst. Just chat with me or use commands:\n\n"
                        "/auth <PIN> - Unlock bot access\n"
                        "/scan - Daily race scan\n"
                        "/status - Quick balance check\n"
                        "/chart - Performance chart\n"
                        "/help - Show all commands\n\n"
                        "_Link this chat in HUD Settings → Telegram Alerts for personal alerts._"
                    )
                    kb = [[InlineKeyboardButton("🚀 Open Intelligence HUD", web_app={"url": NOTIFICATIONS.twa_url})]]
                    await bot.send_message(chat_id=chat_id, text=welcome, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
                    return {"ok": True}

                if cmd == "/help":
                    from core_agent.config.settings import NOTIFICATIONS
                    help_text = (
                        "🧠 *Available Commands*\n\n"
                        "/auth <PIN> - Unlock bot access\n"
                        "/scan - Start today's full SA racing scan\n"
                        "/scan europe - Scan the Europe wave (UK/IRE)\n"
                        "/scan usa - Scan the USA wave (Gulfstream/US cards)\n"
                        "/status - Get current bankroll & ROI stats\n"
                        "/chart - Show 15-day performance chart\n"
                        "/clear - Reset conversation history\n\n"
                        "*Ask me things like:*\n"
                        '• "Who is the top value pick at Vaal?"\n'
                        '• "Show me my open bets"\n'
                        '• "Calculate edge for horse A at 6.0 odds"'
                    )
                    kb = [[InlineKeyboardButton("🚀 Open Intelligence HUD", web_app={"url": NOTIFICATIONS.twa_url})]]
                    await bot.send_message(chat_id=chat_id, text=help_text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
                    return {"ok": True}

                if cmd == "/status":
                    if not brain.strike:
                        await bot.send_message(chat_id=chat_id, text="❌ System not initialized")
                        return {"ok": True}
                    s = brain.strike.get_bankroll_status()
                    reply = (
                        f"💰 *Account Summary*\n\n"
                        f"Balance: *R{s['current_bankroll']:.2f}*\n"
                        f"P&L: *R{s['total_profit_loss']:.2f}*\n"
                        f"Open Bets: *{s['open_bets']}*\n"
                        f"Drawdown: *{s['drawdown_percent']:.1f}%*"
                    )
                    await bot.send_message(chat_id=chat_id, text=reply, parse_mode="Markdown")
                    return {"ok": True}

                if cmd == "/chart":
                    if not brain.strike:
                        await bot.send_message(chat_id=chat_id, text="❌ System not initialized")
                        return {"ok": True}
                    await bot.send_message(chat_id=chat_id, text="📊 *Generating Performance Chart...*", parse_mode="Markdown")
                    from core_agent.tools.visualizer import PerformanceVisualizer
                    history = brain.strike.bankroll.get_history_stats(days=15)
                    if not history:
                        await bot.send_message(chat_id=chat_id, text="⚠️ No betting history found yet.")
                        return {"ok": True}
                    chart_bytes = await PerformanceVisualizer.generate_bankroll_chart(history)
                    if chart_bytes:
                        await bot.send_photo(chat_id=chat_id, photo=chart_bytes, caption="📈 *Strike Tips — 15 Day Performance*", parse_mode="Markdown")
                    else:
                        await bot.send_message(chat_id=chat_id, text="❌ Failed to render chart.")
                    return {"ok": True}

                if cmd == "/scan":
                    if not brain.strike:
                        await bot.send_message(chat_id=chat_id, text="❌ System not initialized")
                        return {"ok": True}
                    # `/scan europe` runs the Europe wave, `/scan usa` the USA
                    # wave, and plain `/scan` the SA daily scan (Oct-2026:
                    # unrecognised args were silently ignored and always
                    # scanned SA).
                    _scan_regions = scan_regions_for_arg(" ".join(parts[1:]))
                    if _scan_regions == ("USA",):
                        await bot.send_message(chat_id=chat_id, text="🔄 *Starting USA Scan on Modal...*\n_You will receive the digest when it completes._", parse_mode="Markdown")
                        usa_scan.spawn()
                        return {"ok": True}
                    if _scan_regions == ("UK", "IRE"):
                        await bot.send_message(chat_id=chat_id, text="🔄 *Starting Europe (UK/IRE) Scan on Modal...*\n_You will receive the digest when it completes._", parse_mode="Markdown")
                        # Spawn on a dedicated Modal container (survives webhook return)
                        europe_scan.spawn()
                        return {"ok": True}
                    await bot.send_message(chat_id=chat_id, text="🔄 *Starting Daily Scan on Modal...*\n_You will receive progress updates as each track completes._", parse_mode="Markdown")
                    # Spawn on a dedicated Modal container (survives webhook return)
                    run_scan.spawn(chat_id)
                    return {"ok": True}

                if cmd == "/clear":
                    await bot.send_message(chat_id=chat_id, text="🧹 *Conversation history cleared.*", parse_mode="Markdown")
                    return {"ok": True}

            # ── AI pipeline (non-command): bus-based chat ─────────
            from core_agent.bus.events import InboundMessage, OutboundMessage
            from core_agent.agent.telegram_format import (
                markdown_to_telegram_html,
                markdown_table_to_pre,
                format_race_card_for_telegram,
                split_for_telegram,
            )

            async def _send_typing_loop(b, c_id):
                try:
                    while True:
                        await b.send_chat_action(chat_id=c_id, action="typing")
                        await asyncio.sleep(4.0)
                except (asyncio.CancelledError, Exception):
                    pass

            typing_task = asyncio.create_task(_send_typing_loop(bot, chat_id))

            inbound = InboundMessage(
                session_key=f"tg:{chat_id}",
                channel="telegram",
                chat_id=str(chat_id),
                content=text,
                user_id=msg.get("from", {}).get("id"),
            )
            bus = request.app.state.bus
            sub = bus.subscribe()
            await bus.publish(inbound)

            reply = ""
            try:
                while True:
                    out = await asyncio.wait_for(sub.get(), timeout=180.0)
                    if out.channel == "telegram" and str(out.chat_id) == str(chat_id):
                        if out.done:
                            reply = out.content or ""
                            break
            except asyncio.TimeoutError:
                reply = "⏳ I'm still thinking. Please try a simpler question or check back later."
            finally:
                typing_task.cancel()
                bus.unsubscribe(sub)

            reply = _clean(reply)

            async def _send(raw_text: str) -> None:
                """Send with Telegram HTML mode, formatting race cards and falling back to plain text."""
                formatted_text = format_race_card_for_telegram(markdown_table_to_pre(raw_text))
                chunks = split_for_telegram(formatted_text, max_length=3800)
                for chunk in chunks:
                    try:
                        await bot.send_message(chat_id=chat_id, text=chunk, parse_mode="HTML")
                    except Exception as parse_err:
                        if "parse" in str(parse_err).lower() or "entit" in str(parse_err).lower():
                            await bot.send_message(chat_id=chat_id, text=raw_text[:4000])
                        else:
                            raise

            await _send(reply)

        except Exception as exc:
            logger.error("Webhook error: %s", exc, exc_info=True)
            try:
                await bot.send_message(chat_id=chat_id, text=f"Error: {exc!s}")
            except Exception:
                pass
        return {"ok": True}

    # ── Auto-register webhook on boot (background thread — the setWebhook
    # round-trip must never sit in the container startup path; Sep-2026
    # crash-loop postmortem: boot exceeded startup_timeout and Modal killed
    # every fresh container before it served a single request).
    import os
    import threading

    def _register_webhook_bg() -> None:
        import httpx

        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        try:
            r = httpx.post(
                f"https://api.telegram.org/bot{token}/setWebhook",
                json={"url": webhook_url, "allowed_updates": ["message"]},
                timeout=10,
            )
            if r.json().get("ok"):
                logger.info("Telegram webhook auto-registered → %s", webhook_url)
            else:
                logger.error("Webhook auto-registration failed: %s", r.json())
        except Exception as exc:
            logger.error("Webhook auto-registration error: %s", exc)

    webhook_url = "https://gmpho--strike-tips-racing-serve-api.modal.run/telegram-webhook"
    threading.Thread(target=_register_webhook_bg, daemon=True).start()

    return fastapi_app


# ── Register Telegram Webhook (manual) ────────────────────────────────
@app.function(
    image=image,
    secrets=secrets,
    timeout=30,
)
def register_webhook():
    """Register (or inspect) the Telegram bot webhook pointing at our Modal app."""
    import os
    import httpx

    token = os.environ["TELEGRAM_BOT_TOKEN"]
    url = "https://gmpho--strike-tips-racing-serve-api.modal.run/telegram-webhook"

    r = httpx.post(
        f"https://api.telegram.org/bot{token}/setWebhook",
        json={"url": url, "allowed_updates": ["message"]},
    )
    data = r.json()
    if data.get("ok"):
        logger.info("Webhook registered → %s", url)
    else:
        logger.error("Webhook failed: %s", data)

    # Confirm
    info = httpx.get(f"https://api.telegram.org/bot{token}/getWebhookInfo").json()
    print(f"Webhook info: {info}")
    return info


# ── Daily Scan (scheduled) ────────────────────────────────────────────
@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    memory=1024,
    timeout=1800,
    max_containers=1,
    schedule=modal.Cron("0 5 * * *", timezone="Africa/Johannesburg"),
)
def daily_scan():
    """Scheduled daily scan — runs at 05:00 SAST every day."""
    import subprocess

    logger.info("Scheduled daily scan starting...")
    result = subprocess.run(
        ["python3", "core_agent/core/strike_tips.py", "scan"],
        capture_output=True,
        text=True,
    )
    print(result.stdout)
    if result.stderr:
        print(f"Errors: {result.stderr}")
    # Autonomous daily Swarm Podcast (SA + UK + USA, or UK + USA on SA dark days)
    try:
        import asyncio
        from core_agent.services.podcast_service import generate_daily_autonomous_podcast

        ep = asyncio.run(generate_daily_autonomous_podcast())
        if ep:
            logger.info("Daily autonomous podcast ready: %s", ep.get("id"))
    except Exception as _pod_err:
        logger.warning("Daily autonomous podcast skipped: %s", _pod_err)
    return {"status": "complete"}


@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    memory=1024,
    timeout=1800,
    max_containers=1,
    schedule=modal.Cron("30 9 * * *", timezone="Africa/Johannesburg"),
)
def value_scan():
    """Morning value scan — runs at 09:30 SAST when Betway odds are live."""
    import subprocess

    logger.info("Scheduled value scan starting...")
    result = subprocess.run(
        ["python3", "core_agent/core/strike_tips.py", "scan"],
        capture_output=True,
        text=True,
    )
    print(result.stdout)
    if result.stderr:
        print(f"Errors: {result.stderr}")
    # Autonomous daily Swarm Podcast (SA + UK + USA, or UK + USA on SA dark days)
    try:
        import asyncio
        from core_agent.services.podcast_service import generate_daily_autonomous_podcast

        ep = asyncio.run(generate_daily_autonomous_podcast())
        if ep:
            logger.info("Daily autonomous podcast ready: %s", ep.get("id"))
    except Exception as _pod_err:
        logger.warning("Daily autonomous podcast skipped: %s", _pod_err)
    return {"status": "complete"}


# ── Europe scan (Oct-2026 international work) ──────────────────────────
# SCHEDULE OFF: free-tier quota counts stopped apps too (verified Oct-2026:
# still blocked after June apps aged out). Docker scheduler owns 12:30;
# europe_scan stays manual-trigger on Modal. Restore the line below if the
# quota ever frees (support request or plan bump):
#     schedule=modal.Cron("30 12 * * *", timezone="Africa/Johannesburg"),
# ── Ledger reconcile (manual trigger, Oct-2026 hardening fix 5) ───────
# No schedule (free-tier quota): run via
#   modal run core_agent/core/modal_app.py::reconcile_ledger
# RECONCILE_USER_ID must be set (Modal secret env or function env).
@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    memory=512,
    timeout=300,
    max_containers=1,
)
def reconcile_ledger():
    """Compare JSON vs Postgres ledger; Telegram alert on drift."""
    import os as _os

    user_id = _os.getenv("RECONCILE_USER_ID", "")
    if not user_id:
        print("[RECONCILE] RECONCILE_USER_ID not set — nothing to compare")
        return {"status": "skipped", "reason": "no RECONCILE_USER_ID"}
    from core_agent.db.compare import compare_ledger

    result = compare_ledger(user_id, "/app/data")
    print(f"[RECONCILE] match={result['match']} notes={result['notes']}")
    return {"status": "complete", **result}
# still blocked after June apps aged out). Docker scheduler owns 12:30;
# europe_scan stays manual-trigger on Modal. Restore the line below if the
# quota ever frees (support request or plan bump):
#     schedule=modal.Cron("30 12 * * *", timezone="Africa/Johannesburg"),
@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    memory=1024,
    timeout=1800,
    max_containers=1,
)
def europe_scan():
    """Europe wave — runs at 12:30 SAST for UK/IRE afternoon cards."""
    import subprocess

    logger.info("Scheduled Europe scan starting...")
    result = subprocess.run(
        ["python3", "core_agent/core/strike_tips.py", "scan", "--region", "UK,IRE"],
        capture_output=True,
        text=True,
    )
    print(result.stdout)
    if result.stderr:
        print(f"Errors: {result.stderr}")
    # Autonomous daily Swarm Podcast (SA + UK + USA, or UK + USA on SA dark days)
    try:
        import asyncio
        from core_agent.services.podcast_service import generate_daily_autonomous_podcast

        ep = asyncio.run(generate_daily_autonomous_podcast())
        if ep:
            logger.info("Daily autonomous podcast ready: %s", ep.get("id"))
    except Exception as _pod_err:
        logger.warning("Daily autonomous podcast skipped: %s", _pod_err)
    return {"status": "complete"}


# ── USA wave (added Dec-2026) ──────────────────────────────────────────
# USA racing runs late on the SA clock: today's card starts at 19:20 (Gulfstream)
# and the last US meeting goes off at 04:46 (Charles Town). One cron therefore
# holds two windows — 18:15 SAST (before the first offs, evening block) and
# 00:15 SAST (the late Turfway/Mountaineer/Remington/Charles Town block) — so
# the free-tier cron count stays at four. Cards+prices come from TAB's own
# fields sheet, because Betway returns every USA runner as "SP".
@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    memory=1024,
    timeout=1800,
    max_containers=1,
    schedule=modal.Cron("15 18,0 * * *", timezone="Africa/Johannesburg"),
)
def usa_scan():
    """USA wave — 18:15 and 00:15 SAST, analysis only (never stakes)."""
    import subprocess

    logger.info("Scheduled USA scan starting...")
    result = subprocess.run(
        ["python3", "core_agent/core/strike_tips.py", "scan", "--region", "USA"],
        capture_output=True,
        text=True,
    )
    print(result.stdout)
    if result.stderr:
        print(f"Errors: {result.stderr}")
    return {"status": "complete"}
@app.function(
    image=image,
    secrets=secrets,
    timeout=120,
    # schedule removed for free-tier 5-cron limit — run manually or re-enable on paid plan
)
def daily_spend_report():
    """Emit yesterday's Modal spend to logs + Telegram if > threshold."""
    import json
    import subprocess

    threshold = float(os.getenv("MODAL_SPEND_ALERT_THRESHOLD", "1.50"))
    try:
        result = subprocess.run(
            ["modal", "billing", "report", "--for", "yesterday", "--json"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            logger.warning(f"Spend report failed: {result.stderr[:200]}")
            return {"status": "failed", "error": result.stderr[:200]}
        data = json.loads(result.stdout or "[]")
        total = sum(float(r.get("cost", 0)) for r in data if isinstance(r, dict))
        logger.info(f"Yesterday Modal spend: ${total:.2f} (threshold ${threshold:.2f})")
        if total > threshold:
            try:
                import telegram

                token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
                chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
                if token and chat_id:
                    bot = telegram.Bot(token=token)
                    import asyncio

                    asyncio.run(
                        bot.send_message(
                            chat_id=chat_id,
                            text=f"⚠️ *Modal spend alert*\nYesterday: ${total:.2f} (threshold ${threshold:.2f})",
                            parse_mode="Markdown",
                        )
                    )
            except Exception as e:
                logger.warning(f"Spend alert Telegram failed: {e}")
        return {"status": "ok", "yesterday_spend": round(total, 4)}
    except Exception as e:
        logger.warning(f"Spend report error: {e}")
        return {"status": "error", "error": str(e)}


@app.function(
    image=image,
    secrets=secrets,
    volumes=VOLUMES,
    memory=1024,
    timeout=1800,
    max_containers=1,
)
async def run_scan(chat_id: Optional[int] = None):
    """Run strike-tips daily scan for all tracks (manual one-shot or via /scan)."""
    import os, telegram
    from core_agent.core.strike_brain import brain

    logger.info("Starting Strike Tips Scan on Modal...")
    brain.initialize()

    async def _progress(track: str, i: int, total: int):
        if chat_id:
            try:
                bot = telegram.Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"📊 *Scan Progress:* {i}/{total} — {track.title()} done...",
                    parse_mode="Markdown",
                )
            except Exception:
                pass

    result = await brain.strike.run_daily_scan(progress_callback=_progress)

    if chat_id and brain.strike:
        try:
            bot = telegram.Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"✅ *Daily Scan Complete*\n\n"
                    f"Tracks: *{result.get('tracks_scanned', 0)}*\n"
                    f"Value Bets: *{result.get('total_value_bets', 0)}*\n"
                    f"Auto-Bets: *{result.get('auto_bets_placed', 0)}*"
                ),
                parse_mode="Markdown",
            )
        except Exception as e:
            logger.error("Failed to send scan result: %s", e)

    return {"status": "complete", **result}


# ── Odds Monitor (scheduled every 5 min, replaces 24/7 min_containers=1) ─
@app.function(
    image=image,
    secrets=[modal.Secret.from_name("cloudflare-mcp")]
    + secrets
    + [modal.Secret.from_name("strike-cf-kv")],
    volumes=VOLUMES,
    memory=1024,
    timeout=900,
    max_containers=1,
    scaledown_window=60,
    schedule=modal.Cron("*/5 * * * *", timezone="Africa/Johannesburg"),
    env={"OLLAMA_HOST": os.getenv("OLLAMA_HOST", "https://gmpho--strike-tips-ollama-cloud-ollama.modal.run"),
         # The ATR browser tier keeps its profile off the data volume so a
         # browser run can never block that volume's reload.
         "ATR_BROWSER_PROFILE": BROWSER_PROFILE_DIR},
)
async def run_odds_monitor():
    """Scheduled odds sync — one cycle every 5 min (05:00-23:00 SAST effective)."""
    # Cost guard (Oct-2026): no SA racing runs 23:00-05:00 SAST, so night
    # cycles are pure credit burn (container start + full init for zero
    # meetings). Early exit before touching the monitor. Saves ~96 runs/day.
    try:
        from core_agent.core.racing_hours import in_quiet_hours, sast_hour
        if in_quiet_hours(sast_hour()):
            # Don't stand down while the card still has live (unfinished)
            # races — international/US meetings run past 23:00 SAST.
            _live = False
            try:
                from core_agent.core.snapshot_cache import get_snapshot as _gs
                _evs = (_gs() or {}).get("events") or {}
                _live = any(
                    isinstance(v, dict) and not v.get("isFinished")
                    for v in _evs.values()
                )
            except Exception:
                _live = False
            if not _live:
                logger.info("Odds monitor quiet-hours skip")
                return
            logger.info("Odds monitor quiet-hours: live races still on card, running")
    except Exception as _e:
        logger.debug("quiet-hours check skipped: %r", _e)
    # Meeting-aware skip (Oct-2026 cost work): dark days have no SA card,
    # so a full monitor cycle is pure burn. One cheap volume read decides.
    # Fail-OPEN: any hiccup reading the snapshot runs the cycle anyway —
    # a missed meeting costs more than a wasted run.
    try:
        from core_agent.core.snapshot_cache import get_snapshot as _get_snap
        from core_agent.core.racing_hours import has_meetings_today as _has_meet
        if not _has_meet(_get_snap()):
            logger.info("Odds monitor dark-day skip (no meetings in snapshot)")
            return
    except Exception as _e:
        logger.debug("meeting check failed, running anyway: %r", _e)
    # Europe wave: docker scheduler owns the 12:30 firing
    # (scheduler.europe_scan_job). A Modal piggyback here would double-digest
    # — separate volumes mean no shared once-per-day mutex. europe_scan stays
    # manual-trigger on Modal until the cron slot frees.
    from core_agent.core.adaptive_odds_monitor import AdaptiveOddsMonitor

    monitor = AdaptiveOddsMonitor()
    await monitor.initialize()
    await monitor.run_single_cycle()
    logger.info("Odds monitor single cycle complete")
    # Piggyback keep-warm: ping serve_api so its container never goes fully
    # cold (Sep-2026: 2.5-min cold starts timed out every Pages proxy call
    # at ~35s). Fire-and-forget — must never fail the monitor cycle. The
    # standalone keep_warm() below stays for manual triggers (5-cron limit).
    try:
        import httpx as _httpx

        _warm = _httpx.get(
            "https://gmpho--strike-tips-racing-serve-api.modal.run/api/system/health",
            timeout=8,
        )
        logger.debug("serve_api warm ping: %s", getattr(_warm, "status_code", "?"))
    except Exception as _warm_err:
        logger.debug("serve_api warm ping skipped: %s", _warm_err)
    # Piggyback intelligence passes: heartbeat dreams + swarm backfill/news
    # only run as infinite loops (docker) — on Modal cron they never execute,
    # so telemetry/news/dreams go silent when docker is off (Sep-2026: 8h
    # gap). Every 2nd cycle (~10 min), time-boxed so a hung provider call
    # can never blow the 900s cron budget. Volume-backed counter: cron
    # containers are stateless.
    try:
        _ctr_path = "/app/data/.piggyback_counter"
        try:
            with open(_ctr_path) as _f:
                _ctr = int((_f.read() or "0").strip() or 0)
        except Exception:
            _ctr = 0
        try:
            with open(_ctr_path, "w") as _f:
                _f.write(str(_ctr + 1))
        except Exception:
            pass
        if _ctr % 2 == 1:
            import asyncio as _asyncio

            async def _piggyback() -> None:
                try:
                    from core_agent.core.heartbeat import _run_heartbeat_tick
                    from core_agent.skills.memory.chroma_memory import RacingMemory
                    await _asyncio.wait_for(
                        _run_heartbeat_tick(RacingMemory()), timeout=180
                    )
                except Exception as _e:
                    logger.debug("piggyback heartbeat skipped: %s", _e)
                try:
                    from core_agent.skills.swarm_researcher import (
                        backfill_form_insights,
                        poll_news,
                    )
                    from core_agent.core.snapshot_cache import get_snapshot

                    _snap = get_snapshot() or {}
                    if _snap.get("events"):
                        await _asyncio.wait_for(
                            backfill_form_insights(_snap), timeout=240
                        )
                    await _asyncio.wait_for(poll_news(), timeout=120)
                except Exception as _e:
                    logger.debug("piggyback swarm skipped: %s", _e)

            await _asyncio.wait_for(_piggyback(), timeout=500)
            logger.info("Odds monitor piggyback intelligence pass complete")
    except Exception as _piggy_err:
        logger.warning("piggyback intelligence skipped: %s", _piggy_err)
    # Settlement piggyback (Oct-2026): the in-app 5-min settler dies with
    # container churn (fresh scheduler every few minutes, zero executions),
    # so settlement rides this cron heartbeat instead. Fully guarded and
    # time-boxed — never fails the monitor cycle; partial progress persists
    # per-bet, the rest drains next cycle.
    try:
        import asyncio as _asyncio3

        async def _settle_tick() -> None:
            try:
                from core_agent.skills.result_tracker import ResultTracker
                from core_agent.skills.bankroll_manager.governor import (
                    BankrollGovernor,
                )
                _gov = BankrollGovernor(data_dir="/app/data")
                _rt = ResultTracker(bankroll_governor=_gov)
                _settled = await _asyncio3.wait_for(
                    _rt.check_and_settle_open_bets(), timeout=180
                )
                logger.info(
                    "Odds monitor piggyback settle pass: %d settled",
                    len(_settled or []),
                )
            except Exception as _e:
                logger.warning("piggyback settle skipped: %s", _e)

        await _asyncio3.wait_for(_settle_tick(), timeout=240)
    except Exception as _e:
        logger.warning("piggyback settle wrapper failed: %s", _e)
    # League settlement piggyback (Nov-2026): settle open league picks from
    # confirmed results WITHOUT touching result_tracker/governor. Fully
    # guarded — never fails the monitor cycle; partial progress persists.
    try:
        import asyncio as _asyncio4

        async def _league_settle_tick() -> None:
            try:
                # League picks live in league_picks.jsonl on the volume — the
                # Supabase league_* tables were never populated, so the first
                # version of this piggyback read empty tables and settled
                # nothing (Nov-2026: every pick stayed "pending" forever).
                import datetime as _dt

                # SA league picks need official cards (finishing positions +
                # SP). ATR does not cover South African racing at all, so
                # without this fetch every SA pick hangs until it expires
                # (Nov-2026: Kenilworth and Turffontein picks pending for
                # days). Raceform is the source; only meetings that still
                # have pending picks are fetched, a couple per cycle, off
                # the event loop so the monitor cycle is never blocked.
                #
                # 14-day lookback (not 3): the Offtrackbetting fallback was
                # returning zero courses/cards for UK/IRE meetings, so picks
                # from Dec-9/Dec-14 sat beyond the old 3-day window with no
                # result at all. A full week past the 7-day expiry lets the
                # fixed parser recover them before settlement voids them.
                try:
                    from core_agent.skills.league.results_feed import (
                        backfill_missing_results,
                    )

                    _bf = await _asyncio4.to_thread(
                        backfill_missing_results, "/app/data", 14, 2
                    )
                    if _bf.get("races") or _bf.get("errors"):
                        logger.info("League results backfill: %s", _bf)
                except Exception as _bf_e:
                    logger.warning("League results backfill failed: %s", _bf_e)

                from core_agent.skills.league.settlement import settle_open_picks
                stats = settle_open_picks(
                    "/app/data",
                    now_iso=_dt.datetime.now(_dt.timezone.utc).isoformat(),
                )
                if stats.get("settled"):
                    # Modal volumes only become visible to the API container
                    # after commit() — without this, freshly settled picks
                    # stay "pending" until this container happens to die.
                    try:
                        data_volume.commit()
                    except Exception as _ce:
                        logger.warning("league settle commit failed: %s", _ce)
                    logger.info("League settle pass: %s", stats)
                else:
                    logger.info(
                        "League settle pass: nothing to settle (%s pending)",
                        stats.get("pending"),
                    )
            except Exception as _e:
                logger.warning("league piggyback settle failed: %s", _e)

        await _asyncio4.wait_for(_league_settle_tick(), timeout=180)
    except Exception as _e:
        logger.warning("league piggyback wrapper failed: %s", _e)
    # Europe heartbeat (Oct-2026): the in-app 12:30 fire dies with container
    # churn (missed entirely on quiet days), so the daily Europe scan rides
    # this cron instead. Volume-stamped once-per-day gate, fire-and-forget
    # spawn (the scan takes ~15 min; awaiting it would blow the 900s cron
    # budget). Fully guarded — never fails the monitor cycle.
    try:
        import datetime as _dt

        try:
            from zoneinfo import ZoneInfo as _ZI
            _sast = _ZI("Africa/Johannesburg")
        except Exception:
            _sast = None
        _now = _dt.datetime.now(_sast) if _sast else _dt.datetime.now()
        _today = _now.date().isoformat()
        _stamp_path = "/app/data/.europe_scan_date"
        _stamped = ""
        try:
            with open(_stamp_path) as _f:
                _stamped = (_f.read() or "").strip()
        except Exception:
            pass
        if _stamped != _today and (_now.hour, _now.minute) >= (12, 30):
            import modal as _modal

            _fn = _modal.Function.from_name(
                "strike-tips-racing", "europe_scan")
            _fn.spawn()
            try:
                with open(_stamp_path, "w") as _f:
                    _f.write(_today)
            except Exception:
                pass
            logger.info(
                "Europe heartbeat: spawned europe_scan for %s", _today)
        else:
            logger.debug(
                "Europe heartbeat: already ran %s / too early",
                _stamped or "never",
            )
    except Exception as _e:
        logger.debug("Europe heartbeat spawn skipped: %s", _e)


# ── Keep-warm ping for serve_api during racing hours (05:00-22:00) ─
@app.function(
    image=image,
    secrets=secrets,
    timeout=30,
    # schedule removed for free-tier 5-cron limit — keep via run_odds_monitor cadence
)
def keep_warm():
    """Ping serve_api health every 10 min during racing hours — prevents cold start."""
    import httpx

    url = "https://gmpho--strike-tips-racing-serve-api.modal.run/v1/health"
    try:
        httpx.get(url, timeout=10)
        logger.info("keep_warm ping ok")
    except Exception as e:
        logger.debug(f"keep_warm ping failed: {e}")
    return {"status": "pinged"}
