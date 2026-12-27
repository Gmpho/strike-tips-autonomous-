# ⚽ Football Intelligence (Live)

> **Football Live fixtures & market odds · standings/results · Dixon-Coles edge model · Autonomous Copy-Trading Bot etc.**

Status: **Live** (December 2026). The football stack serves real data end-to-end — no mock fixtures, no “beta sample preview”, and no deferred mounting. `docs/FOOTBALL_SOURCES_PLAN.md` keeps the historical source probes and the live ingestion architecture.

---

## 1. Paid Features surfaces

All three football surfaces are grouped under **Paid Features** in the sidebar and gated in the UI by `isBetaEnabled('football')` (`strike-tips-hud/src/lib/beta.ts`, default on; override with `VITE_BETA_FOOTBALL` or `?beta=1`/`?beta=0`). The flag is a **UI gate only** — paid API routes always enforce server-side Supabase JWT + `premium_entitlements` entitlement.

| Route | View | What it does |
|---|---|---|
| `/football` | `FootballView.tsx` | **Today**, **Value**, **Alerts** tabs. Live fixtures and market odds, best-edge spotlight, league/club search, system filter presets + KPI rollups, live score ticker, Match Center drawer, Event Markets board, floating Bet Slip & calculators. |
| `/football-stats` | `FootballStatsView.tsx` | **Enhanced Stats**: League Pulse, Live Matches, real ESPN standings, Half-Time Split, Discipline & Referees, plus **Live Football Alerts** controls. |
| `/autonomous-bots` (alias `/autonomous`) | `AutonomousBotsView.tsx` | **Autonomous Copy-Trading Bots** feed (5 personas) and **Autonomous Multis — Betway Ready** ticket builder. |

Reachable from `/football` via the **Enhanced Stats** button and from `/football` / `/football-stats` via the Paid Features sidebar. `routes.ts` keeps `/autonomous` as an alias for older links.

---

## 2. Live data sources

The backend is `core_agent/skills/football/sources.py` + `core_agent/routes/football.py`. Rows carry real prices or honest null odds — nothing is fabricated.

### Source cascade

1. **Betway ZA public feeds (primary fixtures + odds)**
   - `feeds-za2.betwayafrica.com/br/_apis/sport` Events + EMOP price feeds.
   - Cloud/Modal egress is proxied through the Cloudflare Worker `GET /api/fetch-football-feed?u=<base64url>` (opaque payload avoids the edge WAF; host allowlist prevents open-proxy use).
   - The Worker is placed in `azure:southafricanorth` (nearest colo JNB) and maintains a **D1 cache**:
     - `football_za_cache(cache_key, body, updated_ms)` — six ZA league Event feeds.
     - `football_za_emop(event_id, item_json, updated_ms)` — EMOP price rows.
   - Refresh runs from an hourly cron via the `SELF` service-binding hop into the placed handler, plus on-demand refresh when a cached row is stale. Fresh/non-stale reads return `HIT-D1*`; upstream failures serve stale `STALE-D1*`; `502` only when no cached row exists.
   - The ZA feed paths are refreshed for six leagues: **PSL (Premiership), EPL, UCL, La Liga, Serie A, Bundesliga**.

2. **Betway Global API (fallback odds)**
   - `https://betway.com/gb/api/sports/content/*` (`getGroup`, `getUpcoming`, `getEventsWithMultipleMarkets`, `getEventDetails`) with browser headers.
   - Supplies real prices when ZA is blocked or a league is unpriced.

3. **ESPN public APIs (standings, results, match center, form, fixture fallback)**
   - Standings (`rsa.1`, `eng.1`, `esp.1`, `ita.1`, `ger.1`, `uefa.champions`), scoreboard results (`GET /api/football/results`), match summary for Match Center (stats, timeline, lineups), team schedules for last-5 form/streaks/H2H, and fallback fixture schedules.
   - ESPN never supplies odds — rows without a bookmaker price keep `null`, and the UI renders `—`.

### Merge rules

- Fixtures from ZA/Global/ESPN are paired by accent/case-normalised team-name aliases and kickoff within a 6-hour window.
- Overlapping rows keep bookmaker prices; unmatched rows keep honest `null` odds.
- `sources.py` caches snapshots in memory with a short TTL to reduce upstream load and 403 bursts.

### User-visible naming

HUD rows use a neutral `Market` bookmaker label and unbranded league names (`Premiership`, not the sponsor name). Raw upstream identifiers stay in `sources.py` and the API `source` metadata.

---

## 3. Dixon-Coles model & Kelly staking

`core_agent/skills/football/poisson.py` is pure Python stdlib so it runs identically in Docker, Modal, and minimal hosts.

- **Expected goals:** `lam_h = (league_avg / 2) * atk_h * def_a * home_adv`, `lam_a = (league_avg / 2) * atk_a * def_h` (defaults `league_avg = 2.65`, `home_adv = 1.18`, `rho = -0.05`; floor `0.15`).
- **Score matrix:** `0..8` goals (`DEFAULT_MAX_GOALS = 8`) with Dixon-Coles low-score `tau` adjustment, normalised to total probability `1.0`. 1X2, O/U 2.5, and BTTS each reconcile within `1e-6`.
- **Edge tiers:** `>= 10%` `STRONG_VALUE`, `>= 5%` `VALUE`, `>= 2%` `MARGINAL`, else `NO_EDGE`.
- **Kelly on soccer:** Half-Kelly (`HALF_KELLY_FRACTION = 0.5`) is emitted **only** when edge is at least 5%, and the stake is hard-capped at **5% of bankroll** (`MAX_STAKE_PCT = 0.05`). Below 5% edge, the recommended Kelly fraction is `0.0`.
- **Live in-play support:** `score_matrix_for_remaining_time` re-evaluates probabilities from the current score and remaining minutes; live Over/BTTS/1X2 edges feed the HT Sniper and the Alerts tab.

The horse-racing `BankrollGovernor` is untouched by football — football enforces the same 5% single-bet ceiling independently.

---

## 4. Enhanced Stats (`/football-stats`)

`FootballStatsView.tsx` is the deep-analytics surface:

- **League Pulse** — real ESPN standings summary for the selected league (teams, estimated matches, goals, goals/game).
- **Live Matches** — live fixtures/stats panel with Match Center access.
- **Standings** — real ESPN league table (`#`, `P`, `W`, `D`, `L`, `GF`, `GA`, `GD`, `Pts`) with sortable numeric columns.
- **Half-Time Split** — shows an honest empty-state note until a verified real half-time split source is connected (no mock rows).
- **Discipline & Referees** — shows an honest empty-state note until a verified real referee discipline source is connected (no mock rows).
- **Live Football Alerts panel** — audio/notification controls described below.

`FootballView` also hosts the **Enhanced Stats** button and the **Match Center drawer** (`MatchCenterDrawer.tsx` + `TacticalLineupPitch.tsx`): Tracker (possession, goal-scorer timeline with `open_play`/`penalty`/`own_goal` + assists, momentum), Stats (live metrics, average goals per period `15'–90'`, corners/SOT snapshot), Lineups (tactical SVG pitch with ratings, cards, sub-off badges, substitutions log, starting XI ratings), and Head-to-Head. Values render from the live ESPN summary when available and use honest placeholders (`-` / `—`) when the provider omits a field.

---

## 5. Live Football Alerts

Live alerts run entirely in the browser and reuse the StrikeTips notification chime:

- **Audio engine** (`strike-tips-hud/src/engine/audio.ts`):
  - `playFootballGoalTone()` reuses the existing StrikeTips value-bet chime (`synthesizeValueBetTone`).
  - `playFootballOddsShiftTone()` reuses the existing StrikeTips alert chime (`synthesizeAlertTone`).
  - `initAudio()` creates/resumes the `AudioContext`; the engine auto-resumes on the first click/touch when sound or football alert audio is enabled (audio unlock).
- **Detection** (`src/lib/football-alerts.ts`):
  - **Goal event:** a live fixture's score increases from a previous non-null score to a new non-null score.
  - **Odds shift:** any of `1`, `X`, `2`, `O2.5`, `U2.5`, `BTTS Yes`, `BTTS No` moves by at least `0.05`.
  - The first snapshot only seeds the baseline, so page load never fires false alerts.
  - Each snapshot emits at most **one** alert in priority order: first goal if any; otherwise first odds shift. It is not a per-event fan-out.
- **Watchers** (`src/hooks/useFootballAlerts.ts`):
  - `useFootballLiveAlertWatcher` compares snapshots already loaded by `FootballView` without extra requests.
  - `useFootballStatsAlertWatcher` polls `/api/football/fixtures?source=live&include_prices=true&limit=120` every **90 seconds**, only while at least one alert toggle is enabled and the tab is visible.
- **Preferences** (`st_football_alerts_prefs_v1`):
  - `audioGoals` — Goal Audio (chime on live score changes).
  - `audioOddsShifts` — Odds Shift Audio (chime on moves `>= 0.05`).
  - `browserNotifications` — Browser & App pop-ups, gated by the browser Notification permission.
  - `FootballStatsView` exposes an **Audio On/Off** shortcut, the three toggles, and a **Test alert** button. On installed Android/PWA builds, sound/vibration/badge/lock-screen behavior follows device notification settings.

---

## 6. Backend API (`/api/football/*`)

`core_agent/routes/football.py` is mounted in `core_agent/api_pkg/__init__.py`; `/api/football/*` is allowlisted in `core_agent/core/security.py` because the routes enforce their own auth. `football_agents.py` is included under the same `/api/football` prefix.

### Public reads

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/football/fixtures?league=&limit=&source=live\|db&include_prices=` | Live merged fixtures + odds (default `source=live`). `source=db` reads Supabase `football_fixtures` when configured. |
| `GET` | `/api/football/results?league=&days=&limit=` | Recent results (ESPN scoreboard, `days` 1–14). |
| `GET` | `/api/football/standings?league=` | League tables (ESPN standings). |
| `GET` | `/api/football/match-center?league=&home=&away=&kickoff=` | Match stats/timeline/lineups/H2H. |
| `GET` | `/api/football/event-markets?league=&fixture_id=&home=&away=` | Full market board grouped into categories. |
| `GET` | `/api/football/team-form?pairs=&league=&home=&away=` | Last-5 form, active streak, H2H. |
| `GET` | `/api/football/free-pick` | Daily free value pick, or `null` when none is published. |
| `GET` | `/api/football/entitlement` | Whether the signed-in caller has active Football Pro access. |

### Paid / gated

| Method | Endpoint | Auth |
|---|---|---|
| `POST` | `/api/football/evaluate` | Supabase Bearer JWT + active entitlement (`football` or `pro_bundle`); returns Dixon-Coles evaluations + Half-Kelly stake. |
| `POST` | `/api/football/alerts/check` | Same entitlement gate; evaluates alert rules against fixture snapshots. |
| `POST` | `/api/football/webhooks/paystack` | Raw-body HMAC-SHA512 `x-paystack-signature` verification (`PAYSTACK_SECRET_KEY`); `503` if unset, `401` on bad signature, upserts `premium_entitlements`. |

Entitlement lookups fail closed (`has_active_entitlement` returns `False` on missing/expired rows or DB errors → HTTP `402`). RLS lets users read only their own entitlement row. Client beta flags never authorize paid routes.

### Copy-agent routes

| Method | Endpoint | Notes |
|---|---|---|
| `GET` | `/api/football/agents/feed` | 5 personas + ROI / CLV / win streak / slips. If the last sweep is `>= 300s` stale it runs a sweep in-line; also auto-locks open slips that reached lock time. Store decode failures return `503 "Agent store temporarily unreadable — try again shortly."` |
| `POST` | `/api/football/agents/copy` | Records a user copy with bankroll-scaled stake (`404` unknown slip). Uses authenticated user id when a Bearer token is supplied, otherwise anonymous (no Supabase `user_copied_slips` insert for anonymous). |
| `POST` | `/api/football/agents/run` | Manual sweep + auto-lock + auto-settle. Requires `x-api-key` matching `STRIKE_TIPS_API_KEY` when configured (HUD calls same-origin through the Pages Function proxy, which injects the key). |

---

## 7. Autonomous Copy-Trading Bots

`core_agent/skills/football/copy_agents.py` + `strike-tips-hud/src/components/agents/CopyTradingFeed.tsx`.

### Personas

| Slug | Name | Focus | Edge gate | Kelly | Max stake |
|---|---|---|---|---|---|
| `value_sniper` | The Value Sniper | Pre-match 1X2 / Draw No Bet, odds 1.60–2.80 | 4–10% | Quarter-Kelly 0.25 | 2.5% |
| `goals_btts_quant` | Goals & BTTS Quant | Total goals + BTTS singles / 2-leg doubles | 3.5–9% | Quarter-Kelly 0.25 | 2.5% |
| `psl_local_edge` | PSL Local Edge Bot | SA Premiership local pricing | 3–12% | Quarter-Kelly 0.20 | 2.0% |
| `correlated_sgp` | Correlated SGP Builder | Same-game 1X2 + BTTS/Total 2.5 combos | 3–12% | Quarter-Kelly 0.25 | 1.0% fixed |
| `ht_sniper` | Halftime (HT) Sniper | Live in-play Over/BTTS/1X2 | 4–11% | Quarter-Kelly 0.20 | 2.0% |

### Gatekeeper, sizing & lifecycle

- Global gatekeeper edge range **3–12%**; per-persona league/market/category filters, minimum sample sizes (12–20), and live vs pre-match eligibility.
- **Simultaneous Kelly portfolio:** each slip uses fractional Kelly (`kelly_multiplier` 0.20–0.25) capped at the persona’s `max_stake_pct`; total open exposure per persona is scaled to the **8% slate exposure cap** (`SLATE_EXPOSURE_CAP_PCT = 8.0`). Default agent bankroll is `10,000 ZAR`.
- **Auto-lock:** `OPEN` slips move to `LOCKED_LIVE` at lock time (typically kickoff). **Auto-settle:** settled results update agent ROI, average CLV, and win streak.
- **Persistence:** local JSON store (`data/football_agent_slips.json`, override `FOOTBALL_AGENT_STORE_PATH`) with a Supabase mirror (`ai_agents`, `agent_slips`, `agent_slip_legs`, `user_copied_slips` in `supabase/schemas/football_agents.sql`). Store read failures raise `AgentStoreReadError` instead of silently seeding an empty store.
- **HUD behaviour:** users can set their own bankroll (persisted in `st_copy_agent_bankroll_v1`) and copy a slip either to the clipboard or straight into the HUD Bet Slip (`strike:copy-slip` event). The feed shields the UI from a transient empty/malformed backend response by keeping the last good cards and showing a sync notice.
- **No automatic bet placement:** copying writes text / HUD slip legs only. The user places any bet manually in Betway.

---

## 8. Autonomous Multis (Betway Ready)

`strike-tips-hud/src/lib/autonomous-multis.ts` + `AutonomousMultis.tsx`.

- **Soccer multis:** 4–11 legs, drawn from `OPEN` gatekeeper slips in the agent feed — one leg per fixture (best EV kept).
- **Racing multis:** 4–8 legs, drawn from live HUD race runners carrying a model edge (`winProbability` or `edge`), with a **minimum edge of 3%** (`RACING_MULTI_MIN_EDGE_PCT`).
- **Balanced splits:** candidate legs are sorted strongest-first and split into balanced tickets around the chosen target (e.g. 10 racing legs at target 6 → 5 + 5; 12 at target 6 → 6 + 6). A ticket is never built under the minimum leg count — weakest legs are dropped and reported as excluded.
- **Sizing:** combined ticket odds use quarter-Kelly capped at **2.5%** (`combinedKellyPct`), scaled to the user’s bankroll with a minimum stake display of 10 ZAR.
- **Output:** copy-ready **Betway multibet text** (`formatBetwayTicketText`) or write legs into the HUD Bet Slip. Soccer legs have fixture IDs and can open the HUD slip; racing legs are copy-text only. Odds can drift before manual placement.
- **Honest empty states:** soccer needs enough OPEN agent slips; racing needs at least 4 upcoming races with a priced model edge on the live board.

---

## 9. Local persistence & related tools

- `local-prefs.ts` versioned storage keys: `st_bet_slip_v1`, `st_football_presets_v1`, `st_football_fixtures_cache_v1`, `st_football_results_cache_v1`, `st_football_alerts_prefs_v1`, `st_predictor_weights_v1`, `st_calc_prefs_v1`.
- `BetSlipWidget.tsx` + `betting-calculators.ts`: floating Slip with **Slip**, **Multi/EW** (Singles, Doubles, Trebles, Accumulator, Yankee 11 bets, Lucky 15 15 bets, Each-Way fraction), **Odds** converter (Decimal/Fractional/American + implied %), and **Dutching** stake splitter with overround % / edge detection.
- `FootballView` system filters: `BTTS`, `Over 2.5`, `Over 3.5`, `Clean Sheet`, `H/D/A`; built-in + custom presets; dynamic KPI rollups (sample size, BTTS %, Over 2.5 %, Avg Goals, H/D/A %) computed from filtered results with honest `—` for zero matches.
- Offline behaviour: last saved fixtures/results/standings render from `localStorage` with an explicit “Offline — showing last saved…” banner; no fabricated data.

---

## 10. Not implemented (do not overclaim)

- **True one-click Betway betslip filling** — current flow copies Betway-formatted text or writes the HUD slip; the user still places the bet in Betway.
- **Verified half-time split and referee discipline data sources** — views stay in honest empty states until a real source is connected.
- **SofaScore ingestion** — probed as cloud-403; not part of the live source chain. ESPN covers standings/results/match center/form today.
- **SoccerShop / additional SA bookmakers** — catalog discovery deferred.
- **Paystack webhook delivery verification** — requires the real `PAYSTACK_SECRET_KEY` in Modal secrets.
- **Automatic fixture/odds cron inside Modal** — live reads are served via route requests + Worker D1 cache; no new Modal cron was added.
- **Supabase backfill of pre-schema slips** — `user_copied_slips` inserts only for a signed-in UUID user; earlier local slips stay local.
