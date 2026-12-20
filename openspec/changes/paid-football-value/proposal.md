# Proposal: Paid Football Value & Entitlements (v1)

## Why
Strike Tips currently serves horse racing value analysis, Predictor League, PDF racecards, and the Swarm Podcast. Adding a paid Football module (`football` / `pro_bundle`) opens recurring SaaS revenue (inspired by CleverPunts' stats + Touchline alerts model, but differentiated with Dixon-Coles fair odds, Half-Kelly staking, SA PSL coverage, and server-side Paystack entitlements).

## What Changes
- **Added `core_agent/skills/football/`** (pure Python stdlib, zero impact on horse racing):
  - `models.py` — typed enums/dataclasses for leagues, markets (`1X2`, `O/U 2.5`, `BTTS`), fixtures, odds, evaluations, and Touchline-style alert rules.
  - `poisson.py` — Dixon-Coles adjusted Poisson goals model, edge calculation, and Half-Kelly staking capped at 5%.
  - `alerts.py` — pure alert rule evaluator (pre-match value + in-play minute/tied/shots-on-target triggers).
  - `entitlements.py` — constant-time Paystack HMAC-SHA512 webhook verification, event normalization, and fail-closed `premium_entitlements` check.
- **Added `core_agent/routes/football.py`** — FastAPI router for public teaser fixtures/free pick, JWT + entitlement-gated evaluation and alerts, and the Paystack webhook.
- **Added `supabase/schemas/football.sql`** — `premium_entitlements`, `football_fixtures`, `football_edges`, and `football_alert_rules` with strict RLS matching `supabase/schemas/rls.sql`.
- **Added `core_agent/tests/test_football_value.py`** — unit tests covering model math, Half-Kelly cap, alerts, webhook signatures, and fail-closed entitlements.
- **Updated `.env.example`** — added `PAYSTACK_SECRET_KEY=` placeholder.

## Explicitly Deferred (Protected Paths & Later Phases)
- Mounting `football.router` in `core_agent/api_pkg/__init__.py` and adding `/api/football/*` paths to `core_agent/core/security.py` `SAFE_PATHS` (requires explicit owner sign-off).
- Automated fixture/odds ingestion cron (stay within Modal 5-cron free tier and Cloudflare KV's ~960/1,000 daily write ceiling; persist football data in Supabase).
- Frontend `FootballView` behind `strike-tips-hud/src/lib/beta.ts` flag once backend is mounted and verified locally.

## Added — HUD Beta Preview & Formbook Merge (Dec-2026)
- **Shipped Football Beta UI (`strike-tips-hud/src/components/football/`)** using honest sample data until `/api/football/*` mounts behind `beta.ts`:
  - `LiveScoreTicker.tsx` — live score ticker, animated goal alert banner, and Play/Pause simulation toggle.
  - `ClubBadge.tsx` — API-Football club and league logos (`PSL`, `EPL`, `UCL`, `La Liga`) with clean SVG monogram crest fallback.
  - `OddsButton.tsx` — animated green/red odds movement arrows across full `1X2`, `O/U 2.5`, and `BTTS` markets with active bet-slip highlight.
  - `MatchCenterDrawer.tsx` — slide-over drawer with `Tracker` (possession bar, **Goal Scorers Timeline** with `open_play`/`penalty`/`own_goal` stamps and assists, momentum meter, minute-by-minute events), `Stats`, `Lineups`, and `Head-to-Head` tabs plus quick bet-slip triggers.
  - `TacticalLineupPitch.tsx` — vertical SVG formation pitch (`Both XIs` / home / away) showing inline player ratings, yellow/red cards, goal indicators, substitution-off markers, **Substitutions Log**, **Starting XI Ratings**, and bench.
  - `BetSlipWidget.tsx` — floating accumulator bet slip & calculator suite (`Slip`, `Multi/EW` for Singles/Doubles/Trebles/Acca/Yankee/Lucky 15 with Each-Way fraction, `Odds` converter for Decimal/Fractional/American + implied %, and `Dutching` stake splitter with overround % & edge detection).
  - `FootballView.tsx` — **Saveable Football System Filter Presets** (`BTTS`, `Over 2.5`, `Over 3.5`, `Clean Sheet`, `H/D/A` outcome filter, 3 built-in starter presets + create/delete custom presets) and **Dynamic KPI Rollups** strip (Results sample, BTTS %, Over 2.5 %, Avg Goals, H/D/A %) reconciling live against filtered results.
- **Shared Client-Side Utilities (`strike-tips-hud/src/lib/`):**
  - `local-prefs.ts` — versioned, fail-safe `localStorage` helpers (`st_bet_slip_v1`, `st_football_presets_v1`, `st_predictor_weights_v1`, `st_calc_prefs_v1`).
  - `betting-calculators.ts` — pure NaN-safe math for odds parsing/conversion, multi-bet & Each-Way combinations, and Dutching stake splits.
  - `prediction-engine.ts` — temperature-scaled Softmax probability engine guaranteeing exact `100.0%` sum with going-adjusted track fit and `Value` / `Fair` / `Short` / `No Odds` signals.
- **Racing & Predictor Enhancements:**
  - `strike-tips-hud/src/components/league/RaceTimeline.tsx` (wired into `PicksView.tsx` via `By Meeting | Timeline` toggle) — proportional multi-track SAST (`UTC+2`) off-time swimlane map, live clock, preview anchors (`Live`, `12:00`, `14:00`, `16:00`, `18:00`), status filters, and jump-to-race navigation.
  - `strike-tips-hud/src/components/sidebar/SoftmaxLab.tsx` (wired into `PredictorView.tsx` via `AI Picks | Softmax Lab` toggle) — 5 factor weight sliders, sharpness slider, Going selector, editable runner ratings, optional live race import, and exact `100.0%` probability output.
- **Python Search Fallback (`core_agent/skills/search_service.py`):**
  - Added `simplify_search_query`, safe stdlib XML `parse_rss_items`, and zero-key `_rss_search` (**Bing Web RSS → Google News UK RSS**) fallback before SA direct-fetch, with unit tests in `core_agent/tests/test_search_rss_fallback.py`.

## Added — Paid Features Route Split & Football Sources Plan (Dec-2026)
- **Split Paid Features Navigation (`Sidebar.tsx`, `routes.ts`, `App.tsx`):**
  - Keep both entries gated under **Paid Features** (`isBetaEnabled('football')`) without overloading a single tab:
    - **`Football` (`/football`, `FootballView.tsx`)** — streamlined to `Today`, `Value`, `Alerts`, `MatchCenterDrawer`, and `BetSlipWidget`, with an **Enhanced Stats** button jumping to `/football-stats`.
    - **`Football Stats` (`/football-stats`, `FootballStatsView.tsx`)** — dedicated deep-analytics view across `PSL`, `EPL`, `UCL`, and `La Liga` featuring **League Pulse**, **Extended Table** (sortable `SOT`, `SOTA`, `CRN`, `U2.5%`, `GD`, `Pts` + zone indicators), **Half-Time Split** (`First Half` vs `Second Half` with `Combined | Home | Away`), and **Discipline & Referees** (sortable `Avg Fouls`, `Avg Y`, `Avg R`, `Total Y`, `Total R`).
  - **`MatchCenterDrawer.tsx` (`Stats` tab):** Added **Average Goals Per Period (`15'–90'`)** home vs away bar chart and **Corners & Shots on Target** reference lines.
- **Football Data Sources Plan (`docs/FOOTBALL_SOURCES_PLAN.md`):**
  - Documented SA-racing-style 3-layer ingestion plan + verified probe results: `betway.com/gb/en` geo-redirects (`301`) outside the UK and uses Next.js App Router (`__next_f`) + client sportsbook XHR (`GetEventsWithMultipleMarkets`); `sofascore.com` & `api.sofascore.com` return `HTTP 403` (`server: Varnish`) on cloud egress and require local/`odds-monitor` or `curl_cffi` push + open cloud fallback (e.g., ESPN soccer JSON / API-Football); SoccerShop football endpoints deferred until local source discovery finishes.

