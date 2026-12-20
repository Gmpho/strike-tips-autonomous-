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

### 7. Football Beta HUD, Betting Calculators, Racing Timeline & Softmax Lab (Dec-2026)
*   **Football Beta View (`strike-tips-hud/src/components/football/`):** Honest sample preview behind the football tab covering `PSL`, `EPL`, `UCL`, and `La Liga` until `/api/football/*` mounts (`openspec/changes/paid-football-value/`).
    *   **Live Score Ticker & Odds Arrows:** `LiveScoreTicker.tsx` (auto-sim ticks, goal alerts, Play/Pause), `ClubBadge.tsx` (API-Football badges + SVG crest fallback), and `OddsButton.tsx` (animated green/red arrows across `1X2`, `O/U 2.5`, and `BTTS`).
    *   **Match Center Drawer (`MatchCenterDrawer.tsx` & `TacticalLineupPitch.tsx`):** `Tracker` (possession, **Goal Scorers Timeline** with `open_play`/`penalty`/`own_goal` + assists, momentum meter), `Stats` (live metrics, **Average Goals Per Period `15'–90'`**, and **Corners / Shots on Target** reference lines), `Lineups` (vertical SVG pitch with ratings, yellow/red cards, sub-off badges, **Substitutions Log**, **Starting XI Ratings**), and `Head-to-Head`.
    *   **Dedicated Paid Stats View (`FootballStatsView.tsx` on `/football-stats`):** Keeps heavy analytics separate from `FootballView` under **Paid Features** (`League Pulse` across `PSL`/`EPL`/`UCL`/`La Liga`, sortable `Extended Table` with `SOT`/`SOTA`/`CRN`/`U2.5%`, `1H`/`2H` `Half-Time Split` records, and sortable `Discipline & Referees`). See [`docs/FOOTBALL_SOURCES_PLAN.md`](FOOTBALL_SOURCES_PLAN.md) for the live ingestion roadmap.
    *   **System Filter Presets & Dynamic KPI Rollups:** Toggle `BTTS`, `Over 2.5`, `Over 3.5`, `Clean Sheet`, and `H/D/A`, save/delete custom presets in `localStorage` (`st_football_presets_v1`), and reconcile sample count, BTTS %, Over 2.5 %, Avg Goals, and H/D/A % live.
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
