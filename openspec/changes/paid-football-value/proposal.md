# Proposal: Paid Football Value & Entitlements (Live)

## Why
Strike Tips now serves a live football intelligence product alongside horse racing: real fixtures/market odds, standings/results/match-center, Dixon-Coles edge analysis, live alerts, autonomous copy-trading personas, and Betway-ready multis. The feature is monetizable (football/pro bundle entitlements) while preserving Strike Tips’ value-betting discipline.

## What Changed
- **Backend (mounted):** `core_agent/routes/football.py` serves `/api/football/*` public reads plus JWT+entitlement-gated evaluate/alerts and a Paystack HMAC-SHA512 webhook (fail-closed when `PAYSTACK_SECRET_KEY` is unset).
- **Agents (mounted):** `core_agent/routes/football_agents.py` serves `/api/football/agents/{feed,copy,run}` with 5 personas, gatekeeper, fractional Kelly + 8% slate cap, auto-lock/auto-settle, JSON store + Supabase mirror.
- **Model:** `core_agent/skills/football/poisson.py` Dixon-Coles Poisson fair odds, edge tiers, Half-Kelly only at `edge >= 5%`, hard cap `5%` bankroll.
- **Sources:** `core_agent/skills/football/sources.py` merges Betway ZA feeds (Worker proxy + D1 cache), Betway Global odds fallback, and ESPN standings/results/match-center/team-form/fixture fallback. No mock fixtures; missing prices/stats remain null.
- **Worker cache:** `cloudflare_mcp_edge/src/football-za.ts` maintains `football_za_cache`/`football_za_emop` with `azure:southafricanorth` placement and SELF-binding cron refresh.
- **HUD (live):** `/football` (Today/Value/Alerts), `/football-stats` (Enhanced Stats + Live Football Alerts controls), `/autonomous-bots` (CopyTradingFeed + AutonomousMultis). UI is gated by `isBetaEnabled('football')`; server-side entitlement remains authoritative.
- **Alerts:** browser-side goal/odds-shift detection uses the same StrikeTips chime (goal = value-bet chime, odds shift = alert chime), baseline-seeded, one alert per snapshot.

## Explicitly Not Claimed
- Automatic Betway bet placement (copy produces Betway-format text / HUD slip legs only).
- SofaScore live ingestion (cloud Varnish 403) or SoccerShop catalog ingestion.
- Verified real half-time split / referee discipline data sources (honest empty states).
- Paystack real-key delivery verification in production (requires configured secret + dashboard test).
- New Modal cron for football ingestion (live reads use routes + Worker D1 cache).

## Validation
- `openspec validate paid-football-value`
- Targeted football tests (Docker preferred): `pytest core_agent/tests/test_football_value.py core_agent/tests/test_football_copy_agents.py -v`
- Frontend: `npm run build` in `strike-tips-hud` for HUD changes.