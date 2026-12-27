# 🧠 Strike Tips: Intelligence HUD & Healing Swarm

This document outlines the high-performance monitoring and self-healing infrastructure implemented for the Strike Tips Racing Bot.

## 🚀 Key Features

### 1. Intelligence Vitals (AI Performance HUD)
Shifted from infrastructure-centric monitoring (Docker stats) to **Intelligence-centric telemetry**.
*   **Success Rate Tracking**: Real-time percentage of successful race evaluations per model.
*   **Reasoning Latency**: Tracking the "thought time" (seconds) for each AI instance (`Racing Llama`, `DS Racing`, `Ghost Stealth`).
*   **Request Volume**: Monitoring the throughput of the Intelligence Engine across thousands of data points.
*   **Host Orchestrator Guard**: Secure monitoring of the `strike-bot` process (CPU/RAM) without requiring risky Docker socket mounts.

### 2. The Healing Swarm (Self-Healing Pipeline)
An automated "Immune System" that detects and repairs broken data parsers.
*   **L7 Diagnostics**: Real-time diagnostics endpoint for the Vite Frontend.
*   **Adaptive Selectors**: Real-time success/failure reporting for Betway and TAB4Racing HTML selectors.
*   **Manual Neural Pulse**: A "Command Center" trigger that allows an admin to force a system-wide intelligence scan.
*   **Agent Activity Feed**: A unified log of internal events and external GitHub Action "Healing" runs.

### 3. Cloud-Hybrid Architecture
Optimized for high-performance reasoning on restricted hardware (8GB RAM).
*   **Local Scanning**: Lightweight monitoring and fast-reads handled by local Ollama (`racing_llama`).
*   **Cloud Healing**: Heavy-duty code fixing and PR generation delegated to GitHub Actions (`gemini-plan-execute.yml`).
*   **Secure API Integration**: Direct GitHub REST API connection for real-time workflow status (no CLI dependencies inside containers).

### 4. Premium HUD Experience
Modern, high-fidelity interface designed for "Zero-Delay" oversight.
*   **Tailwind 4.0 Powered**: Fully updated to the latest `bg-linear-to-r` syntax and layout engine.
*   **Instant-Load Persistence**: State hydration via `localStorage` ensures the dashboard is populated immediately upon refresh (zero-spinner experience).
*   **Framer Motion 3D Layers**: Smooth "Blur-Slide" transitions and micro-animations for a premium feel.

### 5. Swarm Researcher Insight Surfaces (v10.2 PRO)
The **Swarm Researcher** (`core_agent/skills/swarm_researcher.py`) backfills form insights for every Betway region the Timeform feed doesn't cover (USA, Japan, South Africa, Australia, NZ, Hong Kong, France, UAE) and streams them into the HUD:
*   **Region Chips**: Purple badges on RaceCards, Mover cards and Predictor strips identify each runner's region (`USA`, `Japan`, `South Africa`…), derived from the Betway display prefix.
*   **Dual Insight Rows**: 🔥 **Timeform** prose for UK/IRE runners, 🌐 **Swarm** insight (deterministic field facts, upgraded to web-grounded Groq summaries for aiSelections/movers/short-priced runners) everywhere else — both expandable with Show full/less.
*   **Reliability Badges**: ✅ *Verified* (web-grounded) vs ⚠️ *Baseline* (field-only) on Market Movers and Predictor views — backed by ChromaDB `racing_insight` metadata (`source`, `ts`) with a per-day freshness gate so no insight is ever paid for twice.
*   **📰 News Tab** (`/news`): live racing headlines from BBC Sport / The Guardian / Daily Mirror RSS — polled free every 10 min by the same researcher loop, pushed over SSE `event: news`, images served through a lazy disk-cached proxy (7-day TTL). See the [Racing News Pipeline](../README.md#-racing-news-pipeline) section in the README.
*   **📡 Live Ops Tab** (`/telemetry`): dedicated "Agents in Action" view — one status card per background engine (Swarm Researcher, News RAG, Dreaming Engine, Governor) with Active/Idle badges, relative timestamps and latest message, plus a chronological activity stream. Pushed over SSE `event: telemetry`; the Agent Pipeline widget stays untouched. RaceCards additionally render a DSI stress chip when the Governor has computed dream stress for that track:race. See [`docs/LIVE_OPS_TELEMETRY.md`](LIVE_OPS_TELEMETRY.md).

### 6. Swarm Podcast, Hands-Free Voice & Decoupled Form Ingestion
*   **Zero-Buffer Lookahead Pre-fetching**: The Swarm Podcast pre-fetches upcoming dialogue lines in parallel ($N+1, N+2$), providing 0ms gapless broadcast playback.
*   **Multi-Engine & 5-Agent Cast**: Choose between Google AI Studio Gemma 4, Groq LPUs, and Gemini 3.5 with Gemma AI joining the roundtable.
*   **Auto-Voice Hands-Free Chat**: Automatic voice readout of AI responses for trackside punters and drivers.
*   **Decoupled Form/PDF Reader**: Reads official TAB Computaforms, tipping sheets, and racecard PDFs with interactive action chips (`🎯 Top Value Picks`, `⚡ Pace & Bias`, `📋 Condensed Table`).
*   See the full architectural guide: [`docs/PODCAST_VOICE_FORM_CLOUD_MODELS.md`](PODCAST_VOICE_FORM_CLOUD_MODELS.md).

### 7. Football Live, Alerts, Copy Agents & Multis (Dec-2026, live)

**Football Live fixtures & market odds · standings/results · Dixon-Coles edge model · Autonomous Copy-Trading Bot etc.** Full reference: [`docs/FOOTBALL.md`](FOOTBALL.md).

*   **Live Football Surfaces (`strike-tips-hud/src/components/football/`, Paid Features / `isBetaEnabled('football')` UI gate):**
    *   **`/football` (`FootballView.tsx`):** `Today`, `Value`, and `Alerts` tabs with live fixtures/market odds, best-edge spotlight, league/club search, system filter presets (`BTTS`, `Over 2.5`, `Over 3.5`, `Clean Sheet`, `H/D/A`, `st_football_presets_v1`) and dynamic KPI rollups.
    *   **`/football-stats` (`FootballStatsView.tsx`):** Enhanced Stats — League Pulse, Live Matches, real ESPN standings table (sortable numeric columns), Half-Time Split and Discipline & Referees (honest empty states until verified real sources are connected), plus the Live Football Alerts controls.
    *   **`/autonomous-bots` (alias `/autonomous`, `AutonomousBotsView.tsx`):** Paid Features page for Autonomous Copy-Trading Bots and Autonomous Multis.
*   **Live data (real, no mock):** `core_agent/routes/football.py` serves `/api/football/{fixtures,results,standings,match-center,event-markets,team-form,free-pick,entitlement}` backed by `core_agent/skills/football/sources.py`. Betway ZA public feeds are primary (proxied through Worker `/api/fetch-football-feed?u=<base64url>` and cached in D1 `football_za_cache` / `football_za_emop`, placed `azure:southafricanorth` / JNB), Betway Global is the odds fallback, ESPN supplies standings/results/match center/form and fixture fallback. Rows keep bookmaker prices or honest `null` odds; offline UI renders last-saved snapshots with an explicit banner.
*   **Dixon-Coles + Kelly (soccer):** `core_agent/skills/football/poisson.py` builds a normalised Dixon-Coles Poisson score matrix (default `league_avg 2.65`, `home_adv 1.18`, `max_goals 8`) for pre-match and live remaining-time edges. Edge tiers: `>=10%` `STRONG_VALUE`, `>=5%` `VALUE`, `>=2%` `MARGINAL`. **Half-Kelly** (`0.5`) is recommended only when edge `>= 5%` and is hard-capped at **5% of bankroll** (`MAX_STAKE_PCT = 0.05`); below 5% edge the recommended Kelly fraction is `0.0`.
*   **Match Center & markets:** `LiveScoreTicker.tsx` + `ClubBadge.tsx` + `OddsButton.tsx` (green/red movement arrows). `MatchCenterDrawer.tsx` / `TacticalLineupPitch.tsx` provide Tracker (possession, goal-scorer timeline `open_play`/`penalty`/`own_goal` + assists, momentum), Stats (average goals per period `15'–90'`, corners/SOT), Lineups (ratings, yellow/red cards, sub-off badges, substitutions log, starting XI ratings), Head-to-Head. `EventMarketsBoard` lazy-loads full market boards.
*   **Live Football Alerts (StrikeTips chime):** `src/lib/football-alerts.ts` detects live goals (score increase with previous/next scores present) and odds shifts (`>= 0.05` across `1/X/2/O2.5/U2.5/BTTS Y/N`), seeding a baseline on first snapshot to avoid false alerts and emitting at most one alert per snapshot (first goal else first odds shift). `useFootballLiveAlertWatcher` uses loaded fixtures; `useFootballStatsAlertWatcher` polls `/api/football/fixtures` every 90s only when an alert toggle is enabled and the tab is visible. Audio uses the same StrikeTips chimes (`playFootballGoalTone` reuses value-bet chime, `playFootballOddsShiftTone` reuses alert chime); `initAudio()` auto-resumes on first click/touch (audio unlock). Controls: **Audio On/Off**, **Goal Audio**, **Odds Shift Audio**, **Browser & App Pop-ups** (permission-gated), **Test alert**; prefs stored in `st_football_alerts_prefs_v1`.
*   **Autonomous Copy-Trading Bots (`core_agent/routes/football_agents.py`, `core_agent/skills/football/copy_agents.py`):** 5 personas (`value_sniper`, `goals_btts_quant`, `psl_local_edge`, `correlated_sgp`, `ht_sniper`) with 3–12% gatekeeper edges, per-persona market/league filters, fractional Kelly (`0.20–0.25`) capped by persona stake (1–2.5%), 8% slate exposure cap, default 10,000 ZAR agent bankroll, auto-lock/auto-settle, ROI/CLV/win-streak stats. `GET /api/football/agents/feed` (sweeps when stale `>=300s`), `POST /api/football/agents/copy` (bankroll-scaled copy), `POST /api/football/agents/run` (`x-api-key` gated when configured). Store read failures return honest HTTP 503; no automatic Betway bet placement.
*   **Autonomous Multis (`src/lib/autonomous-multis.ts`):** Soccer 4–11 legs (one best OPEN gatekeeper leg per fixture) and racing 4–8 legs (model edge `>= 3%`), balanced splits (e.g. 10 → 5+5), quarter-Kelly combined capped at 2.5%. Output is copy-ready Betway multibet text or HUD Bet Slip legs; odds may drift and placement is manual.
*   **Floating Bet Slip & Calculators (`BetSlipWidget.tsx`, `src/lib/betting-calculators.ts`):** Four tabs (`Slip`, `Multi/EW`, `Odds`, `Dutching`) persisted in `localStorage` (`st_bet_slip_v1`, `st_calc_prefs_v1`). Supports Singles, Doubles, Trebles, Accumulator, Yankee (`11` bets), Lucky 15 (`15` bets) with Each-Way fraction, Decimal/Fractional/American conversion, and Dutching stake splits with overround % & edge detection.
*   **Chronological Racing Timeline (`RaceTimeline.tsx` inside `PicksView.tsx`):** `By Meeting | Timeline` toggle rendering a proportional multi-track SAST (`UTC+2`) swimlane map, live clock, preview anchors (`Live`, `12:00`, `14:00`, `16:00`, `18:00`), status filters, and jump-to-race navigation.
*   **Softmax Probability Lab (`SoftmaxLab.tsx` inside `PredictorView.tsx`):** `AI Picks | Softmax Lab` toggle with 5 factor weight sliders, sharpness slider, Going selector, editable runners (with optional live race import), and exact `100.0%` probability sum (`st_predictor_weights_v1`).

---

## 🛠️ Tech Stack & Integration
*   **Frontend (`strike-tips-hud/`)**:
    -   **Framework**: Vite 8+, React 19+, TypeScript.
    -   **Styling**: Tailwind CSS 4.0, Framer Motion.
*   **Backend**: FastAPI (L7 Diagnostics), `psutil` (Bare Metal Telemetry).
*   **AI Orchestration**: Performance Tracker (JSON Persistence).
*   **CI/CD Integration**: GitHub Actions REST API.

---
> [!NOTE]
> **Production Hardening**: The system uses socket-less telemetry, ensuring that the bot container remains isolated and secure while still providing full-stack oversight.
