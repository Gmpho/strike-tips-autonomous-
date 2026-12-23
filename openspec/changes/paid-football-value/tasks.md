# Tasks: Paid Football Value & Entitlements (v1)

- [x] Create `core_agent/skills/football/` (`models.py`, `poisson.py`, `alerts.py`, `entitlements.py`, `__init__.py`).
- [x] Create `core_agent/routes/football.py` with public teaser routes, JWT + entitlement-gated routes, and Paystack webhook.
- [x] Create `supabase/schemas/football.sql` with RLS and indexes.
- [x] Add `PAYSTACK_SECRET_KEY=` placeholder to `.env.example`.
- [x] Add unit tests in `core_agent/tests/test_football_value.py`.
- [ ] Run local/Docker suite: `docker exec strike-bot-new python -m pytest core_agent/tests/test_football_value.py -v` (and full `core_agent/tests/`).
- [x] Apply `supabase/schemas/football.sql` to the Strike Tips Supabase project (`supabase db push` or `psql -f`) — applied via migrations `football_schema_v1`, `football_schema_grants_v1`, `football_edges_policy_merge_v1`; repo schema synced (grants + merged edge policies).
- [x] With explicit sign-off on protected path `core_agent/api_pkg/__init__.py`: import `football` from `core_agent.routes` and call `app.include_router(football.router)`.
- [x] Add `/api/football/*` to `core_agent/core/security.py` auth allowlist (routes enforce their own JWT/entitlement or Paystack HMAC auth).
- [ ] Set `PAYSTACK_SECRET_KEY` in Modal secrets (`strike-tips-paystack`, already attached in `core_agent/core/modal_app.py`) and verify webhook test delivery from Paystack dashboard — blocked on real key value.
- [ ] Build `FootballView` behind `strike-tips-hud/src/lib/beta.ts` (`football`) flag once backend endpoints are live.
- [ ] Wire EPL + PSL fixture/odds/result ingestion job without adding a new Modal cron or heavy Cloudflare KV writes.
- [x] Build `FootballView` preview suite (`LiveScoreTicker`, `ClubBadge`, `OddsButton`, `MatchCenterDrawer` with Goal Scorers Timeline & `TacticalLineupPitch`, `BetSlipWidget`, `sampleData`).
- [x] Add `strike-tips-hud/src/lib/local-prefs.ts`, `betting-calculators.ts`, and `prediction-engine.ts` with `bun` smoke check (`yankee=11`, `lucky15=15`, `ewStake=300`, `softmaxSum=100`).
- [x] Upgrade `BetSlipWidget.tsx` with `Slip`, `Multi/EW`, `Odds`, and `Dutching` calculator tabs and `localStorage` persistence.
- [x] Add Football System Filter Presets (`BTTS`, `Over 2.5`, `Over 3.5`, `Clean Sheet`, `H/D/A`, built-in + custom saved presets) and dynamic KPI rollups in `FootballView.tsx`.
- [x] Add `RaceTimeline.tsx` (`By Meeting | Timeline` toggle in `PicksView.tsx`) and `SoftmaxLab.tsx` (`AI Picks | Softmax Lab` toggle in `PredictorView.tsx`).
- [x] Port `simplify_search_query`, `parse_rss_items`, and Bing/Google News UK RSS fallback into `core_agent/skills/search_service.py` with unit tests in `core_agent/tests/test_search_rss_fallback.py`.
- [x] Verify frontend build (`compile_applet`), lint (`lint_applet`), and 4/4 `test_search_rss_fallback.py` assertions (stubbed `http_client` in host container).
- [ ] Run full Docker pytest suite (`docker exec strike-bot-new python -m pytest core_agent/tests/ -q`) before merge.
- [ ] Replace `sampleData.ts` calls in `FootballView.tsx` and `FootballStatsView.tsx` with live `/api/football/*` fetches once backend routes are mounted and Supabase schema is applied.
- [x] Split Paid Features navigation into `Football` (`/football`) and `Football Stats` (`/football-stats`) (`Sidebar.tsx`, `routes.ts`, `App.tsx`, `FootballStatsView.tsx`) with League Pulse (`PSL`/`EPL`/`UCL`/`La Liga`), sortable Extended Table, `1H`/`2H` Half-Time Splits (`Combined`/`Home`/`Away`), and Discipline & Referees leaderboard, plus `15'–90'` Period Goals & Corners/SOT snapshot inside `MatchCenterDrawer.tsx`.
- [x] Document Football Data Sources plan and verified Betway UK/ZA + SofaScore cloud-egress probe findings in `docs/FOOTBALL_SOURCES_PLAN.md`.
- [ ] Complete local source testing per `docs/FOOTBALL_SOURCES_PLAN.md` (verify Betway soccer `GetEventsWithMultipleMarkets` JSON headers/IP behavior, SofaScore `curl_cffi` JSON response, SA bookmaker soccer endpoints, and SoccerShop Ambernet soccer `GAME_ID`) before implementing Python parsers.


