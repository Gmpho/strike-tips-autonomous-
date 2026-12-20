# Plan: Football Data Sources & Ingestion Architecture (SA Racing Style)

Status: **Planning / Local Probe Verification** (implementation deferred until user completes local source tests and confirms endpoints).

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
1. **Betway (SA & UK):** In Chrome DevTools → Network → Fetch/XHR on `betway.co.za/sport/soccer` and `betway.com/gb/en/sports/cat/soccer`, capture the exact `GetEventsWithMultipleMarkets` / sportsbook JSON request URL, query params, and required headers (`Origin`, `Referer`, cookies) and verify whether your local IP avoids `301` geo-redirects.
2. **SofaScore:** Test `https://api.sofascore.com/api/v1/sport/football/scheduled-events/YYYY-MM-DD` locally in the browser and via Python `curl_cffi` (`impersonate="chrome131"`) to confirm `200 OK` JSON response shape.
3. **Other SA Sources & SoccerShop:** Record any SA bookmaker soccer JSON URLs + SoccerShop soccer `GAME_ID` so we can implement modular parsers in `core_agent/skills/parsers/` modeled after `betway_api.py` and `soccershop_api.py`.

---

## 4. Storage & Quota Guardrails
- **Persist football fixtures, edges, stats snapshots, and alert rules in Supabase Postgres** (`supabase/schemas/football.sql`) rather than Cloudflare KV for bulk storage, since `betway-cron.ts` / `sportybet` already consume ~960 of the 1,000 daily free-tier Cloudflare KV writes.
- Never mount `core_agent/routes/football.py` in `core_agent/api_pkg/__init__.py` or touch `governor.py` / `result_tracker.py` / `modal_app.py` without explicit owner sign-off.
