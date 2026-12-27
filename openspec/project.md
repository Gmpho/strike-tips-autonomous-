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
- Football: `core_agent/routes/football.py`, `core_agent/routes/football_agents.py`, `core_agent/skills/football/{sources,poisson,alerts,copy_agents,entitlements}.py`, `cloudflare_mcp_edge/src/football-za.ts`, `strike-tips-hud/src/components/football/*`, `strike-tips-hud/src/components/agents/*`, `strike-tips-hud/src/lib/{football-alerts,autonomous-multis,agent-feed}.ts`, `docs/FOOTBALL.md`
- Routes/security: `core_agent/routes/monitoring.py` (`GET /api/news`, `GET /api/telemetry`, `event:telemetry`), `core_agent/core/security.py` (`SAFE_PATHS`)
- HUD: `strike-tips-hud/src/engine/data-bridge.ts`, `strike-tips-hud/src/store/hud-store.ts` (`telemetry: []`), `strike-tips-hud/src/components/sidebar/TelemetryView.tsx`, `strike-tips-hud/src/components/RaceCard.tsx` (sub-row banner, sortable headers, Edge col, per-row ⚡)

## Workflow

Use `/opsx:explore` (read-only) → `/opsx:propose` (this file's context + change artifacts) → `/opsx:apply` (tasks.md) → `openspec archive --yes`

## Football Live Stack (Dec-2026, live)

**Football Live fixtures & market odds · standings/results · Dixon-Coles edge model · Autonomous Copy-Trading Bot etc.**

- **HUD (Paid Features, `isBetaEnabled('football')` UI gate only):**
  - `/football` (`FootballView.tsx`) — `Today`, `Value`, `Alerts`; live fixtures/market odds, best-edge spotlight, league/club search, system presets + KPI rollups (`st_football_presets_v1`), `LiveScoreTicker`, `ClubBadge`, `OddsButton`, `EventMarketsBoard`, `MatchCenterDrawer`, `BetSlipWidget`.
  - `/football-stats` (`FootballStatsView.tsx`) — Enhanced Stats (League Pulse, Live Matches, real ESPN standings, Half-Time Split/Discipline honest empty states until verified sources exist) + Live Football Alerts controls (Audio On/Off, Goal Audio, Odds Shift Audio, Browser & App Pop-ups, Test alert; `st_football_alerts_prefs_v1`).
  - `/autonomous-bots` alias `/autonomous` (`AutonomousBotsView.tsx`) — `CopyTradingFeed` + `AutonomousMultis` (Betway-ready text / HUD slip legs; **no automatic Betway bet placement**).
- **Backend (mounted):** `core_agent/routes/football.py` (`/api/football/*`, own auth: public reads, JWT+entitlement for evaluate/alerts, Paystack HMAC-SHA512 webhook fail-closed when `PAYSTACK_SECRET_KEY` unset). `football_agents.py` exposes `/api/football/agents/{feed,copy,run}` (run `x-api-key`-gated when configured; store read errors return HTTP 503).
- **Sources (`core_agent/skills/football/sources.py`):** Betway ZA feeds primary via Worker proxy `/api/fetch-football-feed?u=<base64url>` (`cloudflare_mcp_edge/src/football-za.ts`, D1 `football_za_cache`/`football_za_emop`, `azure:southafricanorth` placement, SELF-binding cron refresh, stale-D1 fallback). Betway Global odds fallback; ESPN standings/results/match-center/team-form/fixture fallback. Merge keeps bookmaker prices, honest `null` odds; no mock fixtures.
- **Model (`poisson.py`):** Dixon-Coles Poisson (defaults `league_avg 2.65`, `home_adv 1.18`, `rho -0.05`, `max_goals 8`), live remaining-time matrix. Edge tiers `>=10% STRONG_VALUE`, `>=5% VALUE`, `>=2% MARGINAL`. Half-Kelly `0.5` only when edge `>=5%`, hard cap `MAX_STAKE_PCT=0.05` (5% bankroll). Football cap is independent of horse-racing `BankrollGovernor`.
- **Alerts:** `src/lib/football-alerts.ts` + `useFootballAlerts.ts` seed baseline on first snapshot; detect live goal (score increase) and odds shift `>=0.05` across 1/X/2/O2.5/U2.5/BTTS Y/N; emit max one alert per snapshot (goal first). Goal tone reuses StrikeTips value-bet chime; odds-shift tone reuses StrikeTips alert chime (`engine/audio.ts`); AudioContext resumes on first interaction. Stats watcher polls 90s only when toggle enabled and tab visible.
- **Copy agents (`copy_agents.py`):** personas `value_sniper`, `goals_btts_quant`, `psl_local_edge`, `correlated_sgp`, `ht_sniper`; global 3–12% gate; quarter-Kelly 0.20–0.25 capped by persona stake (1–2.5%); 8% slate exposure cap; default 10,000 ZAR agent bankroll; auto-lock/auto-settle; ROI/CLV/win streak; JSON store (`FOOTBALL_AGENT_STORE_PATH`) + Supabase mirror (`supabase/schemas/football_agents.sql`).
- **Autonomous multis (`src/lib/autonomous-multis.ts`):** soccer 4–11 legs (one best OPEN gatekeeper leg per fixture), racing 4–8 legs (model edge >=3%), balanced splits, quarter-Kelly combined capped 2.5%; Betway-format ticket text / HUD slip; manual placement only.
- **Not claimed:** automatic Betway bet placement, SofaScore ingestion, SoccerShop catalog, verified half-time/referee data sources, Paystack real-key delivery verification.

