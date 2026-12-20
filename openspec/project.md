# Project: Kimi Agent Strike Tips Racing Bot

## Purpose

South African Horse Racing Intelligence System — God Mode betting assistant that identifies **value bets** (mathematical edge, not tips) across South African tracks plus global coverage (USA, Japan, Hong Kong, Australia, UK/IE, etc.) via Betway/TAB. Provides disciplined staking, Bayesian learning, real-time HUD, a Predictor League (picks + public leaderboard), an autonomous Swarm Podcast, and PDF racecard picks.

Core promise: **Probability edge analysis + Half-Kelly staking with hard guards** (5% max per bet, 20% daily loss halt, DSI scaling) — not "hot tips". League picks are points-only and never touch bankroll or money ledgers.

## Tech Stack

**Languages:** Python 3.9+ (backend), TypeScript (frontend/worker)

**Backend — `core_agent/` (Modal serverless + Docker):**
- FastAPI + Pydantic, `httpx`, `asyncio`
- Scrapers: `Scrapling` (StealthyFetcher/Fetcher), `Playwright` (odds-monitor)
- AI: Ollama local/cloud (`racing_llama`, `racing_qwen`, `func_gemma`, `lfm_racing`, `ds_racing`, `embeddinggemma:300m`), Groq (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`), Gemini (`gemini-2.5-flash`, `gemini-2.0-flash`)
- Podcast AI: Gemini (`gemini-3.8-flash` with `gemini-2.5-flash` fallback), Gemma 4 (`gemma-4-31b-it`), Groq (`openai/gpt-oss-120b`); TTS Gemini `gemini-3.1-flash-tts-preview` + Groq Orpheus fallback
- League: pure scoring/rollups/settlement modules in `core_agent/skills/league/`; Supabase JWT auth for picks, machine API key for results ingestion
- Memory: ChromaDB `form_insights` + JSONL + Honcho + `curated_memory` (agent_notes.md / user_prefs.md)
- Data sources: Betway API (`betway_api.py`), TAB4Racing, AtTheRaces (`attheraces_api.py`), Raceform (SA official cards), Offtrackbetting fallback (UK/IE/HK/USA), Computaform + cached Winning Form enrichment, RSS (BBC/Guardian/Mirror)
- Storage on Modal volume: JSON/JSONL snapshots, `league_picks.jsonl`, `confirmed_results.jsonl`, `settled_winners.jsonl`, `podcasts.json`, `pdf_cache/`
- Tests: `pytest` (**1,300+ tests**; last full run Dec-2026: 1351 passed, 26 skipped), Black/flake8

**Edge — `cloudflare_mcp_edge/` (always-free Worker):**
- TypeScript, `@modelcontextprotocol/sdk` v1.29.0 (stateless `WebStandardStreamableHTTPServerTransport`), Zod, Wrangler
- D1 form insights + KV live odds cache (TTL 300s), **25-doc OKF knowledge bundle** (8 SA tracks + index, UK/IE/international indexes, conditions, 5 strategy docs) compiled via `node scripts/build-knowledge.js`
- 16 MCP tools + 13 REST endpoints

**Frontend — `strike-tips-hud/` (Cloudflare Pages):**
- Vite 8 + React 19 + TypeScript + Three.js, Tailwind CSS 4.0, Framer Motion, WebLLM (MLC-AI) for browser-local LLM
- Hosting: Cloudflare Pages (`https://strike-tips-hud.pages.dev`); `public/_redirects` SPA fallback, `public/_headers` COOP/COEP; **Vercel retired Nov-2026** (no `vercel.json`)
- Routing: `middleware.ts` (Cloudflare Worker vs Modal) + Pages Functions (`functions/api/` for podcast/chat/live/search)
- Key views: `PicksView`, `LeaderboardView` (Predictor League), `PdfPicksView`, `SwarmPodcastView`, `TelemetryView`
- Beta flags: `src/lib/beta.ts` (`pdfPicks` default true; `VITE_BETA_PDF_PICKS`, legacy `VITE_BETA_CLOSER_BOX`, `?beta=1/0` override)

## Architecture & Conventions

**3-Layer Flow:**
```
Cloudflare Pages HUD --middleware.ts / Pages Functions-->
    Cloudflare Worker (OKF/D1/KV, 16 MCP tools, cheap reads)
    Modal Backend (FastAPI, Telegram bot, AI swarm, Dream/DSI, odds, league, podcast)
```
- `Docker` 4-container stack: `strike-bot-new` (FastAPI :8000), `odds-monitor-new`, `redis`, `ollama`, `redisinsight`
- Modal app `strike-tips-racing`: `serve_api` (always-on ASGI), schedules `daily_scan` (05:00 SAST), `value_scan` (09:30 SAST), `usa_scan` (18:15/00:15 SAST), `run_odds_monitor` (`*/5`, includes league backfill `(14d, 2 meetings)` + `settle_open_picks` + volume commit); `europe_scan`, `reconcile_ledger`, `keep_warm`, `daily_spend_report`, `register_webhook` are manual (free-tier 5-cron limit)
- Volumes: `strike-tips-data` → `/app/data`; `strike-tips-browser` → `/app/browser` (ATR profile isolated)
- `core_agent/core/strike_brain.py` singleton, regex/keyword intent routing in `core_agent/agent/providers/task_router.py` (~0ms), gateway `TaskRouter`
- `core_agent/skills/swarm_researcher.py`: background loop `run_swarm_loop(interval=600)` + `enrich_snapshot_with_insights` — region detection from Betway `en` prefix, field blurbs, gated web-grounded Groq (6/cycle)
- `core_agent/core/telemetry.py` ring buffer + Redis `agent:telemetry` fanout, SSE `event:telemetry`
- `core_agent/core/heartbeat.py` (Dream Engine, 5-min)
- Paths centralized in `core_agent/config/paths.py` (`DATA_DIR=/app/data`); `PYTHONPATH=/app` in Docker
- Types: dataclasses + Enums + typed `Runner`/`RaceEvent`/`BetRecord`; pnpm/vite absolute imports; gambling-free tool names (`record_selection` not `place_bet`)

## Domain Knowledge

- **Markets:** Focus SA tracks (Fairview, Kenilworth, Greyville, etc.) plus global fallback; `en` field like `"USA: Saratoga"` drives region detection (USA/Japan/SA/UK etc.)
- **Math:** `BankrollGovernor` — Half-Kelly, 5% cap, 20% daily halt, Dream Stress Index DSI <20%→1.0x / 20-50%→0.75x / >50%→0.50x; `winProbability` + `edge` injected from daily-scan `value_bets` into `Runner`
- **League scoring:** top 4 only score; 1st = field size + SP bonus (capped 40), 2nd/3rd/4th = ½/¼/⅛ of base; `MIN_TIPS_TO_QUALIFY = 5`, `DECAY_DAYS = 7`; human board and system board never rank together; picks lock 5 min before off; one pick per race per user
- **League settlement:** only confirmed cards (Raceform SA / Offtrackbetting fallback / operator ingest) prove results; winner archive confirms wins only; partial cards cannot prove losses; unprovable picks expire as `expired` after `PICK_EXPIRY_DAYS = 7`; never touches bankroll ledger. See `docs/LEAGUE_SETTLEMENT.md`
- **Offtrackbetting caveat:** OTB parser is fixed (embedded JSON catalogue, snake_case + legacy camelCase, newest-first duplicate IDs, region-aware resolution), host-network fetches work, but Modal egress gets HTTP 403 on OTB JSON/index endpoints (live API returns `{}` for past dates). Current workaround: host fetch + `POST /api/league/ingest-results`; future automatic fetching needs an alternate source or accepted-egress proxy
- **Podcast:** autonomous daily multi-region script (SA+UK+USA, UK+USA on SA dark days) generated from `daily_scan`/`value_scan` (idempotent per UTC day); manual engine selector; four cast personas; saved episodes latest 30 in `podcasts.json`; device-voice fallback when TTS fails
- **PDF Picks:** client-side A4 racecard (jsPDF/jsPDF-autotable) with computed KPIs, overview + detail tables, cached Computaform SA/UK + Winning Form sections (`magic_tips`, `money_horses`, `whos_hot`, `wf_predicts`, `jt_combos`), honest `—` for nulls
- **RAG:** `save_racing_insight()` → ChromaDB `type:"racing_insight"` (region/source/ts) + `swarm_insights.json` per-outcomeId cache + `news_linked_<date>.json` dedupe
- **24 MAF tools** in `TOOL_REGISTRY` (`maf_tool_registry.py`): value/edge/odds/ATR/dream tools, hybrid/keyword search, `analyze_full_race_card`, plus Composio analysis-sheet/PnL/tip-post tools

## Constraints & Standards

- Never bypass `BankrollGovernor` limits; `PAPER_TRADING=true` locally
- Never fabricate or guess race results; league picks settle only from evidence or expire honestly after 7 days
- Keep tool names gambling-free for model filters
- Black (88 cols), 4-space Python, absolute imports, Google-style docstrings
- `navigator.storage.estimate()` + `persist()` before WebLLM weight download; `Cross-Origin-Opener-Policy: same-origin` / `Cross-Origin-Embedder-Policy: require-corp` for WASM threads
- Env: `.env` never committed; `STRIKE_TIPS_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `TELEGRAM_*`, `REDIS_URL`, `CHROMA_*`, `SUPABASE_*` (service role stays Modal-only)
- Protected paths (ask before touching): `core_agent/skills/result_tracker.py`, `core_agent/skills/bankroll_manager/governor.py`, `core_agent/api_pkg/__init__.py`, `core_agent/core/modal_app.py`, `strike-tips-hud/functions/`, `core_agent/tests/`; never re-add `vercel.json`

## Key Paths

- League: `core_agent/skills/league/{regions,results_feed,settlement,scoring,rollups,ingest_card,backfill_alerts}.py`, `core_agent/routes/league.py`, `strike-tips-hud/src/components/league/{PicksView,LeaderboardView}.tsx`, `docs/LEAGUE_SETTLEMENT.md`
- Podcast: `core_agent/routes/podcast.py`, `core_agent/services/podcast_service.py`, `strike-tips-hud/functions/api/podcast/[[route]].ts`, `strike-tips-hud/src/components/SwarmPodcastView.tsx`, `strike-tips-hud/server/podcast-service.ts`
- PDF Picks: `core_agent/routes/racing.py` (`/api/racing/pdf-enrichment`, `/api/racing/exotics`), `strike-tips-hud/src/components/pdf-picks/PdfPicksView.tsx`, `strike-tips-hud/src/utils/racecardPdf.ts`
- Shared: `core_agent/skills/swarm_researcher.py`, `core_agent/core/telemetry.py`, `core_agent/core/adaptive_odds_monitor.py:enrich_snapshot_with_insights`
- Routes/security: `core_agent/routes/monitoring.py` (`GET /api/news`, `GET /api/telemetry`, `event:telemetry`), `core_agent/core/security.py` (`SAFE_PATHS`)
- HUD: `strike-tips-hud/src/engine/data-bridge.ts`, `strike-tips-hud/src/store/hud-store.ts` (`telemetry: []`), `strike-tips-hud/src/components/sidebar/TelemetryView.tsx`, `strike-tips-hud/src/components/RaceCard.tsx` (sub-row banner, sortable headers, Edge col, per-row ⚡)

## Workflow

Use `/opsx:explore` (read-only) → `/opsx:propose` (this file's context + change artifacts) → `/opsx:apply` (tasks.md) → `openspec archive --yes`

## Football Beta & Client-Side Tools (Dec-2026)

- **Football Beta UI (`strike-tips-hud/src/components/football/`):** Honesty-labeled sample preview gated under **Paid Features** (`isBetaEnabled('football')`) until `/api/football/*` mounts, split cleanly across two views:
  - **`Football` (`/football`, `FootballView.tsx`):** `Today`, `Value`, and `Alerts` tabs, `LiveScoreTicker.tsx`, `ClubBadge.tsx`, `OddsButton.tsx`, `MatchCenterDrawer.tsx` (with `15'–90'` Average Goals Per Period + Corners/SOT snapshot), `TacticalLineupPitch.tsx` (ratings, yellow/red cards, substitution log), `BetSlipWidget.tsx`, Saveable Football System Filter Presets, and dynamic KPI rollups.
  - **`Football Stats` (`/football-stats`, `FootballStatsView.tsx`):** Dedicated deep analytics across `PSL`, `EPL`, `UCL`, and `La Liga` (`League Pulse`, sortable `Extended Table` with `SOT`/`SOTA`/`CRN`/`U2.5%`, `1H`/`2H` `Half-Time Split` records with `Combined | Home | Away`, and sortable `Discipline & Referees`).
- **Python Football Backend & Ingestion Plan (`core_agent/skills/football/`, `docs/FOOTBALL_SOURCES_PLAN.md`):** Pure Python Dixon-Coles Poisson fair-odds model, Half-Kelly capped at `5%`, alert rule matcher, HMAC-SHA512 Paystack webhook verifier, and fail-closed entitlements (`openspec/changes/paid-football-value/`). Source plan documents SA-racing-style Betway (`betway.co.za` preferred over geo-redirecting `betway.com/gb/en`) + SofaScore (`HTTP 403` Varnish on cloud egress → local/`curl_cffi` push + open cloud fallback) + deferred SoccerShop. Mounting in `api_pkg/__init__.py` remains deferred until explicit sign-off.
- **Shared Client Math & Persistence (`strike-tips-hud/src/lib/`):**
  - `local-prefs.ts` — safe versioned `localStorage` helpers (`st_bet_slip_v1`, `st_football_presets_v1`, `st_predictor_weights_v1`, `st_calc_prefs_v1`).
  - `betting-calculators.ts` — Multi-bet (`Singles`, `Doubles`, `Trebles`, `Accumulator`, `Yankee`, `Lucky 15`) + Each-Way, Decimal/Fractional/American odds converter, and Dutching stake splitter inside `BetSlipWidget.tsx`.
  - `prediction-engine.ts` — temperature-scaled Softmax engine (`100.0%` guaranteed sum, Going adjustment, `Value`/`Fair`/`Short`/`No Odds`).
- **Racing & Predictor Extensions:** `RaceTimeline.tsx` (SAST `UTC+2` multi-track swimlane map inside `PicksView.tsx` via `By Meeting | Timeline`) and `SoftmaxLab.tsx` (interactive sliders + Going toggle + live race import inside `PredictorView.tsx` via `AI Picks | Softmax Lab`).
- **Search Fallback (`core_agent/skills/search_service.py`):** Added `simplify_search_query`, stdlib XML `parse_rss_items`, and zero-key Bing Web RSS → Google News UK RSS fallback (`core_agent/tests/test_search_rss_fallback.py`).

