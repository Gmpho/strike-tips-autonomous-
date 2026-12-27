# Plan: Football Data Sources & Ingestion Architecture (SA Racing Style)

Status: **Live (implemented Dec 2026)**. This document keeps the original probe notes as historical evidence and records the live source architecture now serving `/api/football/*`.

## Live implementation status (Dec 2026)

- **Backend routes mounted:** `core_agent/routes/football.py` is mounted in `core_agent/api_pkg/__init__.py`; `/api/football/*` is allowlisted in `core_agent/core/security.py` because routes enforce their own auth.
- **Live endpoints:** `GET /api/football/fixtures|results|standings|match-center|event-markets|team-form|free-pick|entitlement`, `POST /api/football/evaluate|alerts/check|webhooks/paystack`, plus `GET/POST /api/football/agents/*` (`feed`, `copy`, `run`).
- **Primary source chain:** Betway ZA feeds (`feeds-za2.betwayafrica.com`) proxied via Worker `GET /api/fetch-football-feed?u=<base64url>` and cached in D1 (`football_za_cache`, `football_za_emop`) by `cloudflare_mcp_edge/src/football-za.ts`; Betway Global (`/gb/api/sports/content/*`) fallback for real prices; ESPN public APIs for standings/results/match center/team form and fixture fallback. Overlapping rows keep bookmaker prices; unpriced rows keep honest `null`.
- **HUD:** `/football` (Today/Value/Alerts), `/football-stats` (Enhanced Stats + live alert controls), `/autonomous-bots` (copy agents + multis) are live Paid Features surfaces (`isBetaEnabled('football')` UI gate only).
- **Model:** Dixon-Coles Poisson + Half-Kelly, edge emitted only at `>=5%`, hard-capped at 5% bankroll (`core_agent/skills/football/poisson.py`).
- **Alerts:** browser-side goal/odds-shift detection using the same StrikeTips chime; 90s stats watcher only when an alert toggle is enabled and tab is visible.
- **Still deferred / not claimed:** SofaScore ingestion (cloud Varnish 403), SoccerShop catalog discovery, Paystack real-key webhook delivery verification, automatic Betway bet placement, verified half-time/referee data sources.

---

## 1. Goal & Design Principle
Mirror the battle-tested **SA Horse Racing 3-Layer Pipeline** for Football without touching protected horse-racing ledgers or exceeding Modal/Cloudflare free-tier limits:

```
Bookmaker Odds (Betway ZA/UK, deferred SoccerShop/SportyBet)
Live Scores & Deep Stats (SofaScore + open cloud fallback: ESPN / API-Football)
        │
        ▼ (Edge bridge / Local odds-monitor push → Supabase / Worker KV)
Modal Python Backend (core_agent/skills/football/ — Dixon-Coles + Half-Kelly + Alerts)
        │
        ▼ (/api/football/* — JWT + Paystack entitlement gated)
Paid Features HUD
  ├── /football       (FootballView: Today, Value Board, Alerts, Bet Slip, Match Center)
  └── /football-stats (FootballStatsView: League Pulse, Extended Table, 1H/2H Splits, Referees)
```

---

## 2. Empirical Source Probes (Verified Dec 2026)

### A. Betway Odds (`https://betway.com/gb/en` vs `https://www.betway.co.za`)
Probed `https://betway.com/gb/en/sports/cat/soccer` from cloud egress (`europe-west3` / Frankfurt):
1. **Geo-IP `301` Redirect:** Non-UK IPs immediately receive `HTTP 301` redirecting to the IP's regional site (e.g. `https://betway.de/de/de/sports`), which then returns `200 OK` (`~786 KB` HTML). Staying on `/gb/en` requires UK egress (`LHR`/`MAN` or UK residential/VPN IP).
2. **Next.js App Router (`__next_f`) + Client Sportsbook API:** The HTML is Next.js App Router (`self.__next_f` streaming, no `__NEXT_DATA__`) guarded by Cloudflare (`__cf_bm` cookie). Actual odds payloads load client-side via SpinSport/Betway sportsbook XHR calls (bundle hints: `GetEventsWithMultipleMarkets`, `SportsbookItem`, and live SignalR hub `asr-api-spinsport-live-betway-01.azurewebsites.net/messagehub`).
3. **Why Betway ZA (`betway.co.za`) stays preferred primary for SA/EU:** Your existing Cloudflare Worker traffic bridge (`cloudflare_mcp_edge/src/betway-traffic.ts`) already clears `betway.co.za` from JNB colos without UK geo-redirects, and Betway ZA carries **PSL, EPL, UCL, and La Liga** odds on one feed.

### A1. Betway Global Soccer API (Verified Dec 20 2026 via Chrome DevTools + curl)
The public site is a Next.js App Router app, but its sportsbook XHRs call a plain JSON API under
`https://betway.com/gb/api/sports/content/*`. These endpoints work with a browser User-Agent and
`Origin`/`Referer: https://betway.com` — no cookies or login required.

**Common request envelope** (POST JSON):
```json
{
  "BrandID": 3, "LanguageID": 1, "TerritoryID": 227, "TerritoryCode": "GB",
  "ClientTypeID": 2, "JurisdictionID": 1, "ClientIntegratorID": 1
}
```

**Verified endpoints:**
| Endpoint | Purpose | Key request fields | Key response fields |
|---|---|---|---|
| `POST /gb/api/sports/content/getGroup` | League schedule (fixtures + IDs) | `CategoryCName:"soccer"`, `SubCategoryCName`, `GroupCName` | `EventSummaries` (`EventId`, `StartTime`), `EventTables` (`Key` like `soccer_england_premier-league`, `soccer_south-africa_betway-premiership`), `MarketFilterList` |
| `POST /gb/api/sports/content/getUpcoming` | All upcoming soccer events | `CategoryCName:"soccer"` | `EventSummaries` (305 events), `EventTables` (92 leagues) |
| `POST /gb/api/sports/content/getInPlay` | Live events | `CategoryCName:"soccer"` | `EventSummaries` (live event IDs) |
| `POST /gb/api/sports/content/getEventsByCategory` | League tree | `CategoryCName`, `SubCategoryCName`, `GroupCName` | `Groups[].Events` |
| `POST /gb/api/sports/content/getEventsWithMultipleMarkets` | **Fixtures + odds + scoreboards in one call** | `EventMarketSets:[{EventIds:[...], IncludeAllMarkets:true, MarketCNames:["win-draw-win","total-goals","both-teams-to-score","double-chance"]}]`, `ScoreboardRequest:{"IncidentRequest":{},"ScoreboardType":3}` | `Events` (team names, kickoff `Milliseconds`, `GroupName`), `Markets` (`MarketCName`, `Handicap`, `Headers`, `Outcomes` IDs, `IsSuspended`), `Outcomes` (`BetName`, `OddsDecimal`, `IsActive`, `IsDisplay`), `Scoreboards` (`State`, `Statistics.Goals/HalfTime/FullTime/Corners/YellowCards/RedCards`, `Periods`, `Incidents`) |
| `POST /gb/api/sports/content/getEventDetails` | Full event card (217 markets for a top match) + live scoreboard | `EventId`, `ScoreboardRequest`, `CorrelationId` (UUID) | `Event`, `Markets`, `Outcomes`, `Scoreboard` (live `State.Time`/`PeriodComment`, `Statistics` values `[home, away]`, `Periods`) |
| `GET /gb/api/sports/content/getOutcomeResults` | Outcome results | query `OutcomeIDs` (required) | `OutcomeResults` |
| `GET /gb/nextapi/sports/event/playersMarkets?eventId=<id>` | Player-prop widgets (Next.js BFF) | — | `data.event.widgetsByGroup` |

**Gotchas discovered:**
- `IncludeAllMarkets: true` is required to receive the main `win-draw-win` market; `false` returns only totals/BTTS/double-chance.
- `IncludeAllMarkets: true` with `MarketCNames: []` returns zero events; always pass explicit market CNames.
- `getUpcoming`/`getGroup` summaries only contain `EventId` + `StartTime`; call `getEventsWithMultipleMarkets` with those IDs to get team names and odds.
- `getEventDetails` on a live match returned full stats: `Goals ["1","0"]`, `Corners ["9","8"]`, `YellowCards`, `RedCards`, `Periods`, `State.PeriodComment:"Second Half"`.
- `getEventsByCategory` requires `CategoryCName`; missing fields return HTTP 400 with Go validator messages.
- The Next.js `/api/feature/*` route strings found in JS bundles (category-hub, event-hub, soccer-hub) return 404 when called directly from the browser/curl — they appear to be server-internal. Use the `/gb/api/sports/content/*` endpoints instead.
- SA league identifiers: `SubCategoryCName:"south-africa"`, `GroupCName:"betway-premiership"` (PSL, `soccer_south-africa_betway-premiership`); EPL: `england` / `premier-league`. Note PSL can list duplicate fixtures with different event IDs/times (reschedule) — dedupe on team pair + kickoff window.

### A2. Betway ZA Public Feeds API (Verified Dec 20 2026 via Nuxt bundle + curl)
The SA site (`https://www.betway.co.za`) is a Nuxt app whose `sportsDomain` is
`https://feeds-{cluster}2.betwayafrica.com/br/_apis/sport` (cluster `za` for ZA). The `v1`/`v3` feed
endpoints below return JSON from cloud/host egress with only a browser User-Agent — **no API key,
cookies, or login required** (the `/sportsapi/br` radar proxy requires a key; the feeds host does not).

**Page league filter format:** `?selectedLeagues=<regionId>_<leagueId>`, e.g. UCL is
`https://www.betway.co.za/sport/soccer/highlights?selectedLeagues=international-clubs_uefa-champions-league`.

**Verified endpoints:**
| Endpoint | Purpose | Key response fields |
|---|---|---|
| `GET /v1/Feeds/RegionsAndLeagues/soccer?countryCode=ZA` | Region/league tree | `regions[].regionId`, `regions[].leagues[].leagueId`/`name` |
| `GET /v1/FeedsEvent/Events?countryCode=ZA&sportId=soccer&regionId=<region>&leagueId=<league>&skip=0&take=100` | League schedule/live/results | `eventId`, `name`, `homeTeam`, `awayTeam`, `expectedStartEpoch`, `isLive`, `isFinished`, `gameStateTimeScore` (`score:["home","away"]`, `state`, `comments`) |
| `GET /v3/Feeds/Events/EventAndGameState?eventId=<id>&countryCode=ZA` | Single event + score state | `sportEvent`, `gameStateTimeScore` |
| `GET /v3/Feeds/EMOP?eventIds=<id>&marketNames=<name>&countryCode=ZA&cultureCode=en-ZA` | Odds/markets for event(s) | `markets[]` (`marketTypeCName`, `displayName`, `handicap`, `isSuspended`), `outcomes[]`, `prices[]`, `event` |
| `GET /v1/MarketGroupings/group-names?eventId=<id>&countryCode=ZA` | Market groups + counts | `[{id:"Main",name:"Main",marketCount:3}, ...]` |

**ZA league identifiers (differ from Betway Global):**
| League | ZA `regionId` / `leagueId` | Global `SubCategoryCName` / `GroupCName` |
|---|---|---|
| PSL (Betway Premiership) | `south-africa` / `premiership` | `south-africa` / `betway-premiership` |
| EPL | `england` / `premier-league` | `england` / `premier-league` |
| La Liga | `spain` / `laliga` | `spain` / `la-liga` |
| Serie A | `italy` / `serie-a` | `italy` / `serie-a` |
| Bundesliga | `germany` / `bundesliga` | `germany` / `bundesliga` |
| UEFA Champions League | `international-clubs` / `uefa-champions-league` | `uefa-club-competitions` / `champions-league` |

**Gotchas discovered:**
- `EMOP` market names must be the exact bracketed config names, e.g. `[Win/Draw/Win]`,
  `[Both Teams To Score]`, `[Double Chance]` (URL-encoded). `win-draw-win` / `Main` / `1X2` return
  HTTP 200 with empty `markets`/`outcomes`/`prices`.
- EMOP returns empty markets for finished/live events — odds are only populated pre-match/upcoming.
- PSL `/v1/FeedsEvent/Events` with `south-africa/betway-premiership` returns 0 events; use
  `south-africa/premiership`. Likewise La Liga is `spain/laliga`, not `spain/la-liga`.
- **UCL is a January competition:** on Dec 20 2026, ZA feed returns 36 UCL events from
  **2027-01-19 to 2027-01-27** (first: Bodoe/Glimt vs Atletico Madrid, 2027-01-19 17:45 UTC).
  Global `getGroup` returns 29 events starting 2027-01-19. `getUpcoming` omits UCL in December, so
  ingestion must fetch each league via its schedule endpoint, not only `getUpcoming`.
- `EventAndGameState` returned `isLive:true, isFinished:true` for an already-completed match — use
  `gameStateTimeScore.comments`/`gameEventComments` and kickoff time rather than `isLive` alone.
- **Cloud egress blocks (Dec-21-2026):** Modal egress was Cloudflare-403'd by both Betway ZA and
  Betway Global, and the CF Worker ZA proxy also returned an upstream 403 HTML page from some
  Cloudflare colos. `sources.py` therefore falls back ZA → Global + **ESPN scoreboard fixtures**
  merged into one snapshot: ESPN supplies the full fixture schedule/kickoffs/scores, Global
  supplies real odds/edges for every fixture it also lists, and Global-only fixtures are kept.
  (Global `getGroup` only carries the next featured matchdays — on Dec 21 2026: PSL 1, EPL 24,
  UCL 18, La Liga 10, Serie A 10, Bundesliga 0 — so returning Global alone shrank the HUD from
  156 to 81 fixtures. The merge restores the union: 11+40+36+21+30+18 = 156 fixtures, 63 priced.)
  Matches are paired by accent/case-normalised team-name aliases + kickoff within 6 hours;
  overlapping rows keep Global prices, unmatched rows keep honest null odds. ESPN
  standings/results always remain available.
  User-visible HUD fixture rows use a neutral `Market` bookmaker label and league names without
  source branding (PSL label is `Premiership`, not the sponsor name); raw upstream names stay
  internal to `sources.py`/API `source` metadata.
  Proof from Modal probe: egress `20.86.127.134` (Azure/AS8075, Amsterdam) for that container got
  `Attention Required!` (`cf-ray ...-AMS`) direct to ZA, while local JNB egress gets 200. Observed
  2026-12-21 only — Modal egress IPs are ephemeral/pool-assigned (same region can rotate), so this
  is diagnostic evidence, **not** a stable allowlist/WAF exception; the block is against the
  datacenter/ASN path. The Worker proxy's 403 was a
  separate Cloudflare edge WAF rule on raw `?url=<encoded https URL>` queries — `?u=<base64url>`
  reaches Worker code (`400 invalid_url` on bad payload) and the Worker's own upstream fetch works.
  So `sources.py` sends the target as opaque `u=`; rotate via Worker edge, never raw URL query.
  Global `getGroup` includes outright/futures entries (`IsOutright: true`, null team names, e.g.
  Bundesliga Top 4 Finish) — always filter them; never emit placeholder "Home vs Away" fixtures.
  Domestic ESPN lookahead covers winter breaks (24d); UCL uses its own 60d January/February window.
  Fixture `kickoffDisplay` shows full UTC date+time (`Mon 21 Dec 2026 · 20:00 UTC`); `kickoff` is ISO.

### B. SofaScore (`sofascore.com` / `api.sofascore.com`)
Probed `https://www.sofascore.com/`, `/football/match`, `/football/betting-tips-today`, `/betting-tips-today`, and `https://api.sofascore.com/api/v1/sport/football/scheduled-events/2026-12-20` with full Chrome headers (`User-Agent`, `Origin`, `Referer`):
- **Cloud Egress Result:** All 5 URLs returned **`HTTP 403`** (`server: Varnish`, `{"error": {"code": 403, "reason": "Forbidden" }}`).
- **Why:** SofaScore's Varnish edge blocks cloud/datacenter IP ranges and non-browser TLS fingerprints across both HTML and `/api/v1/*` JSON endpoints.
- **Role in Stack:** SofaScore covers almost every telemetry field required by `MatchCenterDrawer` and `FootballStatsView` (momentum series, `15'` period goals, player ratings, subs, cards, corners, shots on target, half-time splits, referee stats), so it is ideal as a **primary stats source when fetched from residential/local egress or TLS-impersonated `curl_cffi` (`chrome131`)** pushing snapshots to Supabase/KV (same pattern as `odds-monitor`).
- **Required Cloud Fallback:** Pair SofaScore with a cloud-friendly stats/live-score source (e.g., **API-Football** — league IDs `288`, `39`, `2`, `140` already mapped in `sampleData.ts` — or **ESPN public soccer JSON**) so cloud cycles never go dark during SofaScore `403` waves.

### C. Deferred Sources (Pending Local Discovery)
- **SoccerShop (`bookabet.soccershop.bet` / Ambernet):** Deferred until the user identifies the soccer `GAME_ID` / catalog URL and checks other SA bookmakers. Note that `soccershop_api.py` confirms Ambernet REST endpoints do not block datacenter IPs, making it a strong second-bookie candidate once the soccer catalog ID is known.

---

## 3. Local Verification Checklist (For Next Iteration)
When testing locally before writing parsers:
1. **Betway (SA & UK):** **Done for both** — see §A1 (Global `/gb/api/sports/content/*`) and §A2
   (ZA feeds API `https://feeds-za2.betwayafrica.com/br/_apis/sport/v1`). ZA is preferred primary for
   SA bookmaker odds/fixtures (PSL/EPL/La Liga/Serie A/Bundesliga/UCL identifiers in §A2); Global is
   the fallback/second source.
2. **SofaScore:** Test `https://api.sofascore.com/api/v1/sport/football/scheduled-events/YYYY-MM-DD` locally in the browser and via Python `curl_cffi` (`impersonate="chrome131"`) to confirm `200 OK` JSON response shape.
3. **Other SA Sources & SoccerShop:** Record any SA bookmaker soccer JSON URLs + SoccerShop soccer `GAME_ID` so we can implement modular parsers in `core_agent/skills/parsers/` modeled after `betway_api.py` and `soccershop_api.py`.

---

## 4. Storage & Quota Guardrails
- **Persist football fixtures, edges, stats snapshots, and alert rules in Supabase Postgres** (`supabase/schemas/football.sql`) rather than Cloudflare KV for bulk storage, since `betway-cron.ts` / `sportybet` already consume ~960 of the 1,000 daily free-tier Cloudflare KV writes.
- Never mount `core_agent/routes/football.py` in `core_agent/api_pkg/__init__.py` or touch `governor.py` / `result_tracker.py` / `modal_app.py` without explicit owner sign-off.

---

## 5. Cloudflare Browser Run Research (Dec 21, 2026) — Not a Fix for ZA WAF 403

**Verdict:** Browser Run (formerly Browser Rendering) does **not** solve the missing football odds. It is a
headless-Chrome service on Cloudflare's global network, but egress location is not user-selectable, and
the probes below show its egress is WAF-blocked by Betway just like Modal.

### What Browser Run offers
- **Quick Actions** (`POST /accounts/{id}/browser-run/content`, `/markdown`, `/scrape`, etc.): one-shot
  headless browser requests; Workers Free = 1 request/10s + 10 browser-minutes/day, 60s timeout; Workers
  Paid = 30 req/s, 10 included browser-hours/month then $0.09/hr.
- **Browser Sessions** (`BROWSER` binding, Puppeteer/Playwright/CDP/Stagehand): persistent sessions;
  Workers Free = 3 concurrent browsers + 1 new browser/20s; Paid = 200 concurrent default (averaged monthly,
  $2/browser beyond 10) + 3 new browsers/s; `keepAlive` up to 20 min.
- Browser bindings have **no location/region/egress option** (only `keepAlive`, `lab`, `recording`,
  `outboundByHost`, `guardrails`, `targets`). FAQ: sessions "open close to the incoming request"; outbound
  IPs come from Cloudflare's global network and **cannot be configured or rotated**.

### Live probes (Cloudflare MCP, account `d55cd771…`)
1. `browserRun_quickAction_content` on `https://www.cloudflare.com/cdn-cgi/trace`:
   `ip=104.28.154.48`, `colo=LIS` (Lisbon), `loc=PT` → Browser Run egressed from **LIS**, not JNB/ZA.
2. Same Quick Action on the ZA `FeedsEvent/Events` feed (`premier-league`) with browser headers:
   `HTTP 422`, `net::ERR_BLOCKED_BY_CLIENT` — request did not succeed.
3. Same Quick Action on `https://www.betway.co.za/robots.txt`: returned Cloudflare's
   **"Sorry, you have been blocked / You are unable to access betway.co.za"** page (`Attention Required!`),
   confirming the Browser Run egress IP is refused by Betway's WAF.

### Why the existing Worker proxy already points to the fix
- Local host egress trace: `ip=105.209.186.55`, `colo=JNB`, `loc=ZA`.
- Existing Worker `/api/fetch-football-feed?u=<base64url>` called from that JNB request:
  `HTTP 200`, `cf-ray: …-JNB`, `x-cache: MISS`, valid ZA JSON (`eventId 72221504`, `Chelsea vs. Aston Villa`).
- Direct ZA feed from the same JNB egress: `HTTP 200`.
- Same proxy invoked on behalf of Modal (AMS egress) is WAF-403. So the blocker is **which Cloudflare
  colo serves the Worker request**, not Browser Run vs plain fetch.

### Recommendation (no Browser Run)
1. **Preferred:** refresh the six ZA league feeds from a **JNB/South African colo** and cache the snapshot:
   - Option A (reuse proven `betway-traffic.ts` pattern): piggyback a rate-limited `ctx.waitUntil` refresh
     on HUD polling traffic that lands in JNB, writing `football:za:*` snapshots to KV/D1/Supabase.
   - Option B: add a `SELF` Service Binding + `placement.region` hint (`azure:southafricanorth` or
     `aws:af-south-1`) so a cron `scheduled()` calls its own placed `fetch()` handler in the SA data center.
   Have Modal's football source read that cached KV/Supabase snapshot first; keep the existing
   Global + ESPN merge as the fallback for any unpriced fixtures. This restores real ZA odds for PSL/EPL/
   UCL/La Liga/Serie A/Bundesliga without Browser Run's browser-hours cost or 422/WAF failures.
2. **Do not** spend Browser Run budget on this JSON API: a headless browser is strictly heavier, free tier
   (10 min/day, 1 req/10s) cannot sustain scheduled six-league refresh, and its LIS egress is already
   blocked. Browser Run is only relevant if we later need rendered HTML/JS from a site without a JSON API.
3. Web search tool returned HTTP 402 (billing) in this environment; research used Cloudflare docs +
   Cloudflare MCP live probes.


## 6. Option B implemented (Worker ZA cache, Dec 2026)

Implemented in `cloudflare_mcp_edge` (no Modal/HUD code changes):

- **Placement:** `wrangler.jsonc` sets `placement.region = "azure:southafricanorth"` (nearest Cloudflare colo to Azure SA North is JNB; explicit hint, not smart mode). Placement applies to `fetch()` only, not `scheduled()`.
- **Self-binding hop:** `services` binds `SELF -> striketips-mcp`; `scheduled()` calls `POST /internal/football-za-refresh` via `env.SELF.fetch()` (`ctx.waitUntil`) so the refresh runs in the placed colo. The internal route is secret-gated (`x-api-key == BACKEND_API_KEY`) because the Worker is publicly reachable.
- **D1 cache:** `football_za_cache(cache_key TEXT PK, body TEXT, updated_ms INTEGER)` stores canonical ZA `FeedsEvent/Events` bodies (one row per league URL); `football_za_emop(event_id TEXT PK, item_json TEXT, updated_ms INTEGER)` stores one EMOP item JSON per event. Tables created in D1 `strike-tips-racing` (`e28bece6-9c1a-4662-9225-b6373bbf23a6`).
- **Refresh:** `src/football-za.ts` refreshes all 6 ZA leagues (PSL/EPL/UCL/LaLiga/SerieA/Bundesliga, same `regionId`/`leagueId` as Python) and prices the first 40 scheduled/live ids per league. EMOP upstream batches are <=20 ids (live probe: 20 ids HTTP 200 ~345 KB; 40 ids HTTP 504). Full refresh = 6 event fetches + <=12 EMOP batches (<=18 external subrequests, well under 50/invocation) and <=246 D1 row upserts.
- **Proxy behaviour (`/api/fetch-football-feed`):** standard ZA Events/EMOP requests resolve from D1. Fresh rows return `HIT-D1*`; stale/missing rows refresh in the placed handler; on upstream failure the proxy serves stale D1 (`STALE-D1*`) and only returns 502 when no cached row exists. Non-standard market requests / non-ZA hosts keep the existing generic allowlisted direct-fetch fallback. `u` decoding no longer uses the 500-char `getStr()` cap (a 20-id EMOP target is ~780 chars base64url).
- **Verified live (Worker version `e2a10a9d-8feb-4708-9e23-07b280a5abe8`):** Events proxy from placed JNB returns `cf-placement: remote-JNB`, `x-cache: MISS-D1-REFRESHED` then `HIT-D1`; all 6 leagues return real ZA JSON; EMOP 20-id batch returns real priced items (`markets/prices` present for priced fixtures, e.g. EPL) and `HIT-D1-EMOP`; D1 counts `football_za_cache=6 rows, football_za_emop=228 rows`.
- **Modal result (no Modal deploy):** `GET /api/football/fixtures` now returns real ZA-sourced fixtures (`source: betway_za+espn_standings`) with priced markets where Betway has odds (e.g. EPL 24/61 priced in live probe). Warm response ~4s; first cold Modal/container response observed ~29s (above HUD 25s timeout) - cache is warm now, cron keeps it warm, but Modal cold start remains a separate latency risk.
- **Budgets/caveats:** hourly cron + 8-min freshness window keeps D1 writes comfortably under the 100k/day free limit; D1 read/write failures are logged and never break a fresh upstream response. Cloudflare edge may 403 unsigned external POSTs to the internal refresh path (the handler itself enforces POST + `x-api-key`); `scheduled()` uses the service binding (internal) so it is unaffected.
