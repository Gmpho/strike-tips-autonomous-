# Tasks: Paid Football Value & Entitlements (Live)

- [x] Create `core_agent/skills/football/` (`models.py`, `poisson.py`, `alerts.py`, `entitlements.py`, `sources.py`, `copy_agents.py`).
- [x] Create `core_agent/routes/football.py` and mount under `/api/football` (public reads, JWT+entitlement paid routes, Paystack webhook).
- [x] Create `core_agent/routes/football_agents.py` (`/feed`, `/copy`, `/run`) and include in football router.
- [x] Add `/api/football/*` to `core_agent/core/security.py` allowlist (routes enforce own auth).
- [x] Apply football schemas/migrations (`football.sql`, `football_agents.sql`) and keep repo schema aligned.
- [x] Implement live source ingestion: Betway ZA Worker proxy + D1 cache (`cloudflare_mcp_edge/src/football-za.ts`), Betway Global fallback, ESPN standings/results/match-center/team-form/fixture fallback.
- [x] Build live HUD: `/football` (Today/Value/Alerts), `/football-stats` (Enhanced Stats + Live Football Alerts), `/autonomous-bots` (copy agents + multis).
- [x] Implement Dixon-Coles + Half-Kelly (edge >=5%, 5% cap) and live in-play remaining-time evaluation.
- [x] Implement live football alerts with StrikeTips chime reuse (goal=value-bet chime, odds shift=alert chime), baseline seeding, 90s stats watcher when enabled.
- [x] Implement autonomous copy agents (5 personas, 3–12% gate, fractional Kelly, 8% slate cap, auto-lock/settle, ROI/CLV/win streak, Supabase mirror/local store).
- [x] Implement autonomous multis (soccer 4–11, racing 4–8 edge>=3%, balanced split, quarter-Kelly cap 2.5%, Betway text/HUD slip only).
- [x] Update README/docs/OpenSpec with live behavior and remove stale sample-preview/deferred-mount claims.
- [ ] Set real `PAYSTACK_SECRET_KEY` in Modal secrets and verify Paystack dashboard delivery.
- [ ] Connect verified real half-time split / referee discipline data sources (currently honest empty states).
- [ ] Run full Docker pytest suite (`docker exec strike-bot-new python -m pytest core_agent/tests/ -q`) before merge/deploy of code changes.