# Design: Paid Football Value & Entitlements

## Architecture
- **Language boundary:** Core probability modeling, alert evaluation, entitlement checks, and webhooks live in Python (`core_agent/`). TypeScript stays strictly for future HUD UI (`strike-tips-hud/`).
- **Zero coupling to horse racing:** Protected files (`governor.py`, `result_tracker.py`, `api_pkg/__init__.py`, `modal_app.py`) remain untouched. Football enforces the same 5% max stake cap (`MAX_STAKE_PCT = 0.05`) and Half-Kelly fraction (`0.5`) independently.
- **Storage choice:** Relational Postgres via Supabase (`football_fixtures`, `football_edges`, `football_alert_rules`, `premium_entitlements`). We intentionally avoid Cloudflare KV because Betway/SportyBet crons already consume ~960 of the 1,000 free daily KV writes.

## Security & Fail-Closed Model
1. **Paystack webhook (`POST /api/football/webhooks/paystack`):** Reads exact raw bytes, verifies `x-paystack-signature` using HMAC-SHA512 and `hmac.compare_digest`. Returns `503` if `PAYSTACK_SECRET_KEY` is unset and `401` on invalid signature.
2. **Entitlement checks:** `has_active_entitlement()` verifies an active/trialing row in `premium_entitlements` with `current_period_end > now()`. Any DB/network error fails closed (`False` -> HTTP `402`).
3. **RLS:** Users only have `SELECT` access on their own `premium_entitlements` row and on `football_edges` when entitled (or `is_free_pick = true`). Only `service_role` mutates entitlements, fixtures, and edges.
4. **No client trust:** Feature flags (`beta.ts`) never authorize paid API routes.

## Math Model (Dixon-Coles Poisson)
- Expected goals: `lam_h = (league_avg/2) * atk_h * def_a * home_adv`, `lam_a = (league_avg/2) * atk_a * def_h` (floored at `0.15`).
- Score matrix: `0..max_goals` (`default=8`) multiplied by Dixon-Coles low-score `tau(x, y, rho)` and normalized so total probability equals `1.0`.
- Edge: `fair_prob - (1 / book_odds)`. Value tier thresholds: `>=10%` `STRONG_VALUE`, `>=5%` `VALUE`, `>=2%` `MARGINAL`, else `NO_EDGE`. Half-Kelly stake emitted only when `edge >= 5%`, capped at `5%`.

## HUD Beta Preview & Local-First Tools Architecture (Dec-2026)
- **Honest sample boundary:** `FootballView` renders `sampleData.ts` (clearly labeled as beta sample data) while `/api/football/*` remains unmounted. No client toggle or `localStorage` flag ever grants server-side paid access.
- **Component layout (`strike-tips-hud/src/components/football/`):**
  - `FootballView.tsx` owns live tick simulation (`advanceLiveFixtures`), search/league filters, system presets, KPI rollups, selected match drawer ID, and persisted bet-slip legs/stake.
  - `LiveScoreTicker.tsx`, `ClubBadge.tsx`, `OddsButton.tsx`, `MatchCenterDrawer.tsx`, `TacticalLineupPitch.tsx`, and `BetSlipWidget.tsx` are cohesive, dual-theme components built on the existing theme classes (`bg-theme-primary`, `bg-theme-panel`, `bg-theme-secondary`, `text-theme-primary`, `text-theme-secondary`, `border-theme`, `.tabular`).
- **Pure math & persistence (`strike-tips-hud/src/lib/`):**
  - `local-prefs.ts` wraps `localStorage` in try/catch with versioned keys (`st_bet_slip_v1`, `st_football_presets_v1`, `st_predictor_weights_v1`, `st_calc_prefs_v1`) so restricted iframes or private mode degrade gracefully.
  - `betting-calculators.ts` implements pure combinations for Singles, Doubles, Trebles, Accumulator, Yankee (`11` flat groups), and Lucky 15 (`15` flat groups) with optional Each-Way fraction, plus odds conversion and Dutching overround calculation.
  - `prediction-engine.ts` computes temperature-scaled Softmax probabilities (`sharpness` clamped `0.2..3.0`), adjusts `trackFit` for going shifts, and balances rounding remainder onto the top runner so displayed probabilities always sum to exactly `100.0%`.
- **Racing timeline (`RaceTimeline.tsx`):** Reuses `offTimeLocal` and `SAST_OFFSET_MINUTES` from `src/lib/race-time.ts` so every course lane aligns on South African wall-clock (`UTC+2`) time with honest empty states when live cards are absent.
- **Python RSS fallback (`search_service.py`):** Simplifies noisy queries to <=7 priority tokens, parses RSS 2.0 XML safely via `xml.etree.ElementTree`, filters `_blocked` domains, and tries Bing Web RSS → Google News UK RSS before falling back to direct SA site fetch, reporting `"bing_rss"` / `"google_news_rss"` honestly when hit.
- **Paid Features UI Split (`FootballView` + `FootballStatsView`):**
  - Heavy analytics tables (`League Pulse`, `Extended Table`, `Half-Time Split`, `Discipline & Referees`) live in `FootballStatsView.tsx` (`/football-stats`) under the same `isBetaEnabled('football')` **Paid Features** sidebar group, keeping `FootballView.tsx` (`/football`) fast and focused on `Today`, `Value`, `Alerts`, `BetSlipWidget`, and `MatchCenterDrawer`.
  - Both routes use dual-theme CSS variables (`bg-theme-primary`, `bg-theme-panel`, `bg-theme-secondary`, `.tabular`), single-line controls, sortable table headers, and zero static metadata pill clusters.
- **Planned Live Ingestion Boundary (`docs/FOOTBALL_SOURCES_PLAN.md`):**
  - Follows the racing 3-layer separation: bookmaker odds (`betway.co.za` JNB traffic bridge / `betway.com/gb/en` UK sportsbook XHR, plus deferred `soccershop_api.py` Ambernet soccer catalog) paired with live-score/telemetry (`api.sofascore.com` pushed via local/`odds-monitor` `curl_cffi` to avoid Varnish `403` on cloud egress, backed by cloud-safe ESPN/API-Football JSON). Live football snapshots persist in Supabase (`football_fixtures`/`football_edges`) to respect the ~960/1,000 daily Cloudflare KV write budget.

