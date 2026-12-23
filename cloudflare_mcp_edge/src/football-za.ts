// Football ZA feed cache — placed Worker refresh + D1-backed proxy.
//
// Modal's cloud egress gets HTTP 403 from feeds-za2.betwayafrica.com, and a
// bare Cloudflare cron runs in whichever colo the scheduler picks. This Worker
// carries an explicit Placement Hint (azure:southafricanorth ≈ JNB). Because
// Placement does not apply to scheduled() directly, the cron calls the
// Worker's own fetch handler through the SELF service binding:
//
//   scheduled() --env.SELF.fetch--> /internal/football-za-refresh (placed)
//       ├── 6 × FeedsEvent/Events  → football_za_cache (canonical URL → body)
//       └── EMOP (≤20 ids/batch)   → football_za_emop   (event id → item JSON)
//
// `/api/fetch-football-feed` then answers the Python source's proxy calls from
// D1 (refreshing a stale/missing league in the placed handler on demand), so
// Modal keeps receiving the exact same ZA JSON shape — now with real prices.
//
// Free-plan budgets (Dec 2026): 50 external subrequests per invocation (a full
// refresh uses ≤18: 6 events + ≤12 EMOP batches); D1 allows 100,000 rows
// written/day (a full refresh writes ≤246 rows; the 8-minute freshness window
// plus the hourly cron stays around 50k/day worst case). D1 failures are
// logged, never fatal: the handler still serves freshly fetched data.

export const ZA_FEED_BASE = "https://feeds-za2.betwayafrica.com/br/_apis/sport";
export const ZA_EVENTS_URL = `${ZA_FEED_BASE}/v1/FeedsEvent/Events`;
export const ZA_EMOP_URL = `${ZA_FEED_BASE}/v3/Feeds/EMOP`;

/** Same four markets the Python source asks for (`EMOP_MARKET_NAMES`). */
export const EMOP_MARKET_NAMES = [
  "[Win/Draw/Win]",
  "[Both Teams To Score]",
  "[Double Chance]",
  "Total Goals",
] as const;

/** Verified against the live ZA feed: 20 ids → HTTP 200 (~345 KB); 40 → 504. */
export const EMOP_BATCH_SIZE = 20;
/** Python prices at most the first 40 scheduled/live events per league. */
export const PRICE_IDS_PER_LEAGUE = 40;
/** How long a D1 row is served as fresh before the placed handler refreshes it. */
export const FOOTBALL_ZA_FRESH_MS = 8 * 60_000;
/** Live matches change score/minute quickly; refresh those snapshots sooner. */
export const FOOTBALL_ZA_LIVE_FRESH_MS = 60_000;
/** Requests with more event ids than this fall through to the generic proxy. */
export const MAX_EMOP_IDS_PER_REQUEST = 200;
/** `u` is unpadded URL-safe base64 of the full target URL (20-id EMOP ≈ 780 chars). */
export const MAX_FOOTBALL_TARGET_B64 = 8192;
/** Internal route the scheduled() handler calls via the SELF service binding. */
export const FOOTBALL_INTERNAL_REFRESH_PATH = "/internal/football-za-refresh";
export const FOOTBALL_INTERNAL_REFRESH_URL = `https://striketips-mcp.internal${FOOTBALL_INTERNAL_REFRESH_PATH}`;

export interface ZaLeague {
  key: string;
  label: string;
  regionId: string;
  leagueId: string;
}

/** Mirrors `LEAGUE_CONFIG` ZA ids in core_agent/skills/football/sources.py. */
export const ZA_LEAGUES: readonly ZaLeague[] = [
  { key: "PSL", label: "Premiership", regionId: "south-africa", leagueId: "premiership" },
  { key: "EPL", label: "Premier League", regionId: "england", leagueId: "premier-league" },
  { key: "UCL", label: "UEFA Champions League", regionId: "international-clubs", leagueId: "uefa-champions-league" },
  { key: "LaLiga", label: "La Liga", regionId: "spain", leagueId: "laliga" },
  { key: "SerieA", label: "Serie A", regionId: "italy", leagueId: "serie-a" },
  { key: "Bundesliga", label: "Bundesliga", regionId: "germany", leagueId: "bundesliga" },
];

export const ZA_FEED_HEADERS: Record<string, string> = {
  "User-Agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  Accept: "application/json, text/plain, */*",
  "Accept-Language": "en-ZA,en;q=0.9",
  Origin: "https://www.betway.co.za",
  Referer: "https://www.betway.co.za/sport/soccer",
};

export interface FootballZaEnv {
  DB: D1Database;
  BACKEND_API_KEY?: string;
  SELF?: Fetcher;
}

export interface FootballZaDeps {
  fetchImpl?: typeof fetch;
  now?: () => number;
}

export interface FootballZaResponse {
  status: number;
  body: string;
  headers: Record<string, string>;
}

// ── URL / cache-key helpers ───────────────────────────────────────────────

export function zaEventsUrl(league: Pick<ZaLeague, "regionId" | "leagueId">): string {
  const q = new URLSearchParams();
  q.set("countryCode", "ZA");
  q.set("sportId", "soccer");
  q.set("regionId", league.regionId);
  q.set("leagueId", league.leagueId);
  q.set("skip", "0");
  q.set("take", "100");
  return `${ZA_EVENTS_URL}?${q.toString()}`;
}

export function zaEmopUrl(
  eventIds: readonly (string | number)[],
  markets: readonly string[] = EMOP_MARKET_NAMES,
): string {
  const q = new URLSearchParams();
  for (const id of eventIds) q.append("eventIds", String(id));
  for (const market of markets) q.append("marketNames", market);
  q.append("countryCode", "ZA");
  q.append("cultureCode", "en-ZA");
  return `${ZA_EMOP_URL}?${q.toString()}`;
}

/** Order-independent canonical form of a target URL (host/path + sorted pairs). */
export function canonicalUrlKey(target: URL): string {
  const pairs = [...target.searchParams.entries()].sort(([ak, av], [bk, bv]) => {
    if (ak !== bk) return ak < bk ? -1 : 1;
    if (av !== bv) return av < bv ? -1 : 1;
    return 0;
  });
  const query = pairs
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join("&");
  return `${target.origin}${target.pathname}${query ? `?${query}` : ""}`;
}

export function eventsCacheKey(target: URL): string {
  return `events:${canonicalUrlKey(target)}`;
}

/** Decode the proxy's unpadded URL-safe base64 `u` parameter without truncating. */
export function decodeFeedProxyTarget(encoded: string): string | null {
  if (!encoded || encoded.length > MAX_FOOTBALL_TARGET_B64) return null;
  try {
    const b64 = encoded.replace(/-/g, "+").replace(/_/g, "/");
    const padded = b64.padEnd(Math.ceil(b64.length / 4) * 4, "=");
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  } catch {
    return null;
  }
}

export function isZaEventsTarget(target: URL): boolean {
  return /\/v1\/FeedsEvent\/Events\/?$/i.test(target.pathname);
}

export function isZaEmopTarget(target: URL): boolean {
  return /\/v3\/Feeds\/EMOP\/?$/i.test(target.pathname);
}

/** True when the request asks for exactly the four standard markets (any order). */
export function isStandardEmopMarkets(markets: readonly string[]): boolean {
  if (markets.length !== EMOP_MARKET_NAMES.length) return false;
  const requested = new Set(markets);
  if (requested.size !== EMOP_MARKET_NAMES.length) return false;
  return EMOP_MARKET_NAMES.every((m) => requested.has(m));
}

// ── Feed parsing helpers ──────────────────────────────────────────────────

/** Mirrors `_fixture_status` in core_agent/skills/football/sources.py. */
export function fixtureStatus(event: Record<string, unknown>): "finished" | "live" | "scheduled" | "postponed" {
  const rawGs = event.gameStateTimeScore;
  const gs = rawGs && typeof rawGs === "object" ? (rawGs as Record<string, unknown>) : {};
  const comments = String(gs.comments ?? "").toLowerCase();
  const state = String(gs.state ?? "").toLowerCase();
  if (event.isFinished || comments === "ended" || state.includes("match ended")) return "finished";
  if (
    event.isLive ||
    ["1st half", "2nd half", "halftime", "half time", "extra time"].includes(state)
  ) {
    if (event.isFinished || comments === "ended") return "finished";
    return "live";
  }
  if (["postponed", "cancelled", "canceled"].includes(comments)) return "postponed";
  return "scheduled";
}

export function extractEvents(data: unknown): Record<string, unknown>[] {
  let list: unknown = null;
  if (Array.isArray(data)) list = data;
  else if (data && typeof data === "object" && Array.isArray((data as { events?: unknown }).events)) {
    list = (data as { events: unknown[] }).events;
  }
  if (!Array.isArray(list)) return [];
  return list.filter(
    (ev): ev is Record<string, unknown> => !!ev && typeof ev === "object",
  );
}

/** First `limit` scheduled/live events (deduped), matching Python's price_ids slice. */
export function priceableEventIds(
  events: readonly Record<string, unknown>[],
  limit: number = PRICE_IDS_PER_LEAGUE,
): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const ev of events) {
    const status = fixtureStatus(ev);
    if (status !== "scheduled" && status !== "live") continue;
    const eid = String(ev.eventId ?? "");
    if (!eid || seen.has(eid) || !/^-?\d+$/.test(eid)) continue;
    seen.add(eid);
    out.push(eid);
    if (out.length >= limit) break;
  }
  return out;
}

/** EMOP response items → (eventId, compact item JSON). Non-object entries ignored. */
export function extractEmopItems(data: unknown): Array<{ eventId: string; itemJson: string }> {
  if (!Array.isArray(data)) return [];
  const byEvent = new Map<string, string>();
  for (const item of data) {
    if (!item || typeof item !== "object") continue;
    const ev = (item as { event?: unknown }).event;
    if (!ev || typeof ev !== "object") continue;
    const eid = String((ev as { eventId?: unknown }).eventId ?? "");
    if (!eid) continue;
    byEvent.set(eid, JSON.stringify(item));
  }
  return [...byEvent.entries()].map(([eventId, itemJson]) => ({ eventId, itemJson }));
}

export function emopRequestBody(
  eventIds: readonly string[],
  rows: ReadonlyMap<string, { itemJson: string }>,
): string {
  const parts: string[] = [];
  for (const id of eventIds) {
    const row = rows.get(id);
    if (row) parts.push(row.itemJson);
  }
  return `[${parts.join(",")}]`;
}

// ── D1 cache helpers (never fatal) ────────────────────────────────────────

export interface CachedEventsRow {
  body: string;
  updatedMs: number;
}

export interface CachedEmopRow {
  itemJson: string;
  updatedMs: number;
}

export async function readEventsCache(db: D1Database, key: string): Promise<CachedEventsRow | null> {
  try {
    const row = await db
      .prepare("SELECT body, updated_ms FROM football_za_cache WHERE cache_key = ?")
      .bind(key)
      .first<{ body: string; updated_ms: number }>();
    if (!row || typeof row.body !== "string") return null;
    return { body: row.body, updatedMs: Number(row.updated_ms) || 0 };
  } catch (err) {
    console.error("football-za cache read failed", String(err));
    return null;
  }
}

export async function writeEventsRows(
  db: D1Database,
  rows: ReadonlyArray<{ cacheKey: string; body: string }>,
  nowMs: number,
): Promise<void> {
  if (!rows.length) return;
  const sql =
    "INSERT INTO football_za_cache (cache_key, body, updated_ms) VALUES (?, ?, ?) " +
    "ON CONFLICT(cache_key) DO UPDATE SET body = excluded.body, updated_ms = excluded.updated_ms";
  for (let i = 0; i < rows.length; i += 50) {
    const chunk = rows.slice(i, i + 50);
    const stmts = chunk.map((r) => db.prepare(sql).bind(r.cacheKey, r.body, nowMs));
    try {
      await db.batch(stmts);
    } catch (err) {
      console.error("football-za cache write failed", String(err));
    }
  }
}

export async function readEmopRows(
  db: D1Database,
  eventIds: readonly string[],
): Promise<Map<string, CachedEmopRow>> {
  const out = new Map<string, CachedEmopRow>();
  const unique = [...new Set(eventIds.filter(Boolean))];
  for (let i = 0; i < unique.length; i += 20) {
    const chunk = unique.slice(i, i + 20);
    const placeholders = chunk.map(() => "?").join(",");
    try {
      const res = await db
        .prepare(
          `SELECT event_id, item_json, updated_ms FROM football_za_emop WHERE event_id IN (${placeholders})`,
        )
        .bind(...chunk)
        .all<{ event_id: string; item_json: string; updated_ms: number }>();
      for (const row of res.results || []) {
        if (typeof row.item_json !== "string") continue;
        out.set(String(row.event_id), {
          itemJson: row.item_json,
          updatedMs: Number(row.updated_ms) || 0,
        });
      }
    } catch (err) {
      console.error("football-za emop read failed", String(err));
    }
  }
  return out;
}

export async function writeEmopRows(
  db: D1Database,
  rows: ReadonlyArray<{ eventId: string; itemJson: string }>,
  nowMs: number,
): Promise<void> {
  if (!rows.length) return;
  const sql =
    "INSERT INTO football_za_emop (event_id, item_json, updated_ms) VALUES (?, ?, ?) " +
    "ON CONFLICT(event_id) DO UPDATE SET item_json = excluded.item_json, updated_ms = excluded.updated_ms";
  const unique = new Map<string, string>();
  for (const row of rows) if (row.eventId && row.itemJson) unique.set(row.eventId, row.itemJson);
  const all = [...unique.entries()];
  for (let i = 0; i < all.length; i += 50) {
    const chunk = all.slice(i, i + 50);
    const stmts = chunk.map(([id, json]) => db.prepare(sql).bind(id, json, nowMs));
    try {
      await db.batch(stmts);
    } catch (err) {
      console.error("football-za emop write failed", String(err));
    }
  }
}

// ── Upstream fetches (run in the placed fetch handler) ────────────────────

export async function mapConcurrent<T, R>(
  items: readonly T[],
  limit: number,
  fn: (item: T, index: number) => Promise<R>,
): Promise<R[]> {
  const out = new Array<R>(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      out[index] = await fn(items[index], index);
    }
  };
  const workers = Array.from({ length: Math.min(Math.max(1, limit), items.length) }, () => worker());
  await Promise.all(workers);
  return out;
}

const UPSTREAM_TIMEOUT_MS = 25_000;
const UPSTREAM_CONCURRENCY = 4;

async function fetchUpstreamText(
  url: string,
  fetchImpl: typeof fetch,
  timeoutMs: number = UPSTREAM_TIMEOUT_MS,
): Promise<{ ok: boolean; status: number; body: string }> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetchImpl(url, {
      headers: ZA_FEED_HEADERS,
      signal: controller.signal,
    });
    const body = await res.text();
    return { ok: res.status === 200, status: res.status, body };
  } catch (err) {
    return { ok: false, status: 0, body: String(err) };
  } finally {
    clearTimeout(timer);
  }
}

interface EventsFetchResult {
  ok: boolean;
  status: number;
  body: string;
  events: Record<string, unknown>[];
  error?: string;
}

export async function fetchZaEvents(
  url: string,
  fetchImpl: typeof fetch = fetch,
): Promise<EventsFetchResult> {
  const res = await fetchUpstreamText(url, fetchImpl);
  if (!res.ok) {
    return { ok: false, status: res.status, body: res.body, events: [], error: `HTTP ${res.status}` };
  }
  let data: unknown;
  try {
    data = JSON.parse(res.body);
  } catch {
    return { ok: false, status: res.status, body: res.body, events: [], error: "invalid JSON" };
  }
  const validShape =
    Array.isArray(data) ||
    (!!data && typeof data === "object" && Array.isArray((data as { events?: unknown }).events));
  if (!validShape) {
    return { ok: false, status: res.status, body: res.body, events: [], error: "unexpected feed shape" };
  }
  return { ok: true, status: res.status, body: res.body, events: extractEvents(data) };
}

export interface EmopFetchResult {
  items: Map<string, string>;
  batches: number;
  failedBatches: number;
}

/** Fetch EMOP for `ids`, splitting into ≤20-id batches (the live upstream max). */
export async function fetchEmopForIds(
  ids: readonly string[],
  markets: readonly string[] = EMOP_MARKET_NAMES,
  fetchImpl: typeof fetch = fetch,
): Promise<EmopFetchResult> {
  const unique = [...new Set(ids.filter(Boolean))];
  const batches: string[][] = [];
  for (let i = 0; i < unique.length; i += EMOP_BATCH_SIZE) {
    batches.push(unique.slice(i, i + EMOP_BATCH_SIZE));
  }
  const items = new Map<string, string>();
  let failedBatches = 0;
  await mapConcurrent(batches, UPSTREAM_CONCURRENCY, async (batch) => {
    const res = await fetchUpstreamText(zaEmopUrl(batch, markets), fetchImpl);
    if (!res.ok) {
      failedBatches++;
      return;
    }
    let data: unknown;
    try {
      data = JSON.parse(res.body);
    } catch {
      failedBatches++;
      return;
    }
    if (!Array.isArray(data)) {
      failedBatches++;
      return;
    }
    for (const item of extractEmopItems(data)) items.set(item.eventId, item.itemJson);
  });
  return { items, batches: batches.length, failedBatches };
}

// ── Full refresh (placed handler / hourly cron) ───────────────────────────

export interface LeagueRefreshSummary {
  key: string;
  events: number;
  pricedIds: number;
  emopItems: number;
  error?: string;
}

export interface FootballZaRefreshSummary {
  ok: boolean;
  leagues: LeagueRefreshSummary[];
  events: number;
  emopItems: number;
  emopBatches: number;
  emopFailedBatches: number;
  ms: number;
}

/**
 * Refresh all six ZA league feeds and price the first 40 scheduled/live events
 * of each from the current (placed) invocation. Never throws on upstream/D1
 * failure; the summary reports which leagues made it.
 */
export async function refreshFootballZaAll(
  env: FootballZaEnv,
  deps: FootballZaDeps = {},
): Promise<FootballZaRefreshSummary> {
  const started = Date.now();
  const nowFn = deps.now ?? Date.now;
  const fetchImpl = deps.fetchImpl ?? fetch;

  const fetched = await mapConcurrent(ZA_LEAGUES, UPSTREAM_CONCURRENCY, async (league) => {
    const url = zaEventsUrl(league);
    const res = await fetchZaEvents(url, fetchImpl);
    return { league, url, res };
  });

  const eventsRows: Array<{ cacheKey: string; body: string }> = [];
  const leagueInfo = fetched.map(({ league, url, res }) => {
    if (res.ok) eventsRows.push({ cacheKey: eventsCacheKey(new URL(url)), body: res.body });
    return {
      league,
      ok: res.ok,
      error: res.error,
      events: res.events,
      ids: res.ok ? priceableEventIds(res.events, PRICE_IDS_PER_LEAGUE) : [],
    };
  });

  if (eventsRows.length) await writeEventsRows(env.DB, eventsRows, nowFn());

  const allPriceIds = [...new Set(leagueInfo.flatMap((info) => info.ids))];
  const emop = allPriceIds.length
    ? await fetchEmopForIds(allPriceIds, EMOP_MARKET_NAMES, fetchImpl)
    : { items: new Map<string, string>(), batches: 0, failedBatches: 0 };

  if (emop.items.size) {
    const rows = [...emop.items.entries()].map(([eventId, itemJson]) => ({ eventId, itemJson }));
    await writeEmopRows(env.DB, rows, nowFn());
  }

  const leagues: LeagueRefreshSummary[] = leagueInfo.map((info) => ({
    key: info.league.key,
    events: info.events.length,
    pricedIds: info.ids.length,
    emopItems: info.ids.filter((id) => emop.items.has(id)).length,
    ...(info.error ? { error: info.error } : {}),
  }));

  return {
    ok: leagues.some((l) => !l.error),
    leagues,
    events: leagues.reduce((n, l) => n + l.events, 0),
    emopItems: leagues.reduce((n, l) => n + l.emopItems, 0),
    emopBatches: emop.batches,
    emopFailedBatches: emop.failedBatches,
    ms: Math.max(0, nowFn() - started),
  };
}

interface EventsRefreshRow {
  body: string;
  updatedMs: number;
}

/** Refresh one league's events directly (used by the proxy on a cache miss).
 *  EMOP prices are fetched/stored by the EMOP proxy path (or the full hourly
 *  refresh) so a cold events miss doesn't block on 2 extra upstream calls. */
async function refreshLeagueAtTarget(
  target: URL,
  env: FootballZaEnv,
  deps: FootballZaDeps,
): Promise<EventsRefreshRow | null> {
  const nowFn = deps.now ?? Date.now;
  const fetchImpl = deps.fetchImpl ?? fetch;
  const res = await fetchZaEvents(target.toString(), fetchImpl);
  if (!res.ok) return null;
  const nowMs = nowFn();
  await writeEventsRows(env.DB, [{ cacheKey: eventsCacheKey(target), body: res.body }], nowMs);
  return { body: res.body, updatedMs: nowMs };
}

// ── /api/fetch-football-feed D1-backed resolution ─────────────────────────

const JSON_HEADERS = { "Content-Type": "application/json; charset=utf-8" } as const;

function ageHeader(nowMs: number, updatedMs: number): string {
  return String(Math.max(0, nowMs - updatedMs));
}

/** Detect live events so cached snapshots refresh faster during matches. */
function bodyHasLiveEvents(body: string): boolean {
  // Cheap string check before JSON parse; avoids parse on most cached rows.
  if (!body.includes('"isLive":true') && !body.includes('"isLive": true')) {
    // Also catch state-based live markers in Betway gameStateTimeScore.
    const lower = body.toLowerCase();
    if (!lower.includes('"state":"1st half"') && !lower.includes('"state": "1st half"')
      && !lower.includes('"state":"2nd half"') && !lower.includes('"state": "2nd half"')
      && !lower.includes('"state":"halftime"') && !lower.includes('"state": "halftime"')) {
      return false;
    }
  }
  try {
    const data = JSON.parse(body) as unknown;
    return extractEvents(data).some((ev) => fixtureStatus(ev) === "live");
  } catch {
    return false;
  }
}

async function resolveEventsTarget(
  target: URL,
  env: FootballZaEnv,
  deps: FootballZaDeps,
): Promise<FootballZaResponse | null> {
  const nowFn = deps.now ?? Date.now;
  const key = eventsCacheKey(target);
  const row = await readEventsCache(env.DB, key);
  const nowMs = nowFn();
  const ageMs = row ? nowMs - row.updatedMs : -1;
  const hasLive = !!row && ageMs >= 0 && ageMs <= FOOTBALL_ZA_FRESH_MS && bodyHasLiveEvents(row.body);
  const freshMs = hasLive ? FOOTBALL_ZA_LIVE_FRESH_MS : FOOTBALL_ZA_FRESH_MS;
  if (row && ageMs >= 0 && ageMs <= freshMs) {
    return {
      status: 200,
      body: row.body,
      headers: {
        ...JSON_HEADERS,
        "X-Cache": hasLive ? "HIT-D1-LIVE" : "HIT-D1",
        "X-D1-Age-Ms": ageHeader(nowMs, row.updatedMs),
      },
    };
  }

  const fresh = await refreshLeagueAtTarget(target, env, deps);
  if (fresh) {
    return {
      status: 200,
      body: fresh.body,
      headers: {
        ...JSON_HEADERS,
        "X-Cache": row ? "REFRESHED-D1" : "MISS-D1-REFRESHED",
      },
    };
  }

  if (row) {
    return {
      status: 200,
      body: row.body,
      headers: {
        ...JSON_HEADERS,
        "X-Cache": "STALE-D1",
        "X-D1-Age-Ms": ageHeader(nowFn(), row.updatedMs),
      },
    };
  }
  // No cache and refresh failed: let the existing proxy fallback path try.
  return null;
}

interface EmopRequest {
  eventIds: string[];
  marketNames: string[];
  standard: boolean;
}

export function parseEmopRequest(target: URL): EmopRequest {
  const eventIds: string[] = [];
  const seen = new Set<string>();
  for (const raw of target.searchParams.getAll("eventIds")) {
    const id = raw.trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    eventIds.push(id);
  }
  const marketNames = target.searchParams.getAll("marketNames");
  return { eventIds, marketNames, standard: isStandardEmopMarkets(marketNames) };
}

async function resolveEmopTarget(
  target: URL,
  env: FootballZaEnv,
  deps: FootballZaDeps,
): Promise<FootballZaResponse | null> {
  const request = parseEmopRequest(target);
  if (!request.eventIds.length || !request.standard) return null;
  if (request.eventIds.length > MAX_EMOP_IDS_PER_REQUEST) return null;

  const nowFn = deps.now ?? Date.now;
  const fetchImpl = deps.fetchImpl ?? fetch;
  const rows = await readEmopRows(env.DB, request.eventIds);
  const nowMs = nowFn();
  const staleIds = request.eventIds.filter((id) => {
    const row = rows.get(id);
    return !row || nowMs - row.updatedMs < 0 || nowMs - row.updatedMs > FOOTBALL_ZA_FRESH_MS;
  });

  let refreshed = 0;
  let failedBatches = 0;
  let refreshedIds = new Set<string>();
  if (staleIds.length) {
    const emop = await fetchEmopForIds(staleIds, EMOP_MARKET_NAMES, fetchImpl);
    failedBatches = emop.failedBatches;
    refreshedIds = new Set(emop.items.keys());
    if (emop.items.size) {
      refreshed = emop.items.size;
      const writeRows = [...emop.items.entries()].map(([eventId, itemJson]) => ({ eventId, itemJson }));
      await writeEmopRows(env.DB, writeRows, nowFn());
      const stamp = nowFn();
      for (const [eventId, itemJson] of emop.items) rows.set(eventId, { itemJson, updatedMs: stamp });
    }
  }

  const anyCached = request.eventIds.some((id) => rows.has(id));
  // Nothing refreshed, nothing cached: clear 502 instead of making the caller
  // wait through another upstream attempt in the generic proxy path.
  if (!refreshed && !anyCached) {
    if (failedBatches > 0) {
      return {
        status: 502,
        body: JSON.stringify({ error: "football_feed_proxy_failed", detail: "EMOP upstream unavailable" }),
        headers: { ...JSON_HEADERS, "X-Cache": "D1-EMOP-ERROR" },
      };
    }
    return {
      status: 200,
      body: "[]",
      headers: { ...JSON_HEADERS, "X-Cache": "EMPTY-D1-EMOP" },
    };
  }

  const body = emopRequestBody(request.eventIds, rows);
  // A stale row that could not be refreshed (failed batch or id omitted by a
  // 200 response) is still served as last-known-good, but flagged honestly.
  const staleServed = staleIds.some((id) => !refreshedIds.has(id) && rows.has(id));
  const ages = request.eventIds
    .map((id) => rows.get(id)?.updatedMs)
    .filter((v): v is number => typeof v === "number");
  const oldest = ages.length ? Math.min(...ages) : nowFn();
  const cacheState = staleServed
    ? "STALE-D1-EMOP"
    : refreshed > 0
      ? "REFRESHED-D1-EMOP"
      : "HIT-D1-EMOP";

  return {
    status: 200,
    body,
    headers: {
      ...JSON_HEADERS,
      "X-Cache": cacheState,
      "X-D1-Age-Ms": ageHeader(nowFn(), oldest),
    },
  };
}

/**
 * Resolve `/api/fetch-football-feed` for ZA Events / standard EMOP requests
 * from D1 (refreshing in the placed handler as needed). Returns null for other
 * targets or when the caller should fall through to the generic proxy path.
 */
export async function resolveFootballZaFeed(
  target: URL,
  env: FootballZaEnv,
  deps: FootballZaDeps = {},
): Promise<FootballZaResponse | null> {
  try {
    if (isZaEventsTarget(target)) return await resolveEventsTarget(target, env, deps);
    if (isZaEmopTarget(target)) return await resolveEmopTarget(target, env, deps);
    return null;
  } catch (err) {
    console.error("football-za feed resolve failed", String(err));
    return null;
  }
}

// ── Internal refresh route + scheduled trigger ────────────────────────────

function internalJson(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...JSON_HEADERS, "Cache-Control": "no-store" },
  });
}

/**
 * POST /internal/football-za-refresh — secret-protected, invoked by scheduled()
 * through the SELF service binding so the refresh runs in the placed colo.
 */
export async function handleFootballZaRefresh(
  request: Request,
  env: FootballZaEnv,
  deps: FootballZaDeps = {},
): Promise<Response> {
  if (request.method.toUpperCase() !== "POST") return internalJson({ error: "method_not_allowed" }, 405);
  const key = env.BACKEND_API_KEY || "";
  if (!key || request.headers.get("x-api-key") !== key) return internalJson({ error: "unauthorized" }, 401);
  const summary = await refreshFootballZaAll(env, deps);
  return internalJson(summary, summary.ok ? 200 : 502);
}

export function triggerFootballZaRefresh(
  env: FootballZaEnv,
  ctx: Pick<ExecutionContext, "waitUntil">,
): boolean {
  if (!env.SELF || !env.BACKEND_API_KEY) {
    console.error("football-za-cron skipped: SELF binding or BACKEND_API_KEY missing");
    return false;
  }
  ctx.waitUntil(
    env.SELF.fetch(FOOTBALL_INTERNAL_REFRESH_URL, {
      method: "POST",
      headers: {
        "x-api-key": env.BACKEND_API_KEY,
        "Content-Type": "application/json",
      },
    })
      .then(async (res) => {
        const text = await res.text();
        console.log("football-za-cron", res.status, text.slice(0, 600));
      })
      .catch((err: unknown) => console.error("football-za-cron failed", String(err))),
  );
  return true;
}
