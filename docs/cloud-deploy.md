# Cloud Deploy — Strike Tips Racing Bot (December 2026)

## Architecture (v4 — Modal primary · Cloudflare Pages frontend)

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Cloudflare Pages — strike-tips-hud.pages.dev                           │
│  Vite + React 19 + Three.js + Tailwind 4                                │
│  • Pages Functions (/api/podcast/*, /api/chat, /api/live, /api/search)  │
│  • middleware.ts routes API calls: Cloudflare Worker vs Modal          │
│  • public/_redirects (SPA fallback) + public/_headers (COOP/COEP)      │
└───────────────┬───────────────────────────────────────┬─────────────────┘
                │ /api/health, /api/knowledge/*,         │ /api/agent, /api/league/*,
                │ /api/racing/form/*, /mcp               │ /api/podcast/*, /v1/*, ...
                ▼                                        ▼
┌───────────────────────────────┐      ┌──────────────────────────────────┐
│ Cloudflare Worker (free)      │      │ Modal — strike-tips-racing       │
│ striketips-mcp.gmphorg379.    │      │  serve_api (FastAPI + Telegram)  │
│ workers.dev                   │      │  schedules + odds monitor        │
│ • 16 MCP tools                │      │  • daily_scan 05:00 SAST         │
│ • OKF bundle (25 docs)        │      │  • value_scan 09:30 SAST         │
│ • D1 + KV odds cache          │      │  • usa_scan 18:15 & 00:15 SAST   │
│ • 13 REST endpoints           │      │  • run_odds_monitor */5 min      │
└───────────────────────────────┘      │    (odds + league backfill/settle│
                                       │     + podcast heartbeat)         │
                                       │  Volume strike-tips-data /app/data│
                                       │  Volume strike-tips-browser       │
                                       └──────────────────────────────────┘
                                                        │
                                                        ▼
                                       ┌──────────────────────────────────┐
                                       │ Modal — strike-tips-ollama-cloud │
                                       │ gmpho--strike-tips-ollama-cloud- │
                                       │ ollama.modal.run                 │
                                       │ functiongemma:270m, qwen3.5:0.8b,│
                                       │ embeddinggemma:300m              │
                                       └──────────────────────────────────┘
```

> Vercel is retired (its config was deleted Nov-2026). Production frontend is
> Cloudflare Pages; the old Vercel URL is kept paused only as a fallback.

---

## Modal App 1: `strike-tips-racing` (Main API + cron)

| Entry Point | Type | Schedule / Trigger | Description |
|-------------|------|--------------------|-------------|
| `serve_api` | `@modal.asgi_app()` | Always-on (scales to zero, 60s window) | FastAPI app (all routes), Telegram webhook, `/v1/*`, OpenAI-compatible chat |
| `daily_scan` | `@app.function()` | `0 5 * * *` Africa/Johannesburg | Daily scan + autonomous Swarm Podcast |
| `value_scan` | `@app.function()` | `30 9 * * *` Africa/Johannesburg | Morning live-odds value scan + autonomous podcast retry (idempotent per UTC day) |
| `usa_scan` | `@app.function()` | `15 18,0 * * *` Africa/Johannesburg | USA evening + late-night wave (analysis only, never stakes) |
| `run_odds_monitor` | `@app.function()` | `*/5 * * * *` Africa/Johannesburg | Odds sync (05:00–23:00 SAST guard), league backfill (14-day lookback, 2 meetings/cycle), `settle_open_picks`, volume commit, heartbeat |
| `europe_scan` | `@app.function()` | Manual (schedule disabled for free-tier cron limit) | UK/IRE afternoon-wave scan |
| `register_webhook` | `@app.function()` | Manual | Set/verify Telegram webhook |
| `reconcile_ledger` | `@app.function()` | Manual | Compare JSON vs Postgres ledger; Telegram alert on drift |
| `keep_warm` | `@app.function()` | Manual (or via monitor cadence) | Ping `/v1/health` to avoid cold start |
| `daily_spend_report` | `@app.function()` | Manual (schedule removed) | Modal spend summary |

Free-tier constraint: Modal allows 5 crons; the schedules above use all 5, so
`europe_scan`, `reconcile_ledger`, `keep_warm` and `daily_spend_report` remain
manual on Modal (Docker scheduler owns 12:30 locally).

**Image**: built from `Dockerfile` (no Ollama installed)
**Secrets** (shared `secrets` list): `strike-tips-secrets`, `strike-tips-api-key`,
`strike-tips-search`, `supabase-strike-tips`, `cloudflare-kv`.
`run_odds_monitor` additionally mounts `cloudflare-mcp` and `strike-cf-kv`.
Never commit secret values; see `docs/SUPABASE_LEDGER_AUTH.md` for Supabase
service-key handling (service key stays on Modal only).
**Volumes**:
- `strike-tips-data` → `/app/data` (snapshots, picks, confirmed results,
  podcasts, ledger, caches — see `docs/ARCHITECTURE.md`)
- `strike-tips-browser` → `/app/browser` (ATR browser profile, separate so a
  browser run cannot block the data volume reload)
**Env**: `OLLAMA_HOST=https://gmpho--strike-tips-ollama-cloud-ollama.modal.run`,
`TELEGRAM_TWA_URL=https://strike-tips-hud.pages.dev`, `SCHEDULER_DISABLE=europe_scan`.

Deploy (from repo root):

```bash
modal deploy -m core_agent.core.modal_app
```

Health check:

```bash
curl -s https://gmpho--strike-tips-racing-serve-api.modal.run/api/health
# {"status":"ok"}
```

### Modal App 2: `strike-tips-ollama-cloud` (Standalone Ollama)

| Detail | Value |
|--------|-------|
| **File** | `core_agent/core/ollama_cloud.py` |
| **Image** | `debian_slim` (lightweight, no GPU) |
| **Models baked in** | `functiongemma:270m`, `qwen3.5:0.8b`, `embeddinggemma:300m` |
| **Endpoint** | `https://gmpho--strike-tips-ollama-cloud-ollama.modal.run` |
| **Container** | 2 CPU, 2048MB, `scaledown_window=300`, `min_containers=1` |
| **OLLAMA_KEEP_ALIVE** | 3600s (1hr keep-alive between requests) |
| **OLLAMA_MAX_LOADED_MODELS** | 2 (avoids OOM) |

Startup: non-blocking `subprocess.Popen(["ollama", "serve"])` → immediate return.
Cold start: ~51s (`functiongemma:270m`) to 19+ min (`qwen3.5:0.8b`).
Warm reuse: <10s for subsequent requests.

Deploy:

```bash
modal deploy -m core_agent.core.ollama_cloud
```

---

## MessageBus Architecture

```
                 ┌──────────────────┐
                 │  MessageBus       │
                 │  (asyncio.Queue)  │
                 │                   │
                 │  inbound Queue ───│── worker_loop(processor)
                 │  outbound Queue   │     │
                 │  _subscribers[]   │     ▼
                 └──────────────────┘  AgentLoop.process()
                         │                   │
                    subscribe()         AgentRunner.run_stream()
                         │                   │
                    OutboundMessage      TaskRouter.stream()
```

### Flow for /v1/chat/completions

1. `openai.py:handle_chat_completions()` creates `InboundMessage`, publishes to bus
2. `MessageBus.worker_loop` picks it up, calls `AgentLoop.process(msg)`
3. `AgentLoop` builds context via `ContextBuilder.build()` (injects snapshot, memory, history)
4. `AgentRunner.run_stream()` → `TaskRouter.stream()` processes:
   - **Phase 0**: `_try_snapshot_answer()` — read JSON snapshot data, format directly, no model call
   - **Phase 0b**: `_detect_specialist()` — map query keywords to specialist Ollama models
   - **Phase 1**: `_try_cloud_concurrent()` — Gemini/Groq chain with short deadline
   - **Phase 2**: functiongemma:270m fallback (tool-capable cloud model)
   - **Phase 3**: Fast offline response for non-tool queries
   - **Phase 4**: Final fallback models (func_gemma, qwen3.5)
5. Response chunks flow back through MessageBus → subscriber → SSE response

### Model Configuration (Dec-2026)

Centralized in `core_agent/config/model_config.py`:

- **Gemini chain:** `gemini-2.5-flash`, `gemini-2.0-flash` (plus podcast
  `gemini-3.8-flash` with `gemini-2.5-flash` fallback, Gemma 4
  `gemma-4-31b-it`, TTS `gemini-3.1-flash-tts-preview`).
- **Groq:** `openai/gpt-oss-120b` (orchestrator/reasoner), `openai/gpt-oss-20b`
  (fast reads); TTS fallback `canopylabs/orpheus-v1-english`. Retired
  Llama/DeepSeek IDs are no longer used.
- **Ollama cloud/local:** `racing_llama`, `racing_qwen`, `func_gemma`,
  `lfm_racing`, `ds_racing`; embedder `embeddinggemma:300m`.

---

## Phase 0: Snapshot Data Access

`TaskRouter._try_snapshot_answer()` reads local JSON snapshot files and formats responses directly — no model call needed. This bypasses cloud provider failures for common data-retrieval queries.

| Query Pattern | Snapshot File | Format |
|---------------|---------------|--------|
| "market movers" | `atr_movers_snapshot.json` | Horse, course, time, current odds, first show, movement % |
| "predictor tips" | `atr_predictor_snapshot.json` | Horse, prediction, data quality %, percent ahead |
| "recent results" | `atr_results_snapshot.json` | Course, date, time, runners with position and odds |
| "race at [track]" | `market_snapshot_latest.json` | Race name, time, runner count, weights, odds |

**Critical fix**: `_extract_user_query()` strips the context wrapper (snapshot/history/memory injected by `ContextBuilder`) and returns only the original user message. Without this, ALL queries matched the "race" keyword in the injected context.

## Provider Routing

```
User Query
    │
    ▼
_extract_user_query() → removes ContextBuilder wrapper
    │
    ▼
_try_snapshot_answer()
    │  ┌─ "market mover" → ATR_MOVERS_PATH
    │  ├─ "predictor|predict" → ATR_PREDICTOR_PATH
    │  ├─ "result" → ATR_RESULTS_PATH
    │  └─ "odds|race" → MARKET_SNAPSHOT_PATH → get_odds_snapshot()
    │
    ├─ snapshot found → return formatted text (NO model call)
    │
    ▼
_detect_specialist() → keyword → specialist model
    │
    ├─ specialist found → Ollama model override
    │
    ▼
_try_cloud_concurrent() → Groq + Gemini chain (short deadline)
    │
    ├─ response → return
    │
    ▼
functiongemma:270m (Ollama cloud tool-capable model)
    │
    ├─ response → return
    │
    ▼
_needs_tools?
    │
    ├─ No → "offline mode" fast response
    │
    ▼
qwen3.5:0.8b (final fallback)
```

See `docs/PODCAST_VOICE_FORM_CLOUD_MODELS.md` for podcast model routing and
`docs/LEAGUE_SETTLEMENT.md` for the league results feed and settlement behavior.

---

## League Backfill & Settlement (piggybacked on the odds monitor)

Every 5-minute `run_odds_monitor` cycle, fully guarded so it never breaks the
odds sync:

1. `backfill_missing_results("/app/data", 14, 2)` — fetch official cards for up
   to 2 meetings per cycle that still have pending picks, looking back **14
   days** (Raceform for SA; Offtrackbetting fallback for UK/IE/HK/USA).
2. `settle_open_picks("/app/data")` — settle or expire open picks (7-day
   `PICK_EXPIRY_DAYS`, never guessed).
3. `data_volume.commit()` when anything settled, so the API container sees the
   new state.

**Offtrackbetting caveat (Dec-2026):** the parser is fixed and OTB cards fetched
from the host network work, but **Modal egress gets HTTP 403** from
`json.offtrackbetting.com` and `www.offtrackbetting.com/results/` (even with
`curl_cffi` impersonation); the live API returns `200 {}` for past dates.
Automatic future Modal-side OTB fetches will miss cards until egress is
restored or replaced. Workaround: fetch cards from an accepted host and ingest
them with `POST /api/league/ingest-results` (API key) or the `ingest_card` CLI;
longer term add an alternate results source or a Cloudflare Worker proxy.
Recovery completed Dec-2026: 18 OTB cards (Kempton Dec-9, Wolverhampton Dec-14)
ingested into `confirmed_results.jsonl`; production state **997 picks, 0
pending**.

---

## Telegram Webhook

- **URL**: `https://gmpho--strike-tips-racing-serve-api.modal.run/telegram-webhook`
- **Mode**: webhook (not polling) — avoids update conflicts
- **Access control**: PIN-based auth (`/auth <PIN>`), checks `is_authorized()`
- **Flow**: Webhook receives message → creates InboundMessage → publishes to MessageBus → AgentLoop processes → OutboundMessage response → bot sends reply
- **Timeout**: 180s for long queries (scan, analysis)

---

## Quick Reference

```bash
# Deploy main API
modal deploy -m core_agent.core.modal_app

# Deploy standalone Ollama cloud
modal deploy -m core_agent.core.ollama_cloud

# Stop all containers (forces fresh deploy)
modal app stop strike-tips-racing -y

# Run one-off scan
modal run core_agent.core.modal_app::run_scan

# Register Telegram webhook
modal run core_agent.core.modal_app::register_webhook

# Manual ledger reconcile (requires RECONCILE_USER_ID)
modal run core_agent.core.modal_app::reconcile_ledger

# Local chat
python3 -m core_agent.core.strike_tips chat
```

---

## Limitations & Notes

- **Cold start**: Ollama cloud takes 51s–19min for first request per model. `min_containers=1` keeps one container warm. `OLLAMA_KEEP_ALIVE=3600` reuses loaded models for 1hr.
- **2 CPU limit**: Modal free tier only 2 CPUs; large models like `qwen3.5:0.8b` are memory-bound, not CPU-bound.
- **No GPU**: All models run on CPU. Next step: GPU tier for faster inference.
- **scaledown_window=300**: After deploy, old containers serve for 5min. Use `modal app stop` to kill immediately.
- **Data volume**: `strike-tips-data` persists snapshots/picks/results/podcasts across deploys. Run `sync_data_to_modal.py` to push local data.
- **Streaming timeout**: 25s `asyncio.wait_for` on bus subscriber prevents hanging past proxy limits.
- **Browser volume isolation**: ATR browser profile lives on `strike-tips-browser` so Chromium's open files never block a `strike-tips-data` reload.
- **Modal egress blocks OTB**: see the League section above.
