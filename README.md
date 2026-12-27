# 🏇 Strike Tips

**South African Horse Racing Intelligence System**

<img src="screenshots/hud-screenshot.png" width="100%" alt="Strike Tips Dashboard" />

A modular, AI-powered betting assistant that identifies value bets in South African horse racing using probability edge analysis and disciplined bankroll management.

**3-Layer Architecture:** Cloudflare edge (always-free) → Modal serverless backend → Cloudflare Pages frontend, with an OKF (On-Device Knowledge) bundle of 25 curated racing docs (SA tracks, UK/IE/international indexes, conditions, strategies).

![Python](https://img.shields.io/badge/Python-3.9+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Modal](https://img.shields.io/badge/Modal-Serverless-7C3AED)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![React](https://img.shields.io/badge/React_19-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-646CFF?logo=vite&logoColor=white)
![TailwindCSS](https://img.shields.io/badge/Tailwind-06B6D4?logo=tailwindcss&logoColor=white)
![License](https://img.shields.io/badge/License-AGPLv3-blue.svg)
![Status](https://img.shields.io/badge/Status-Production-green.svg)

![Cloudflare](https://img.shields.io/badge/Cloudflare-F38020?logo=cloudflare&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-16_tools-FF6B35)
![PWA](https://img.shields.io/badge/PWA-5A0FC8?logo=pwa&logoColor=white)
![TWA](https://img.shields.io/badge/TWA-3DDC84?logo=android&logoColor=black)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-DC382D?logo=redis&logoColor=white)
![Supabase](https://img.shields.io/badge/Supabase-3FCF8E?logo=supabase&logoColor=white)
![OKF](https://img.shields.io/badge/OKF-25_entries-8B5CF6)
![ChromaDB](https://img.shields.io/badge/ChromaDB-FF4B4B)
![Honcho](https://img.shields.io/badge/Honcho-Memory-8B5CF6)
![Playwright](https://img.shields.io/badge/Playwright-2EAD33?logo=playwright&logoColor=white)

![Bayesian](https://img.shields.io/badge/Bayesian-Learning-0EA5E9)
![Kelly_Criterion](https://img.shields.io/badge/Kelly_Criterion-HalfKelly-10B981)
![Monte_Carlo](https://img.shields.io/badge/Monte_Carlo-Simulations-F59E0B)
![DSI](https://img.shields.io/badge/DSI-Stress_Scaled-E63600)

![Groq](https://img.shields.io/badge/Groq-LPU-F55036)
![Gemini](https://img.shields.io/badge/Gemini-4285F4?logo=google&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-Local-000000)
![WebLLM](https://img.shields.io/badge/WebLLM-OnDevice-7C3AED)
![WebGPU](https://img.shields.io/badge/WebGPU-005A9C)
![Three.js](https://img.shields.io/badge/Three.js-000000?logo=threedotjs&logoColor=white)

---

## 🎯 What is Strike Tips?

Strike Tips is a "God Mode" betting intelligence system built on a modular architecture:

- **🏇 Race Analysis** - Identifies value bets using probability edge (not tips, *mathematical advantage*)
- **💰 Smart Bankroll Manager** - Enforces disciplined staking (max 5% per bet, daily loss limits)
- **🤖 AI Agents** - Model Pipeline with specialist models for fast responses
- **📱 Telegram Notifications** - Sends tips and updates directly to your phone
- **🔧 Self-Healing Parsers** - Adapts when racing websites change structure
- **⏰ Automated Scheduling** - Daily scans at your preferred time
- **🧠 Dual Memory System** - Combines ChromaDB for race intelligence RAG (local/cloud) and Honcho for user/agent memory with background reasoning, using local Ollama embeddings with Gemini fallback
- **🔄 Auto-Result Updates** - Automatically settles bets when races complete
- **🧠 Bayesian Learning Engine** - Beta-Binomial updating blends simulated dreams with real settled outcomes; `decay = e^{-0.15 × real_bets}` makes simulation influence fade with real-world data
- **🎲 Deterministic Dream Engine** - Physical adjustments (Going/Rain, Wind, Scratches) replace random shifts; persisted to ChromaDB with metadata tags
- **📊 Dream Stress Index (DSI)** - Scales Half-Kelly staking defensively: DSI < 20% → 1.0x, 20-50% → 0.75x, > 50% → 0.50x (Quarter-Kelly)
- **🌐 WebGPU Search Grounding** - Local browser models fetch live context (odds, runners, ChromaDB insights, DDG search) via `/api/agent/context` before inference
- **📱 Telegram `/dream` Command** - `/dream <track> race <num> - <scenario>` runs custom simulations and returns edge change reports directly to chat
- **📰 Racing News Feed** - Zero-cost live headlines from BBC Sport, The Guardian & Daily Mirror RSS — polled by the Swarm Researcher, streamed to the HUD over SSE with a lazy image proxy (no API keys)
- **🐝 Swarm Researcher (All-Region Form Insights)** - Backfills form commentary for every region Betway's Timeform doesn't cover (USA, Japan, South Africa, Australia, NZ, Hong Kong…): free deterministic field blurbs for all runners, web-grounded Groq summaries gated to aiSelections/movers/short-priced (max 6 calls/cycle), persisted to ChromaDB learning memory and surfaced in the HUD with region chips + reliability badges
- **🎙️ Swarm Podcast** - Autonomous daily multi-region racing podcast (SA + UK + USA, or UK + USA on SA dark days) plus manual episode generation from the HUD; multi-engine scripts (Gemini 3.8 Flash with 2.5 Flash fallback, Gemma 4, Groq), line-by-line studio TTS with automatic device-voice fallback, lookahead pre-buffering and a saved episode library
- **📄 PDF Picks** - Client-side A4 racecard PDF builder with on-screen KPI preview (NAP / Next Best / Best Exotic), full meeting overview and per-race runner tables, cached Computaform SA/UK + Winning Form enrichment, source-labelled evidence blocks, and download / Web Share export
- **🎯 Picks — Predictor League** - Google sign-in, one pick per race per punter, locks 5 minutes before the off, today's cards across SA / UK & Ireland / USA / Australia / Hong Kong / Japan, crowd strip ("What others picked"), season record and avatar picker
- **🏆 Leaderboard** - Public punter board with human and system boards kept separate, Record / Players / Meetings / Formula tabs, qualification (5 settled tips) and 7-day inactivity decay, rolling weekly strike-rate / points highlights, expandable tipster history, and a published scoring formula
- **🏁 Honest League Settlement** - Confirmed official cards from Raceform (SA) and Offtrackbetting fallback (UK/IE/HK/USA) settle picks without touching the bankroll ledger; partial/unprovable cards never guess a loss and expire honestly after 7 days ([docs](docs/LEAGUE_SETTLEMENT.md))
- **📡 Live Ops Telemetry** - Dedicated sidebar tab with engine status cards + live activity stream (Swarm Researcher, News RAG, Dreaming Engine, Governor DSI adjustments), fed by 10s hash-first polling + disk-backed cross-container mirror — SSE retired to stop 24/7 billed executions ([docs](docs/LIVE_OPS_TELEMETRY.md))
- **📊 RaceCard Table Upgrades** - Sortable columns, full-width collapsible insight banners, per-row model Edge column, one-click ⚡ per runner into AI chat, and a live Dream Stress Index chip on the race header
- **🔒 Security Hardening (2026-09-02)** - Cloudflare Worker fail-closed `isAuthorized` + `ALLOWED_ORIGINS` allowlist + `OPTIONS` preflight, Vercel middleware `100 req/min` rate limiting + `401` kill-switch protection, `BACKEND_API_KEY`/`STRIKE_TIPS_API_KEY` rotation ([docs](docs/RELEASE_2026_09_02_SECURITY_BETFAIR_MOBILE.md))
- **📊 Betfair Enriched Form (All Regions)** - 12 fields per runner (`gear`, `daysSinceRun`, `official_rating`, `pedigree` via `SIRE x DAM`, `owner`, `trainer`, `age`, `weight`, `form`, `jockey_claim`, `runner_comments`, `verdict`) across RSA/AUS/USA/GB/IRE/FRA/NZL (`_COUNTRY_FILTER=None`, case-insensitive `WEARING`/`DAYS_SINCE_LAST_RUN`, `marketId`/`id` fix; 169 events for TOMORROW vs 0 before)
- **💬 Markdown AI Chat** - Assistant messages render full markdown (headings, tables via GFM, code) theme-mapped for dark/light; user bubbles stay plain
- **🔭 Observability** - Correlation IDs per scan/settle/chat flow (trailing token on Telegram messages), JSON logs on Modal, honest log levels ([docs](docs/OBSERVABILITY.md))
- **⚽ Football Intelligence** - Football Live fixtures & market odds · standings/results · Dixon-Coles edge model · Enhanced Stats · live alert chimes · Autonomous Copy-Trading Bots and Betway-ready Autonomous Multis ([docs](docs/FOOTBALL.md))
- **🔔 Live Football Alerts** - The same StrikeTips notification chime for live goals and odds shifts, with per-type toggles, browser/app notifications, a test alert, and audio unlock on first interaction
---

## 🏛️ Architecture

## 3-Layer Architecture (v2.3)

```
                    ┌─────────────────────────────────────┐
                    │  CLOUDFLARE PAGES HUD (Frontend)     │
                    │  https://strike-tips-hud.pages.dev  │
                    │                                     │
                    │  Vite + React 19 + Three.js         │
                    │  Keyless reads direct → origins      │
                    └──────────────┬──────────────────────┘
                                   │
                    ┌──────────────┴──────────────────────┐
                    │        PAGES FUNCTIONS PROXY        │
                    │  Cloudflare paths → CF Worker        │
                    │  All other paths → Modal             │
                    └──────┬──────────────────────┬────────┘
                           │                      │
              ┌────────────▼────────┐    ┌────────▼───────────────────┐
              │  CLOUDFLARE EDGE    │    │  MODAL BACKEND             │
              │  (Always Free)      │    │  (Serverless, ~$30/mo)     │
              │                     │    │                            │
               │  ● 16 MCP tools     │    │  ● FastAPI (serve-api)     │
               │  ● 13 REST endpoints│    │  ● Telegram bot            │
               │  ● OKF knowledge    │    │  ● AI analysis (multi)     │
               │  ● D1 database      │    │  ● Dream engine (Bayesian) │
               │  ● D1 ZA football   │    │  ● DSI Kelly scaling       │
               │  ● KV odds cache    │    │  ● Football Dixon-Coles    │
               │  ● Web search tool  │    │    + Copy Agents + Alerts  │
               │                     │    │  ● ChromaDB memory         │
               │                     │    │  ● League + Podcast        │
               │                     │    │  ● Odds processing         │
               │                     │    │  ● Context API/WebGPU      │
               └─────────────────────┘    └────────────────────────────┘
```

---

---

## ☁️ Cloudflare Edge Layer

The Cloudflare Worker (`cloudflare_mcp_edge/`) handles all compute-light operations at zero cost:

### OKF Knowledge Bundle
25 curated racing knowledge files compiled to TypeScript at build time:

| Category | Files | Contents |
|----------|-------|----------|
| **Tracks (SA)** | 8 files | Kenilworth, Durbanville, Fairview, Turffontein, Vaal, Scottsville, Greyville + tracks index — config, draw bias, punter rules |
| **Conditions** | 1 file | Going & track conditions explained |
| **Strategies** | 5 files | Value betting, Kelly Criterion + exotics pools, construction doctrine, Friday-night case study |
| **International** | 10 files | UK tracks (Newcastle, Nottingham, Salisbury, Southwell, Wolverhampton + index), Irish tracks (Bellewstown, Clonmel + index), international regions index |
| **Index** | 1 file | Bundle root |

Search ranks by keyword match (10x title/tags, 5x body, + per-occurrence).

### MCP Tools (16 total)

| Category | Tools |
|----------|-------|
| **Original** (11) | probability edge, Kelly staking, circuit breakers, Bayesian calibration, keyword scan, race evaluation, card verification, HTML patch, form search, dream sim, odds fetch |
| **OKF** (4) | search, list, get by path, get track by name |
| **Web** (1) | web search (requires `SEARCH_API_KEY` secret) |

### REST Endpoints (13)
`/api/health`, `/api/edge`, `/api/kelly`, `/api/circuit`, `/api/bayesian`, `/api/keywords`, `/api/evaluate`, `/api/verify-card`, `/api/patch-html`, `/api/racing/form`, `/api/racing/odds`, `/api/knowledge`, `/api/knowledge/search`, `/api/knowledge/tracks`

### Data Layer
- **D1 Database**: 244 form insights, parameterized queries, plus `football_za_cache` / `football_za_emop` for the live Betway ZA football mirror (placed `azure:southafricanorth` refresh)
- **KV Cache**: Live odds pushed by Docker odds-monitor (TTL 300s)
- **Ingestion**: `POST /api/ingest-snapshot` for odds, `POST /api/ingest-insight` for form
- **Football proxy**: `GET /api/fetch-football-feed?u=<base64url>` (host-allowlisted Betway Africa ZA feeds → D1 cache → stale fallback)

See [`docs/CLOUDFLARE_MCP_EDGE.md`](docs/CLOUDFLARE_MCP_EDGE.md) for full details.

---

## 📰 Racing News Pipeline

Zero-cost, key-free news pipeline powering the HUD **News** sidebar (`/news`):

```
RSS Feeds (BBC Sport / Guardian / Mirror)
        │  poll_news() — every 10 min (Swarm Researcher background loop,
        │  started by AdaptiveOddsMonitor; no LLM calls on the news path)
        ▼
data/news_latest.json  (deduped, capped, atomic tmp+rename writes)
        │
        ├─► GET /api/news            → { items: [...], count }   (REST, initial hydration)
        ├─► GET /api/monitoring/stream → SSE event: news          (live updates on change)
        └─► GET /api/news/images?url= → lazy image proxy          (allow-listed CDN hosts,
                                       fetched on first view, cached to disk 7 days)
```

**Frontend flow:** `DataBridge` is the single source of truth — it hydrates the store via REST on startup, then keeps it fresh from the SSE `news` event. `NewsView` renders from the store only (no duplicate fetching). Summaries are HTML-stripped client-side (Guardian embeds markup).

Both `/api/news`, `/api/news/images` and the SSE stream are in `SAFE_PATHS` (no API key) since `EventSource` cannot send custom headers.

---

## 📡 Live Ops — Engine Telemetry

Dedicated sidebar tab (`/telemetry`, 📡 next to News) streaming real-time background-engine activity:

```
emit(engine, message) from Swarm Researcher / News poller / Dream heartbeat / Governor
        │  core_agent/core/telemetry.py — in-memory ring buffer (100 events)
        │  + best-effort Redis fanout on agent:telemetry
        ▼
GET /api/monitoring/stream → SSE event: telemetry   (legacy, kept for rollback; retired Sep-2026 — see note above)
GET /api/telemetry         → REST hydration         (newest-first, max 30)
        ▼
DataBridge → hudStore.telemetry → Live Ops tab
```

The tab shows one **status card per engine** (Active/Idle + relative time + latest message) for the four engines — Swarm Researcher, News RAG, Dreaming Engine, Governor — plus a chronological activity stream. The Governor's DSI adjustments are also persisted per track:race (`data/dsi_cache.json`) and stamped onto snapshot events, rendering a stress chip (🟢 <20% / 🟠 20–50% / 🔴 >50%) on RaceCards. Full details: [`docs/LIVE_OPS_TELEMETRY.md`](docs/LIVE_OPS_TELEMETRY.md).

---

## 🔌 Backend Routing (Modal primary · optional self-hosted fallback)

The HUD keeps **Modal as the primary backend** at all times, with an optional
opt-in fallback for developers who want extra resilience (e.g. Cloud Run):

- **`middleware.ts`** — Modal is first and wins whenever healthy. A fixed set of
  read/MCP endpoints goes to the always-on **Cloudflare Worker**; everything else
  goes to Modal. Each backend is validated with a real `/api/system/health`
  probe (a suspended Modal answers 404 fast — that's *not* healthy). An explicit
  `BACKEND_FALLBACK_ORIGIN` env var (never hard-coded) adds a fallback origin.
- **`data-bridge.ts`** — SSE probes origins in order (dev same-origin → Modal →
  optional `VITE_SSE_FALLBACK_ORIGIN`) with a 60s negative cache on dark origins.
- No Cloudflare **quick-tunnel** is used in the active path. Cloud Run remains an
  **optional** companion — deploy script ready in `deploy-cloud-run.sh`.

⚠️ During a failover window, bet history/analytics shown come from the fallback's
data copy — the canonical Modal Volume (`strike-tips-data`) and ChromaDB Cloud
persist untouched and return automatically when Modal does. Full details (with
placeholders, no hardcoded URLs): [`docs/FAILOVER_BRIDGE.md`](docs/FAILOVER_BRIDGE.md).

---

## 🐝 Swarm Researcher — Form Insights for Every Region

Betway only publishes Timeform prose (`timeForm`) + star ratings for **UK/Ireland** cards — USA, Japan, South Africa, Australia, NZ and Hong Kong runners arrive with empty commentary. The Swarm Researcher (`core_agent/skills/swarm_researcher.py`) fills that gap for **all regions**, on a strict no-waste budget:

```
AdaptiveOddsMonitor (every 10 min, alongside heartbeat)
        │
        ├─ Pass A: backfill_form_insights()
        │    1. Chroma freshness gate  — skip horses with today's insight already stored
        │    2. Field blurb (FREE)     — deterministic facts from live runner fields:
        │                               form string, draw, age/weight, jockey, trainer, odds
        │    3. Web grounding (GATED)  — ONLY aiSelections + movers + odds ≤ 6.0:
        │                               search_racing_data() → Groq factual summary
        │                               (max 6 Groq calls/cycle, cached by horse+date)
        │    ▼
        │    data/swarm_insights.json (per-outcomeId) + ChromaDB form_insights
        │    metadata {type:"racing_insight", region, source:"field_only"|"web", ts}
        │    + curated_memory.append_agent_note()
        │
        └─ Pass B: poll_news()  → see News Pipeline above

Snapshot enrichment (inline, every monitor cycle):
enrich_snapshot_with_insights(state) injects per-runner
region / swarmInsight / insightSource before set_snapshot → SSE push
```

**Region detection:** derived from the Betway display prefix (`"USA: Saratoga"`, `"South Africa: Turffontein"`) with course-keyword fallbacks — covers USA, Japan, South Africa, UK/IRE, Australia, New Zealand, France, Hong Kong, UAE.

**HUD surfaces:**
- **RaceCard** — region chip + expandable insight (🔥 Timeform for UK/IRE, 🌐 Swarm for everywhere else)
- **Market Movers** — insight strip + reliability badge (✅ Verified = web-grounded, ⚠️ Baseline = field-only)
- **Predictor** — LiveMarketStrip shows region + swarm insight in the detail modal and expanded cards

---

## 🎙️ Swarm Podcast

The **Swarm Podcast** sidebar tab (`SwarmPodcastView.tsx`) is an autonomous, multi-engine racing roundtable:

- **Daily autonomous episode** — Modal's scheduled scans (`daily_scan` 05:00 SAST and `value_scan` 09:30 SAST) call `generate_daily_autonomous_podcast()`, which builds a slate from the live snapshot for **SA + UK + USA** (falling back to **UK + USA** on SA dark days, with up to two feature races per region). Generation is idempotent per day (UTC date).
- **Manual generation** — pick a live race in the HUD and generate an episode from its runners, odds, edges, form, draw, gear and DSI context. Engine options:
  - **Gemini 3.8 Flash** (`gemini-3.8-flash`, default) with `gemini-2.5-flash` as the safety fallback,
  - **Gemma 4** (`gemma-4-31b-it`),
  - **Groq** (`openai/gpt-oss-120b`).
  The Pages Function `/api/podcast/generate` runs the requested engine and falls back through the live provider chain.
- **Cast & dialogue** — four persona speakers (`host`, `analyst`, `stats`, `scout`) with names, titles, avatars and voices (`Kore`, `Charon`, `Zephyr`, `Puck`, `Fenrir`), producing a 6–8 turn JSON script with title, headline, summary bullets and dialogue.
- **Voice playback** — `/api/podcast/synthesize-line` (Pages Function) synthesizes each line to WAV using Gemini `gemini-3.1-flash-tts-preview` with Groq Orpheus fallback and a rate/quota circuit breaker. The player prefetches lines N+1/N+2, caches Blob URLs, and automatically falls back to the device's speech voice if studio TTS is unavailable.
- **Saved episode library** — autonomous and manual episodes persist to `podcasts.json` on the Modal volume (newest 30 kept), served through `/api/podcast/episodes` with a local-storage cache fallback.
- **Modal routes** (`core_agent/routes/podcast.py`): `GET /api/podcast/episodes`, `GET /api/podcast/context`, `POST /api/podcast/episodes`, `POST /api/podcast/generate`, `POST /api/podcast/autonomous/run`.
- **Key files:** `core_agent/services/podcast_service.py`, `core_agent/routes/podcast.py`, `strike-tips-hud/functions/api/podcast/[[route]].ts`, `strike-tips-hud/src/components/SwarmPodcastView.tsx`.

---

## 📄 PDF Picks

The **PDF Picks** sidebar tab (`src/components/pdf-picks/PdfPicksView.tsx`) builds a print-ready A4 racecard PDF per meeting in the browser (jsPDF + jspdf-autotable, loaded on demand):

- **Beta-gated UI** — controlled by the `pdfPicks` flag in `src/lib/beta.ts` (`VITE_BETA_PDF_PICKS`, legacy `VITE_BETA_CLOSER_BOX`; default on). Override per link with `?beta=1` / `?beta=0`; the locked veil is shown when the flag is off. There is no entitlement check in the flag itself — paid access is server-side.
- **Meeting selector** — lists today's meetings from the HUD snapshot. Selecting one previews NAP / Next Best / Best Exotic KPIs and lets you **Download** or **Share** (Web Share sheet with download fallback), with a racecard filename helper.
- **PDF contents** — dark full-width banner (meeting, race day, going, edition), rounded KPI card, colour-headed overview table (one row per race), repeated-head detail tables with runners per race, a Form Notes block carrying published commentary verbatim, an evidence block naming the source of every printed figure, and "Page X of Y" footers.
- **Data endpoints:**
  - `/api/racing/pdf-enrichment?track=<track>&race_day=YYYY-MM-DD` — cached Computaform SA/UK enrichment plus cached Winning Form sections (`magic_tips`, `money_horses`, `whos_hot`, `wf_predicts`, `jt_combos`) when present. Cache-only for Winning Form; never fetched live from the HUD request.
  - `/api/racing/exotics` — latest exotic plays from `exotics_latest.json`.
- **Honesty rules baked into the renderer:** null values print `—` (never a guess), undecodable form codes print exactly as published, insight text names its real source, no bookmaker name appears, and confidence is only the model's own edge/probability.
- **Key files:** `strike-tips-hud/src/components/pdf-picks/PdfPicksView.tsx`, `src/utils/racecardPdf.ts`, `src/utils/racecardData.ts`, `src/utils/racecardFilename.ts`, `src/utils/racecardPdf.test.ts`, `core_agent/routes/racing.py`.

---

## 🎯 Picks — Predictor League

The **Picks** sidebar tab (`src/components/league/PicksView.tsx`) lets signed-in punters compete on race picks — points only, never money, stakes or bankroll state.

- **Sign-in required** — Google/Supabase session (`Authorization: Bearer <access_token>`). The page only shows the signed-in user's own picks; switching accounts clears the previous data before loading.
- **One pick per race** — submit a runner from today's card. The backend rejects a second pick for the same race (`409 already-picked`) and enforces the lock (the UI also counts down to lock time).
- **Lock at 5 minutes before the off** — `lockAt = off_iso − 5 min`; `POST /api/league/picks` rejects submissions at or after that time with `409 locked`.
- **Regions** — SA, UK & Ireland, USA, Australia, Hong Kong, Japan, plus All regions. The card is fetched for the selected region.
- **Runner detail** — real form commentary only (`timeForm`; Swarm blurbs are never shown as form), odds, draw, age, weight, days since run, rating, claim, gear.
- **Crowd strip** — "What others picked" shows public picks per race, clearly separated from your own picks.
- **Season summary & avatar** — tips, settled, pending, wins, places, points, strike rate, qualification progress (`needed` more settled tips), and an avatar picker (Google avatar, preset emoji/gradient or initials).
- **Endpoints:** `GET /api/league/races`, `POST /api/league/picks`, `GET /api/league/me`, `POST /api/league/me/avatar`.
- **Storage:** user picks are appended to `data/league_picks.jsonl` on the Modal volume with write verification and atomic volume commit (a stale container view cannot silently drop a submitted pick).
- **Key files:** `strike-tips-hud/src/components/league/PicksView.tsx`, `core_agent/routes/league.py`, `core_agent/skills/league/regions.py`.

---

## 🏆 Leaderboard

The **Leaderboard** sidebar tab (`src/components/league/LeaderboardView.tsx`) is a public board fed by `/api/league/board` and `/api/league/formula`:

- **Two separate boards** — the **Human board** (`scope=all`, default) ranks real punters only. System cohorts and the machine account live on the **System board** (`scope=system` / `region` / `tier` / `track`), never mixed into the punter ranking. System rows carry a ledger caveat (`system_record`).
- **Tabs** — **Record** (ranked board with region/tier/track cohort filters), **Players** (every punter row, ranked punters first and unranked active players visible), **Meetings** (today's cards grouped by meeting), **Formula** (published scoring rules and worked examples).
- **Qualification & decay** — a punter needs **5 settled tips** (`MIN_TIPS_TO_QUALIFY = 5`) to be ranked; no settled tip in the last **7 days** (`DECAY_DAYS = 7`) decays them off the ranked board. Inactive and unranked rows are shown with explicit labels rather than hidden.
- **Highlights** — weekly strike-rate gauge and weekly points cards (rolling 7-day window, not a Monday reset), medal ranks for the top 3, and per-player expansion that fetches pick history from `/api/league/tipster/{slug}` and renders `PicksHistoryTable`.
- **Scoring (published at `/api/league/formula`):**
  - Top 4 finishers score: 1st = field size + SP bonus, 2nd = half the field, 3rd = a quarter of the field, 4th = an eighth; 5th or worse = 0 but still settled.
  - Winner SP bonus = `min(40, round(6 × (SP − 1)))`.
  - Form rating = `50 × (your avg points per tip / site avg)`, clamped 0–100; Value index = `100 × (your avg winning SP / site avg winning SP)`; Strike rate = wins / settled.
  - 30-day form window; points only — no money or bankroll effect.
- **Regions** — All regions, South Africa, UK & Ireland, USA, Australia, Hong Kong, Japan, Canada, France, Other.
- **Endpoints:** `GET /api/league/board`, `GET /api/league/tipster/{slug}`, `GET /api/league/formula`, `GET /api/league/me`.
- **Key files:** `strike-tips-hud/src/components/league/LeaderboardView.tsx`, `core_agent/routes/league.py`, `core_agent/skills/league/{scoring,rollups}.py`.

---

## 🏁 League Settlement & Offtrackbetting Fallback

League picks settle only from **confirmed official cards** — never from guesses:

```
Pending pick → backfill official cards → confirmed_results.jsonl → settle / expire
                  ├─ SA meetings: Raceform
                  ├─ UK/IE/HK/USA: Offtrackbetting fallback
                  └─ Operator: POST /api/league/ingest-results
```

- **Evidence precedence:** dated `confirmed_results.jsonl` cards (Raceform / Offtrackbetting / operator) win; ATR cards are usable only when they prove the top 4; `settled_winners.jsonl` can confirm a win but can never prove a loss.
- **Settlement rules:** top 4 score; a card that cannot prove 1st–4th leaves the pick pending; non-runners void; unprovable picks (missing or partial card) expire as `expired` after **7 days** (`PICK_EXPIRY_DAYS = 7`). Race identity is resolved by off-time and numbered-card agreement; if a stored off time collides with another race (e.g. Wolverhampton R5–R9 repeating R1–R5), the numbered card that names the picked horse is trusted.
- **Scheduled backfill:** Modal's `run_odds_monitor` cron (every 5 minutes) piggybacks a 14-day lookback backfill (2 meetings per cycle, pending meetings only) and then settles open picks, committing the volume on change.
- **OTB caveat (Dec-2026):** the Offtrackbetting parser fixes are deployed and OTB cards fetched from the host work, but **Modal egress receives HTTP 403** from `json.offtrackbetting.com` and the results index (and the live API returns `{}` for past dates). Recovery was completed via host fetch + operator ingest (current production: 0 pending). Future automatic OTB fetching from Modal needs an alternate results source or an accepted-egress proxy (e.g. Cloudflare Worker).
- **Operator tools:** `POST /api/league/ingest-results` (machine `X-API-KEY`), `python -m core_agent.skills.league.ingest_card`, and `python -m core_agent.skills.league.results_feed --backfill --days 14`.
- **Full reference:** [`docs/LEAGUE_SETTLEMENT.md`](docs/LEAGUE_SETTLEMENT.md).

---

## ⚽ Football Intelligence (Live)

> **Football Live fixtures & market odds · standings/results · Dixon-Coles edge model · Autonomous Copy-Trading Bot etc.**

Live under **Paid Features** (`isBetaEnabled('football')`, default on; UI gate only — paid API routes enforce server-side Supabase JWT + `premium_entitlements`). Full reference: [`docs/FOOTBALL.md`](docs/FOOTBALL.md).

### Surfaces

| Route | View | Contents |
|---|---|---|
| `/football` | `FootballView.tsx` | **Today**, **Value**, **Alerts** tabs: live fixtures + market odds, best-edge spotlight, league/club search, system filter presets + KPI rollups, live score ticker, Match Center drawer, full Event Markets board, floating Bet Slip & calculators, **Enhanced Stats** button |
| `/football-stats` | `FootballStatsView.tsx` | **Enhanced Stats**: League Pulse, Live Matches, real ESPN standings, Half-Time Split, Discipline & Referees, and the **Live Football Alerts** panel |
| `/autonomous-bots` (alias `/autonomous`) | `AutonomousBotsView.tsx` | **Autonomous Copy-Trading Bots** (5 personas) + **Autonomous Multis — Betway Ready** |

### Live data (real, no mock)

- **Betway ZA public feeds (primary fixtures + odds)** via the Cloudflare Worker `/api/fetch-football-feed?u=<base64url>` proxy, placed in `azure:southafricanorth` (JNB). D1 caches six ZA league feeds (`football_za_cache`) and EMOP price rows (`football_za_emop`); an hourly cron + stale on-demand refresh runs through the `SELF` service binding.
- **Betway Global** `/gb/api/sports/content/*` fallback (real prices) and **ESPN public APIs** for standings, results, Match Center stats/timeline/lineups, team form/streaks/H2H, and fixture fallback. ESPN never supplies odds — unpriced rows keep honest `null` and render `—`.
- **Leagues:** PSL (Premiership), EPL, UCL, La Liga, Serie A, Bundesliga. Fixtures merge by normalized team aliases + kickoff within 6h; overlapping rows keep bookmaker prices. No `sampleData` fixtures are used for live data and no mock fixtures are fabricated.
- **Resilience:** last-saved fixtures/results/standings render from `localStorage` with an explicit offline banner; WAF-blocked upstream calls fall back across sources and serve stale D1 rather than blanking.

### Dixon-Coles model + Kelly on soccer

- Pure-Python Dixon-Coles Poisson score matrix (`DEFAULT_MAX_GOALS = 8`, `league_avg = 2.65`, `home_adv = 1.18`, low-score `rho` adjustment) normalized to `1.0`; live remaining-time matrices support in-play edges.
- Edge tiers: `>=10%` `STRONG_VALUE`, `>=5%` `VALUE`, `>=2%` `MARGINAL`, else `NO_EDGE`.
- **Half-Kelly** (`0.5`) is recommended **only** when edge `>= 5%`, and the stake is hard-capped at **5% of bankroll** (`MAX_STAKE_PCT = 0.05`). Below 5% edge → `0.0`. Football enforces this independently of the horse-racing governor.

### Enhanced Stats (`/football-stats`)

- **League Pulse** KPI summary, **Live Matches**, and real **ESPN standings** with sortable numeric columns (`#`, `P`, `W`, `D`, `L`, `GF`, `GA`, `GD`, `Pts`).
- **Half-Time Split** and **Discipline & Referees** remain honest empty states until a verified real data source is connected.
- **Match Center** (`MatchCenterDrawer.tsx` + `TacticalLineupPitch.tsx`): Tracker (possession, goal-scorer timeline with `open_play`/`penalty`/`own_goal` + assists, momentum), Stats (live metrics, average goals per period `15'–90'`, corners/SOT), Lineups (tactical SVG pitch with ratings, cards, sub-off badges, substitutions log, starting XI ratings), and Head-to-Head.

### Live Football Alerts — same StrikeTips chime

- Browser-side watchers (`useFootballLiveAlertWatcher`, `useFootballStatsAlertWatcher`) seed a baseline on first snapshot to avoid false alerts, then detect **live goals** (score increase) and **odds shifts** (`>= 0.05` across `1`, `X`, `2`, `O2.5`, `U2.5`, `BTTS Y/N`). Each snapshot emits at most one alert: first goal, else first odds shift. The stats watcher polls every 90s only while an alert toggle is on and the tab is visible.
- **Audio** (`strike-tips-hud/src/engine/audio.ts`): `playFootballGoalTone` reuses the StrikeTips value-bet chime; `playFootballOddsShiftTone` reuses the StrikeTips alert chime. AudioContext auto-resumes on first click/touch when sound or football alerts are enabled (audio unlock).
- **Controls** (`FootballStatsView`): **Audio On/Off** shortcut, **Goal Audio**, **Odds Shift Audio**, **Browser & App Pop-ups** (permission-gated), and a **Test alert** button. Preferences persist in `st_football_alerts_prefs_v1`. No extra football polling happens when all toggles are off.

### Autonomous Copy-Trading Bots + Multis

- **5 personas** (`core_agent/skills/football/copy_agents.py`): `value_sniper`, `goals_btts_quant`, `psl_local_edge`, `correlated_sgp`, `ht_sniper`. Global gatekeeper edge 3–12% with per-persona edges, odds bands, league/market filters, and minimum sample sizes. Each slip uses fractional Kelly (`0.20–0.25` × Kelly, capped at persona max stake 1–2.5%); per-persona open exposure is scaled to an **8% slate cap**. Default agent bankroll 10,000 ZAR. Slips auto-lock at kickoff and auto-settle from results, updating ROI/CLV/win streak.
- **Endpoints:** `GET /api/football/agents/feed` (runs a sweep when stale `>=300s`, auto-locks reached slips), `POST /api/football/agents/copy` (bankroll-scaled stake; stores `user_copied_slips` for signed-in users), `POST /api/football/agents/run` (`x-api-key` gated when `STRIKE_TIPS_API_KEY` is set). Store read failures return HTTP `503` with an honest retry message rather than blanking the HUD.
- **Persistence:** local JSON (`data/football_agent_slips.json`, override `FOOTBALL_AGENT_STORE_PATH`) + Supabase mirror (`supabase/schemas/football_agents.sql`).
- **Autonomous Multis** (`src/lib/autonomous-multis.ts`): soccer 4–11 legs (one best leg per OPEN gatekeeper fixture), racing 4–8 legs (model edge `>= 3%`), balanced splits (e.g. 10 → 5+5), quarter-Kelly combined capped at 2.5%. Copies **Betway-format ticket text** or writes legs into the HUD Bet Slip; racing legs are copy-text only. **Manual Betway placement — no automatic bet placement.**

### Football backend API

- Public reads: `GET /api/football/fixtures` (`source=live|db`, `include_prices`), `/results`, `/standings`, `/match-center`, `/event-markets`, `/team-form`, `/free-pick`, `/entitlement`.
- Paid (Supabase Bearer JWT + active `football`/`pro_bundle` entitlement): `POST /api/football/evaluate`, `POST /api/football/alerts/check`. Paystack: `POST /api/football/webhooks/paystack` (HMAC-SHA512, `503` if `PAYSTACK_SECRET_KEY` unset, `401` on bad signature). Fail-closed entitlements (`402` on missing/expired/DB error).
- `core_agent/routes/football.py` is mounted in `core_agent/api_pkg/__init__.py`; `/api/football/*` is allowlisted in `core_agent/core/security.py` because routes enforce their own auth.

---

## 🚀 Quick Start

### Option A: Deploy Cloudflare Worker + Pages HUD (Cloud-Native)

```bash
# 1. Deploy Cloudflare Worker (always-free edge)
cd cloudflare_mcp_edge
node scripts/build-knowledge.js
npm run deploy

# 2. Deploy Pages HUD (frontend)
cd ../strike-tips-hud
npm run build
npx wrangler pages deploy dist --project-name strike-tips-hud

# 3. Visit https://strike-tips-hud.pages.dev
```

### Option B: Docker (Local Development)

```bash
# 1. Clone the repository
git clone https://github.com/Gmpho/strike-tips-autonomous-.git
cd strike-tips-autonomous-

# 2. Start all containers (strike-bot, ollama, odds-monitor)
docker compose up -d

# 3. Check status
docker ps

# 4. View logs
docker logs -f strike-bot

# 5. API available at http://localhost:8000
#    Swagger docs at http://localhost:8000/docs
```

**What's started:**
- `strike-bot`: FastAPI on port 8000
- `ollama`: Local LLM on port 11434
- `odds-monitor`: Playwright scraper

## 🔌 Betting API Endpoint Map (Canonical)

Use explicit betting endpoints to avoid route drift between backend and frontend.

| Purpose | Method | Endpoint |
|---------|--------|----------|
| Betting route index (lightweight discovery) | `GET` | `/api/betting/` |
| Full bet history | `GET` | `/api/betting/history` |
| Open bets only | `GET` | `/api/betting/open` |
| Betting statistics | `GET` | `/api/betting/stats` |
| Account summary / bankroll state | `GET` | `/api/betting/account-summary` |
| Place bet | `POST` | `/api/betting/place` |
| Settle bet | `POST` | `/api/betting/settle` |

Notes:
- Do **not** depend on implicit root-list behavior for history.
- Frontend should call explicit endpoints such as `/api/betting/history` and `/api/betting/account-summary`.

---

### Option C: Deploy on Modal (Serverless)

```bash
# 1. Install Modal
pip install modal
modal setup

# 2. Deploy main API app (from repo root)
modal deploy -m core_agent.core.modal_app

# 3. Done! Scheduled scans run at 05:00 and 09:30 SAST;
#    the odds monitor + league settlement piggyback run every 5 min.
```

**Volume:** `strike-tips-data` → `/app/data` (plus `strike-tips-browser` for the ATR browser profile).
**Cost:** ~$0.60/month (well within Modal's free $30 credit)

See [docs/MODAL_README.md](docs/MODAL_README.md) and [docs/cloud-deploy.md](docs/cloud-deploy.md) for details.

---

### Option D: Manual Setup (Development)

```bash
# 1. Clone the repository
git clone https://github.com/Gmpho/strike-tips-autonomous-.git
cd strike-tips-autonomous-

# 2. Start Backend (from repo root)
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn core_agent.api_pkg:app --host 0.0.0.0 --port 8000

# 3. Start Frontend (New terminal)
cd strike-tips-hud
npm install
npm run dev
```

### 2. Configuration

```bash
# Copy environment template
cp .env.example .env

# Edit .env with your settings
nano .env
```

**Required:**
- `TELEGRAM_BOT_TOKEN` - Get from [@BotFather](https://t.me/botfather)
- `TELEGRAM_CHAT_ID` - Get from [@userinfobot](https://t.me/userinfobot)

### 3. Test Connection

```bash
# From repo root — one-shot scan
python3 -m core_agent.core.strike_tips scan
```

### 4. Run Immediate Scan

```bash
python3 -m core_agent.core.strike_tips scan
```

### 5. Scheduled Scans

```bash
# Production schedules run on Modal (Africa/Johannesburg):
#   daily_scan 05:00, value_scan 09:30, usa_scan 18:15 & 00:15,
#   run_odds_monitor every 5 min (odds + league backfill/settlement)
modal deploy -m core_agent.core.modal_app
```

---

## 📊 How Value Betting Works

### The Mathematics

```
Implied Probability = 1 / Decimal Odds
Edge = Your Estimated Probability - Implied Probability

If Edge > 5% → VALUE BET
```

### Example

| Horse | Market Odds | Implied Prob | Your Estimate | Edge | Action |
|-------|-------------|--------------|---------------|------|--------|
| Horse A | 5.0 | 20% | 32% | +12% | ✅ VALUE |
| Horse B | 3.0 | 33% | 30% | -3% | ❌ NO BET |
| Horse C | 8.0 | 12.5% | 25% | +12.5% | ✅ VALUE |

### Kelly Criterion Staking

```
Full Kelly = (bp - q) / b
where: b = odds - 1, p = your probability, q = 1 - p

Strike Tips uses Half-Kelly (0.5x) for safety
Capped at 5% of bankroll per bet
```

---

## 🏇 South African Tracks Supported

| Track | Location | Racing Days |
|-------|----------|-------------|
| **Turffontein** | Johannesburg | Saturday |
| **Kenilworth** | Cape Town | Wednesday, Saturday |
| **Vaal** | Vereeniging | Tuesday, Thursday |
| **Greyville** | Durban | Friday, Sunday |
| **Fairview** | Port Elizabeth | Monday, Friday |
| **Flamingo Park** | Kimberley | Thursday, Saturday |
| **Scottburgh** | KZN | Occasional |

---

## 💰 Bankroll Discipline Rules

### Hard Limits (Non-Negotiable)

```python
MAX_BET_PERCENT = 5.0        # Never bet more than 5% on single race
DAILY_LOSS_LIMIT = 20.0      # Stop after 20% daily loss
MAX_DRAWDOWN = 50.0          # Stop if down 50% from peak
KELLY_FRACTION = 0.5         # Use Half-Kelly (conservative)
```

### 🧠 Dream Stress Index (DSI) Kelly Sizing Scale Down

To protect the bankroll from adverse track/weather scenarios, Strike Tips runs Monte Carlo simulations (dreams) in the background. Before placing any real bet, the Bankroll Governor queries ChromaDB for all simulated dreams today for that specific track and distance to calculate the **Dream Stress Index (DSI)**:

$$\text{DSI} = \frac{\text{Simulations where horse failed to maintain edge}}{\text{Total simulations}}$$

Based on the DSI, the Half-Kelly stake is scaled down defensively:
- **DSI < 20%** (Stable Edge): **1.0x** allocation.
- **20% <= DSI <= 50%** (Moderate Risk): **0.75x** allocation.
- **DSI > 50%** (High Volatility / Adverse Conditions): **0.50x** allocation (Quarter-Kelly).

### Example Bankroll Management

Starting Bankroll: **R1,000**

| Scenario | Calculation | Stake |
|----------|-------------|-------|
| Strong edge (15%+) | 7% of R1,000 | R70 (capped to R50) |
| Value edge (5-15%) | 5% of R1,000 | R50 |
| Marginal edge (3-5%) | 3% of R1,000 | R30 |

---

## 🛠️ CLI Commands

### Main Commands

```bash
# Run from repo root
# Daily scan of all tracks
python3 -m core_agent.core.strike_tips scan

# Analyze specific track
python3 -m core_agent.core.strike_tips track --track turffontein

# Place a bet manually
python3 -m core_agent.core.strike_tips bet \
    --track turffontein \
    --race 1 \
    --horse "Horse Name" \
    --odds 5.0 \
    --edge 12.5

# Settle a bet
python3 -m core_agent.core.strike_tips settle --bet-id <bet_id> --won

# Check bankroll status
python3 -m core_agent.core.strike_tips status

# Generate daily report
python3 -m core_agent.core.strike_tips report
```

### Automated Schedules

Production scans run as Modal crons (`daily_scan` 05:00, `value_scan` 09:30,
`usa_scan` 18:15 & 00:15 SAST, `run_odds_monitor` every 5 min including league
backfill/settlement). See [`docs/cloud-deploy.md`](docs/cloud-deploy.md).

---

## 📱 Telegram Bot Screenshots

<img src="screenshots/telegram-1.jpg" width="32%" /> <img src="screenshots/telegram-2.jpg" width="32%" /> <img src="screenshots/telegram-3.jpg" width="32%" />
<img src="screenshots/telegram-4.jpg" width="32%" /> <img src="screenshots/telegram-5.jpg" width="32%" /> <img src="screenshots/telegram-6.jpg" width="32%" />

### Message Types

1. **Daily Tips Summary** - Morning scan results
2. **Value Bet Alerts** - When strong value is found
3. **Bet Placed Confirmation** - Stake and odds recorded
4. **Race Results** - Win/loss notifications
5. **Bankroll Updates** - Daily P&L and status
6. **Error Alerts** - System issues

### Example Notification

```
🔥 STRIKE TIPS - VALUE BET

📍 Turffontein - Race 3 (14:30)
🐎 Speedy Gonzales
💰 Odds: 6.5 | Edge: +15.2%
💵 Advised Stake: R50.00
📊 Confidence: STRONG_VALUE

📝 Analysis:
Recent form: 1-2-1 | Proven at track/distance

⚠️ Bet responsibly. Max 5% per bet rule applied.
```

---

## 🔧 Self-Healing Parsers

When TAB4Racing changes their website structure:

1. Parser detects selector failures
2. Tracks success/fail rates per selector
3. Falls back to pattern matching
4. Suggests new selectors
5. Can auto-generate patch code

```python
# The parser learns and adapts
parser = SelfHealingParser()
element = parser.find_element(soup, "horse_name")
# Automatically tries multiple selectors
# Updates stats for future use
```

---

## 📁 Project Structure (Dec 2026 - v2.3)

```
core_agent/                                # Modal backend (Python FastAPI)
├── agent/                                # AI runtime
│   ├── context.py                        # ContextBuilder (WebGPU grounding)
│   ├── loop.py                           # Telegram router (+/dream cmd)
│   ├── runner.py                         # Streaming runner
│   └── providers/                        # TaskRouter, Groq, Gemini, Ollama
├── agents/                               # Provider registry + workflow helpers
│   └── ai_providers.py                   # AI provider routing
├── api_pkg/                              # FastAPI app (api_pkg:app)
├── config/                               # Configuration
│   ├── model_config.py                   # Centralized model config
│   └── settings.py                       # Bankroll settings
├── core/                                 # Core business logic
│   ├── strike_tips.py                    # Main orchestrator
│   ├── strike_brain.py                   # Central state manager
│   ├── engine.py                         # Execution engine
│   ├── adaptive_odds_monitor.py          # Live odds monitoring
│   ├── modal_app.py                      # Modal app, crons, league piggyback
│   └── telemetry.py                      # Ops telemetry ring buffer
├── skills/                               # Domain skills
│   ├── race_analysis/                    # Value bet engine
│   ├── bankroll_manager/                 # Bankroll governor (DSI scaling)
│   ├── dreamer.py                        # Dream engine (Bayesian sims)
│   ├── football/                         # Live football: Dixon-Coles, sources, alerts, copy agents
│   │   ├── poisson.py                    # Dixon-Coles fair odds + Half-Kelly (5% cap)
│   │   ├── sources.py                    # Betway ZA/Global + ESPN merge + Worker proxy
│   │   ├── alerts.py                     # Alert rule evaluation
│   │   ├── copy_agents.py                # 5 personas, gatekeeper, Kelly portfolio, settlement
│   │   └── entitlements.py               # Paystack HMAC + fail-closed entitlement checks
│   ├── parsers/                          # Tab4, Betway, PDF, Offtrackbetting, ATR, Winning Form
│   ├── memory/                           # ChromaDB + Honcho + curated memory
│   ├── learning/                         # Learning engine (Beta-Binomial)
│   ├── league/                           # Predictor League scoring, rollups, settlement, results feed, OTB/region maps
│   ├── search_service.py                 # DDG search (thread executor)
│   └── notifications/                    # Telegram bot
├── services/                             # Business services
│   └── podcast_service.py                # Swarm Podcast scripts + daily episodes
├── tools/                                # MAF tools
│   └── maf_tool_registry.py             # 24 gambling-free tools (ATR, dreams, leagues, Composio exports)
├── routes/                               # API endpoints
│   ├── agent.py, betting.py, racing.py
│   ├── podcast.py                        # /api/podcast/* (episodes, context, generate, autonomous)
│   ├── league.py                         # /api/league/* (board, picks, races, tipster, formula, ingest-results)
│   ├── football.py                       # /api/football/* (fixtures/results/standings/match-center/evaluate/alerts/webhook)
│   ├── football_agents.py                # /api/football/agents/* (feed/copy/run)
│   └── monitoring.py, dreaming.py, healing.py, tasks.py, telegram_link.py, tts.py
├── ollama_configs/                       # 5 racing Modelfiles
└── tests/                                # pytest suite (football: test_football_value.py, test_football_copy_agents.py)
    ├── test_governor.py                  # bankroll tests
    ├── test_league_settlement.py         # league settlement + expiry
    ├── test_league_race_identity.py      # off-time collision resolution
    └── test_offtrackbetting.py           # OTB catalogue + parser

cloudflare_mcp_edge/                      # Cloudflare Worker (always-free edge)
├── src/
│   ├── index.ts                          # Worker entry (REST + MCP + football proxy)
│   ├── football-za.ts                    # ZA football feed D1 cache/refresh (placed JNB)
│   └── generated/
│       └── racing-knowledge.ts           # Auto-generated OKF bundle (25 entries)
├── knowledge/racing/                     # OKF markdown source
│   ├── index.md                          # Bundle index
│   ├── conditions/going.md               # Going conditions
│   ├── strategies/                       # Value betting, Kelly, exotics textbook
│   ├── tracks/                           # 7 SA tracks + index
│   ├── tracks-uk/, tracks-ie/, tracks-intl/  # International track indexes
├── scripts/build-knowledge.js            # Markdown → TypeScript compiler
├── package.json                          # @modelcontextprotocol/sdk v1.29.0
└── wrangler.jsonc                        # D1 + KV + SELF binding + placement/cron

strike-tips-hud/                          # Vite + React + Three.js frontend (Cloudflare Pages)
├── src/
│   ├── components/
│   │   ├── league/                       # PicksView, LeaderboardView, PicksHistoryTable, Avatar
│   │   ├── football/                     # FootballView, FootballStatsView, MatchCenter, ticker, alerts UI
│   │   ├── agents/                       # AutonomousBotsView, CopyTradingFeed, AutonomousMultis
│   │   ├── pdf-picks/                    # PdfPicksView
│   │   └── SwarmPodcastView.tsx          # Swarm Podcast player
│   ├── hooks/                            # useFootballAlerts (goal/odds-shift watcher)
│   ├── lib/                              # football-alerts, autonomous-multis, routes, beta flags
│   ├── engine/                           # audio.ts (StrikeTips chimes + football tones)
│   └── utils/                            # racecardData, racecardPdf, racecardFilename
├── functions/api/                        # Pages Functions (podcast, league, football agent-run proxy)
├── middleware.ts                         # Routes API calls: Cloudflare vs Modal
├── public/_redirects, public/_headers    # SPA fallback + COOP/COEP
└── package.json
```

---

## ⚙️ Configuration Options

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather | Required |
| `TELEGRAM_CHAT_ID` | Your Telegram chat ID | Required |
| `STARTING_BANKROLL` | Initial bankroll (ZAR) | 1000 |
| `MAX_BET_PERCENT` | Max % per bet | 5 |
| `DAILY_LOSS_LIMIT` | Stop after % loss | 20 |
| `DATA_DIR` | Data storage path | ./data |
| `CHROMA_API_KEY` | ChromaDB Cloud API key (for cloud storage) | None |
| `CHROMA_HOST` | ChromaDB Cloud host (e.g., api.trychroma.com) | None |
| `CHROMA_TENANT` | ChromaDB tenant (optional) | None |
| `CHROMA_DATABASE` | ChromaDB database name | default_database |
| `GEMINI_API_KEY` | Gemini API key for embedding fallback | None |
| `MODEL_EMBEDDER` | Embedding model for Ollama (local) | embeddinggemma:300m |

### Customizing in Code

```python
from config.settings import BankrollConfig

# Custom bankroll settings
custom_config = BankrollConfig(
    total_bankroll=2000.0,
    max_bet_percent=3.0,      # More conservative
    daily_loss_limit=15.0,
    min_edge_threshold=8.0     # Higher edge requirement
)

strike = StrikeTips(bankroll_config=custom_config)
```

---

## 🧪 Testing

```bash
# Run full suite (1,300+ tests across core_agent/tests/)
pytest core_agent/tests/ -q

# Run a specific component
pytest core_agent/tests/test_governor.py

# League settlement / OTB / race identity regression suite
pytest core_agent/tests/test_league_settlement.py core_agent/tests/test_league_race_identity.py core_agent/tests/test_offtrackbetting.py -q

# DSI stress test
pytest core_agent/tests/test_dsi_staking.py -v

# Test inside Docker (preferred verification gate)
docker exec strike-bot-new pytest core_agent/tests/ -q

# Test with coverage (pytest-cov may not be installed in the container)
pytest core_agent/tests/ --cov=core_agent --cov-report=term-missing
```

---

## 🚨 Important Disclaimer

**Strike Tips is a tool for educational and entertainment purposes.**

- Past performance does not guarantee future results
- The house always has an edge
- Never bet more than you can afford to lose
- Gambling can be addictive - seek help if needed
- This tool does not guarantee profits

**South African Responsible Gambling:**
- National Responsible Gambling Programme: 0800 006 008
- Website: www.responsiblegambling.org.za

---

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing`)
5. Open a Pull Request

---

## 📜 License

GNU Affero General Public License v3.0 — see [LICENSE](LICENSE).

Free to use, study, modify, and share. If you run a modified version as a
public service, you must share your changes under the same license.
Betting tips and data stay free forever; the project is community-funded
(see Support below if you'd like to help keep the lights on).

---

## 🙏 Acknowledgments

- South African racing data from [TAB4Racing](https://www.tab4racing.com)
- Inspired by value betting and Kelly Criterion principles
- Built for SA racing enthusiasts

---

## 📞 Support

- Issues: [GitHub Issues](https://github.com/Gmpho/strike-tips-autonomous-/issues)
- Telegram: [@StrikeTipsBot](https://t.me/StrikeTipsBot)
- HUD: [https://strike-tips-hud.pages.dev/](https://strike-tips-hud.pages.dev/) (Cloudflare Pages; Vercel URL kept paused as fallback)
- Support the project: [https://strike-tips-hud.pages.dev/support](https://strike-tips-hud.pages.dev/support) — voluntary once-off contributions, tips stay free forever
- MCP: `POST https://striketips-mcp.gmphorg379.workers.dev/mcp` (requires `x-api-key` + `Accept: application/json, text/event-stream`)

---

## 📚 Documentation

| Document | Contents |
|----------|----------|
| [`docs/FOOTBALL.md`](docs/FOOTBALL.md) | Live football stack: fixtures/odds, standings/results, Dixon-Coles + Kelly, alerts/chime, copy-trading bots, autonomous multis |
| [`docs/FOOTBALL_SOURCES_PLAN.md`](docs/FOOTBALL_SOURCES_PLAN.md) | Football source probes and live ingestion/cache architecture (Betway ZA/Global, ESPN, Worker D1) |
| [`docs/PWA_TWA_GUIDE.md`](docs/PWA_TWA_GUIDE.md) | PWA structure, Service Worker caching, and TWA Play Store packaging |
| [`docs/OLLAMA_BACKGROUND.md`](docs/OLLAMA_BACKGROUND.md) | Ollama background architecture, specialist models, and background workflows |
| [`docs/CLOUDFLARE_MCP_EDGE.md`](docs/CLOUDFLARE_MCP_EDGE.md) | 3-layer architecture, OKF bundle, MCP tools, REST endpoints |
| [`docs/AGENTS.md`](docs/AGENTS.md) | Agent coding guidelines, build commands, project structure |
| [`docs/MCP_INTEGRATION_GUIDE.md`](docs/MCP_INTEGRATION_GUIDE.md) | MCP protocol, n8n integration, Claude Desktop setup |
| [`docs/MODAL_README.md`](docs/MODAL_README.md) | Modal serverless deployment |
| [`docs/cloud-deploy.md`](docs/cloud-deploy.md) | Cloud deployment architecture, schedules, volumes, OTB caveat |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System architecture, data flows, league/podcast/PDF/football surfaces |
| [`docs/LEAGUE_SETTLEMENT.md`](docs/LEAGUE_SETTLEMENT.md) | Predictor League results feed, OTB fallback, settlement & expiry rules |
| [`docs/PRIVACY.md`](docs/PRIVACY.md) | Privacy policy |
| [`docs/TERMS.md`](docs/TERMS.md) | Terms of service |
| [`docs/DISCLAIMER.md`](docs/DISCLAIMER.md) | Legal disclaimer |

---

**🏇 Bet Smart. Bet Disciplined. Strike Tips. please note this for education and entertainment only**
