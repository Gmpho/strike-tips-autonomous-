import assert from "node:assert/strict";
import test from "node:test";

import {
  EMOP_BATCH_SIZE,
  EMOP_MARKET_NAMES,
  FOOTBALL_INTERNAL_REFRESH_URL,
  FOOTBALL_ZA_FRESH_MS,
  MAX_FOOTBALL_TARGET_B64,
  ZA_LEAGUES,
  canonicalUrlKey,
  decodeFeedProxyTarget,
  emopRequestBody,
  eventsCacheKey,
  extractEmopItems,
  fetchEmopForIds,
  fixtureStatus,
  handleFootballZaRefresh,
  isStandardEmopMarkets,
  isZaEmopTarget,
  isZaEventsTarget,
  parseEmopRequest,
  priceableEventIds,
  refreshFootballZaAll,
  resolveFootballZaFeed,
  triggerFootballZaRefresh,
  zaEmopUrl,
  zaEventsUrl,
} from "./football-za.ts";

// ── In-memory D1 fake ─────────────────────────────────────────────────────

class FakeStmt {
  db: FakeD1;
  sql: string;
  args: unknown[];

  constructor(db: FakeD1, sql: string, args: unknown[] = []) {
    this.db = db;
    this.sql = sql;
    this.args = args;
  }

  bind(...args: unknown[]): FakeStmt {
    return new FakeStmt(this.db, this.sql, args);
  }

  async first<T>(): Promise<T | null> {
    const res = this.db.exec(this);
    return ((res.results[0] as T) ?? null);
  }

  async all<T>(): Promise<{ results: T[]; success: boolean }> {
    const res = this.db.exec(this);
    return { results: res.results as T[], success: true };
  }

  async run(): Promise<{ results: unknown[]; success: boolean }> {
    return this.db.exec(this);
  }
}

class FakeD1 {
  cache = new Map<string, { body: string; updated_ms: number }>();
  emop = new Map<string, { item_json: string; updated_ms: number }>();
  failWrites = false;
  failReads = false;
  writes = 0;

  prepare(sql: string): FakeStmt {
    return new FakeStmt(this, sql);
  }

  async batch(stmts: FakeStmt[]): Promise<unknown[]> {
    return stmts.map((stmt) => this.exec(stmt));
  }

  exec(stmt: FakeStmt): { results: unknown[]; success: boolean } {
    const sql = stmt.sql.replace(/\s+/g, " ").trim();
    if (sql.startsWith("SELECT body, updated_ms FROM football_za_cache")) {
      if (this.failReads) throw new Error("D1 read limit");
      const row = this.cache.get(String(stmt.args[0]));
      return {
        results: row ? [{ body: row.body, updated_ms: row.updated_ms }] : [],
        success: true,
      };
    }
    if (sql.startsWith("INSERT INTO football_za_cache")) {
      if (this.failWrites) throw new Error("D1 write limit");
      this.writes++;
      this.cache.set(String(stmt.args[0]), {
        body: String(stmt.args[1]),
        updated_ms: Number(stmt.args[2]),
      });
      return { results: [], success: true };
    }
    if (sql.startsWith("SELECT event_id, item_json, updated_ms FROM football_za_emop")) {
      if (this.failReads) throw new Error("D1 read limit");
      const rows = stmt.args
        .map((arg) => String(arg))
        .filter((id) => this.emop.has(id))
        .map((id) => ({
          event_id: id,
          item_json: this.emop.get(id)!.item_json,
          updated_ms: this.emop.get(id)!.updated_ms,
        }));
      return { results: rows, success: true };
    }
    if (sql.startsWith("INSERT INTO football_za_emop")) {
      if (this.failWrites) throw new Error("D1 write limit");
      this.writes++;
      this.emop.set(String(stmt.args[0]), {
        item_json: String(stmt.args[1]),
        updated_ms: Number(stmt.args[2]),
      });
      return { results: [], success: true };
    }
    throw new Error(`FakeD1 unexpected SQL: ${sql}`);
  }
}

function asDb(db: FakeD1): D1Database {
  return db as unknown as D1Database;
}

// ── Fetch fake helpers ────────────────────────────────────────────────────

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function encodeBase64Url(value: string): string {
  return Buffer.from(value, "utf8")
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function makeFetch(
  handler: (url: URL, callIndex: number) => Response | Promise<Response>,
): { fetchImpl: typeof fetch; calls: string[] } {
  const calls: string[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw =
      typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const url = new URL(raw);
    calls.push(url.toString());
    return await handler(url, calls.length - 1);
  }) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

/** League o: 100*o + 1..5 priceable, +6 finished, +7 postponed. */
function fixtureEvents(base: number): Record<string, unknown>[] {
  const events: Record<string, unknown>[] = [];
  for (let i = 1; i <= 4; i++) {
    events.push({ eventId: base + i, name: `Scheduled ${base + i}`, homeTeam: "A", awayTeam: "B" });
  }
  events.push({
    eventId: base + 5,
    name: `Live ${base + 5}`,
    homeTeam: "A",
    awayTeam: "B",
    isLive: true,
    gameStateTimeScore: { state: "2nd half" },
  });
  events.push({ eventId: base + 6, name: `Finished ${base + 6}`, isFinished: true });
  events.push({
    eventId: base + 7,
    name: `Postponed ${base + 7}`,
    gameStateTimeScore: { comments: "Postponed" },
  });
  return events;
}

function emopItem(eventId: string | number): Record<string, unknown> {
  return {
    markets: [{ marketId: "1", name: "[Win/Draw/Win]", marketTypeCName: "win-draw-win" }],
    outcomes: [],
    prices: [],
    event: { eventId: Number(eventId), name: `Event ${eventId}` },
  };
}

function leagueIndex(url: URL): number {
  const region = url.searchParams.get("regionId");
  const league = url.searchParams.get("leagueId");
  return ZA_LEAGUES.findIndex((l) => l.regionId === region && l.leagueId === league);
}

function refreshFetch(
  options: { failLeague?: string; failAll?: boolean; emptyEvents?: boolean } = {},
): ReturnType<typeof makeFetch> {
  return makeFetch((url) => {
    if (options.failAll) return jsonResponse({ error: "blocked" }, 403);
    if (isZaEventsTarget(url)) {
      const idx = leagueIndex(url);
      if (idx < 0) return jsonResponse({ error: "unknown league" }, 404);
      if (options.failLeague && ZA_LEAGUES[idx].key === options.failLeague) {
        return jsonResponse({ error: "blocked" }, 403);
      }
      return jsonResponse(options.emptyEvents ? [] : fixtureEvents((idx + 1) * 100));
    }
    if (isZaEmopTarget(url)) {
      const ids = url.searchParams.getAll("eventIds");
      return jsonResponse(ids.map((id) => emopItem(id)));
    }
    return jsonResponse({ error: "not found" }, 404);
  });
}

const NOW = 1_800_000_000_000;

// ── URL / cache-key / proxy-token helpers ─────────────────────────────────

test("all six ZA leagues match Python's region/league ids", () => {
  assert.deepEqual(
    ZA_LEAGUES.map((l) => [l.key, l.regionId, l.leagueId]),
    [
      ["PSL", "south-africa", "premiership"],
      ["EPL", "england", "premier-league"],
      ["UCL", "international-clubs", "uefa-champions-league"],
      ["LaLiga", "spain", "laliga"],
      ["SerieA", "italy", "serie-a"],
      ["Bundesliga", "germany", "bundesliga"],
    ],
  );
  // User-visible labels must stay neutral (no bookmaker/broadcaster branding).
  for (const league of ZA_LEAGUES) {
    assert.equal(/betway|espn/i.test(league.label), false);
  }
});

test("zaEventsUrl carries the exact Python query parameters", () => {
  const url = new URL(zaEventsUrl(ZA_LEAGUES[1]));
  assert.equal(url.origin + url.pathname, "https://feeds-za2.betwayafrica.com/br/_apis/sport/v1/FeedsEvent/Events");
  assert.deepEqual([...url.searchParams.entries()], [
    ["countryCode", "ZA"],
    ["sportId", "soccer"],
    ["regionId", "england"],
    ["leagueId", "premier-league"],
    ["skip", "0"],
    ["take", "100"],
  ]);
});

test("zaEmopUrl repeats eventIds and marketNames like Python's EMOP request", () => {
  const ids = Array.from({ length: 20 }, (_, i) => String(72000000 + i));
  const url = new URL(zaEmopUrl(ids));
  assert.equal(url.origin + url.pathname, "https://feeds-za2.betwayafrica.com/br/_apis/sport/v3/Feeds/EMOP");
  assert.deepEqual(url.searchParams.getAll("eventIds"), ids);
  assert.deepEqual(url.searchParams.getAll("marketNames"), [...EMOP_MARKET_NAMES]);
  assert.equal(url.searchParams.get("countryCode"), "ZA");
  assert.equal(url.searchParams.get("cultureCode"), "en-ZA");
  // Regression: a 20-id EMOP target is longer than the old 500-char `u` cap.
  const target = url.toString();
  assert.ok(target.length > 500);
  assert.ok(encodeBase64Url(target).length > 500);
});

test("canonicalUrlKey is order-independent for query parameters", () => {
  const a = new URL("https://feeds-za2.betwayafrica.com/br/_apis/sport/v1/FeedsEvent/Events?countryCode=ZA&regionId=england&leagueId=premier-league");
  const b = new URL("https://feeds-za2.betwayafrica.com/br/_apis/sport/v1/FeedsEvent/Events?leagueId=premier-league&regionId=england&countryCode=ZA");
  assert.equal(canonicalUrlKey(a), canonicalUrlKey(b));
  assert.equal(eventsCacheKey(a), eventsCacheKey(b));
  assert.ok(eventsCacheKey(a).startsWith("events:"));
  const c = new URL(zaEventsUrl(ZA_LEAGUES[0]));
  const d = new URL(zaEventsUrl(ZA_LEAGUES[1]));
  assert.notEqual(eventsCacheKey(c), eventsCacheKey(d));
});

test("decodeFeedProxyTarget keeps full long targets and rejects malformed input", () => {
  const ids = Array.from({ length: 20 }, (_, i) => String(72000000 + i));
  const target = zaEmopUrl(ids);
  const encoded = encodeBase64Url(target);
  assert.ok(encoded.length > 500);
  assert.equal(decodeFeedProxyTarget(encoded), target);
  // The old 500-char truncation turned 20-id EMOP batches into upstream 400s.
  assert.notEqual(decodeFeedProxyTarget(encoded.slice(0, 500)), target);
  assert.equal(decodeFeedProxyTarget("!!!not-base64!!!"), null);
  assert.equal(decodeFeedProxyTarget("A".repeat(MAX_FOOTBALL_TARGET_B64 + 1)), null);
  assert.equal(decodeFeedProxyTarget(""), null);
});

test("isStandardEmopMarkets only accepts the exact four standard markets", () => {
  assert.equal(isStandardEmopMarkets([...EMOP_MARKET_NAMES]), true);
  assert.equal(isStandardEmopMarkets([...EMOP_MARKET_NAMES].reverse()), true);
  assert.equal(isStandardEmopMarkets(EMOP_MARKET_NAMES.slice(0, 3)), false);
  assert.equal(isStandardEmopMarkets([...EMOP_MARKET_NAMES, "Correct Score"]), false);
  assert.equal(isStandardEmopMarkets(["Total Goals", "Total Goals", "Total Goals", "Total Goals"]), false);
  assert.equal(isStandardEmopMarkets([]), false);
});

test("parseEmopRequest keeps event order, dedupes ids and marks standard markets", () => {
  const target = new URL(zaEmopUrl(["3", "1", "3", "2"]));
  const parsed = parseEmopRequest(target);
  assert.deepEqual(parsed.eventIds, ["3", "1", "2"]);
  assert.deepEqual(parsed.marketNames, [...EMOP_MARKET_NAMES]);
  assert.equal(parsed.standard, true);
  const nonStd = parseEmopRequest(new URL(zaEmopUrl(["1"], ["[Win/Draw/Win]"])));
  assert.equal(nonStd.standard, false);
});

// ── Feed parsing ──────────────────────────────────────────────────────────

test("fixtureStatus mirrors Python's scheduled/live/finished/postponed rules", () => {
  assert.equal(fixtureStatus({}), "scheduled");
  assert.equal(fixtureStatus({ isLive: true }), "live");
  assert.equal(fixtureStatus({ gameStateTimeScore: { state: "2nd half" } }), "live");
  assert.equal(fixtureStatus({ isFinished: true }), "finished");
  assert.equal(fixtureStatus({ gameStateTimeScore: { comments: "Ended" } }), "finished");
  assert.equal(fixtureStatus({ isLive: true, gameStateTimeScore: { comments: "ended" } }), "finished");
  assert.equal(fixtureStatus({ gameStateTimeScore: { comments: "Postponed" } }), "postponed");
  assert.equal(fixtureStatus({ gameStateTimeScore: { state: "Match Ended" } }), "finished");
});

test("priceableEventIds keeps scheduled/live only, dedupes and caps at 40", () => {
  const events: Record<string, unknown>[] = [
    { eventId: 1 },
    { eventId: 2, isLive: true },
    { eventId: 3, isFinished: true },
    { eventId: 4, gameStateTimeScore: { comments: "Cancelled" } },
    { eventId: 1 },
    { eventId: "not-a-number" },
    { eventId: 5 },
  ];
  assert.deepEqual(priceableEventIds(events), ["1", "2", "5"]);

  const many = Array.from({ length: 45 }, (_, i) => ({ eventId: 1000 + i }));
  const capped = priceableEventIds(many);
  assert.equal(capped.length, 40);
  assert.equal(capped[0], "1000");
  assert.equal(capped[39], "1039");
});

test("extractEmopItems stores one compact JSON item per event id", () => {
  const items = extractEmopItems([
    { event: { eventId: 10 }, prices: [1] },
    { event: { eventId: "10" }, prices: [2] },
    { event: { eventId: 11 }, prices: [3] },
    { event: {} },
    "junk",
  ]);
  assert.equal(items.length, 2);
  assert.equal(items[0].eventId, "10");
  assert.deepEqual(JSON.parse(items[0].itemJson), { event: { eventId: "10" }, prices: [2] });
  assert.equal(items[1].eventId, "11");
});

test("emopRequestBody preserves requested order and omits missing ids", () => {
  const rows = new Map([
    ["1", { itemJson: '{"id":1}' }],
    ["2", { itemJson: '{"id":2}' }],
    ["3", { itemJson: '{"id":3}' }],
  ]);
  assert.equal(emopRequestBody(["3", "9", "1", "2"], rows), '[{"id":3},{"id":1},{"id":2}]');
  assert.equal(emopRequestBody(["9"], rows), "[]");
});

// ── Refresh ───────────────────────────────────────────────────────────────

test("refreshFootballZaAll fetches six leagues, stores events and prices all 30 ids", async () => {
  const db = new FakeD1();
  const { fetchImpl, calls } = refreshFetch();
  const summary = await refreshFootballZaAll({ DB: asDb(db) }, { fetchImpl, now: () => NOW });

  assert.equal(summary.ok, true);
  assert.equal(summary.leagues.length, 6);
  assert.equal(summary.events, 42);
  assert.equal(summary.emopItems, 30);
  assert.equal(summary.emopBatches, 2);
  assert.equal(summary.emopFailedBatches, 0);
  for (const league of summary.leagues) {
    assert.equal(league.error, undefined);
    assert.equal(league.events, 7);
    assert.equal(league.pricedIds, 5);
    assert.equal(league.emopItems, 5);
  }

  // 6 event fetches + 2 EMOP batches (30 unique price ids at 20/batch).
  assert.equal(calls.length, 8);
  const emopCalls = calls.filter((u) => isZaEmopTarget(new URL(u)));
  assert.equal(emopCalls.length, 2);
  const batchSizes = emopCalls
    .map((u) => new URL(u).searchParams.getAll("eventIds").length)
    .sort((a, b) => a - b);
  assert.deepEqual(batchSizes, [10, 20]);
  assert.ok(batchSizes.every((n) => n <= EMOP_BATCH_SIZE));

  // D1: one canonical events row per league, one item row per priceable id.
  assert.equal(db.cache.size, 6);
  assert.equal(db.emop.size, 30);
  for (const league of ZA_LEAGUES) {
    const key = eventsCacheKey(new URL(zaEventsUrl(league)));
    const row = db.cache.get(key);
    assert.ok(row, `missing cache row for ${league.key}`);
    assert.equal(row.updated_ms, NOW);
    assert.equal(JSON.parse(row.body).length, 7);
  }
  const emopIds = new Set<string>();
  for (const call of emopCalls) {
    for (const id of new URL(call).searchParams.getAll("eventIds")) emopIds.add(id);
  }
  for (let idx = 0; idx < 6; idx++) {
    const base = (idx + 1) * 100;
    for (let i = 1; i <= 5; i++) assert.ok(emopIds.has(String(base + i)));
    assert.equal(emopIds.has(String(base + 6)), false, "finished event must not be priced");
    assert.equal(emopIds.has(String(base + 7)), false, "postponed event must not be priced");
  }
  for (const row of db.emop.values()) assert.equal(row.updated_ms, NOW);
});

test("refreshFootballZaAll keeps other leagues when one league is blocked", async () => {
  const db = new FakeD1();
  const { fetchImpl } = refreshFetch({ failLeague: "PSL" });
  const summary = await refreshFootballZaAll({ DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(summary.ok, true);
  assert.equal(db.cache.size, 5);
  assert.equal(summary.events, 35);
  const psl = summary.leagues.find((l) => l.key === "PSL");
  assert.equal(psl?.error, "HTTP 403");
  assert.equal(psl?.events, 0);
  assert.equal(summary.leagues.filter((l) => !l.error).length, 5);
});

test("refreshFootballZaAll reports failure and writes nothing when all leagues are blocked", async () => {
  const db = new FakeD1();
  const { fetchImpl, calls } = refreshFetch({ failAll: true });
  const summary = await refreshFootballZaAll({ DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(summary.ok, false);
  assert.equal(summary.events, 0);
  assert.equal(summary.emopItems, 0);
  assert.equal(db.cache.size, 0);
  assert.equal(db.emop.size, 0);
  assert.equal(calls.length, 6); // no EMOP requests when no events came back
});

// ── EMOP fetch batching ───────────────────────────────────────────────────

test("fetchEmopForIds splits ids into ≤20 batches and merges items", async () => {
  const db = new FakeD1();
  const ids = Array.from({ length: 45 }, (_, i) => String(9000 + i));
  const { fetchImpl, calls } = makeFetch((url) => {
    assert.equal(url.searchParams.getAll("marketNames").length, 4);
    assert.equal(url.searchParams.get("cultureCode"), "en-ZA");
    const batch = url.searchParams.getAll("eventIds");
    return jsonResponse(batch.map((id) => emopItem(id)));
  });
  const result = await fetchEmopForIds(ids, EMOP_MARKET_NAMES, fetchImpl);
  assert.equal(result.batches, 3);
  assert.equal(result.failedBatches, 0);
  assert.equal(result.items.size, 45);
  assert.deepEqual(
    calls.map((u) => new URL(u).searchParams.getAll("eventIds").length).sort((a, b) => a - b),
    [5, 20, 20],
  );
  for (const id of ids) assert.ok(result.items.has(id));
  assert.equal(db.cache.size, 0);
});

test("fetchEmopForIds counts failed batches without dropping successful items", async () => {
  const ids = Array.from({ length: 45 }, (_, i) => String(9000 + i));
  const { fetchImpl } = makeFetch((url) => {
    const batch = url.searchParams.getAll("eventIds");
    if (batch.includes("9000")) return jsonResponse({ error: "blocked" }, 403);
    return jsonResponse(batch.map((id) => emopItem(id)));
  });
  const result = await fetchEmopForIds(ids, EMOP_MARKET_NAMES, fetchImpl);
  assert.equal(result.batches, 3);
  assert.equal(result.failedBatches, 1);
  assert.equal(result.items.size, 25);
});

// ── Proxy resolution: Events ──────────────────────────────────────────────

test("events proxy serves a fresh D1 row without touching upstream", async () => {
  const db = new FakeD1();
  const target = new URL(zaEventsUrl(ZA_LEAGUES[1]));
  const cached = JSON.stringify([{ eventId: 42, name: "Cached fixture" }]);
  db.cache.set(eventsCacheKey(target), { body: cached, updated_ms: NOW - 1000 });
  const { fetchImpl, calls } = makeFetch(() => {
    throw new Error("upstream must not be called for a fresh D1 hit");
  });
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.body, cached);
  assert.equal(res?.headers["X-Cache"], "HIT-D1");
  assert.equal(res?.headers["X-D1-Age-Ms"], "1000");
  assert.equal(calls.length, 0);
});

test("events proxy refreshes a stale row and stores new events (EMOP fetched separately)", async () => {
  const db = new FakeD1();
  const target = new URL(zaEventsUrl(ZA_LEAGUES[1]));
  const key = eventsCacheKey(target);
  const oldBody = JSON.stringify([{ eventId: 1, old: true }]);
  db.cache.set(key, { body: oldBody, updated_ms: NOW - FOOTBALL_ZA_FRESH_MS - 5000 });
  const newEvents = [{ eventId: 501, name: "New fixture" }, { eventId: 502, name: "Live", isLive: true }, { eventId: 503, isFinished: true }];
  const newBody = JSON.stringify(newEvents);
  const { fetchImpl, calls } = makeFetch((url) => {
    if (isZaEventsTarget(url)) return new Response(newBody, { status: 200 });
    throw new Error(`unexpected ${url}`);
  });
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.body, newBody);
  assert.equal(res?.headers["X-Cache"], "REFRESHED-D1");
  // Only the Events fetch — EMOP is priced by the EMOP proxy path/full refresh
  // so a cold events miss doesn't block on extra upstream calls.
  assert.equal(calls.length, 1);
  assert.equal(db.cache.get(key)?.body, newBody);
  assert.equal(db.cache.get(key)?.updated_ms, NOW);
  assert.equal(db.emop.size, 0);
});

test("events proxy falls back to stale D1 when upstream is blocked", async () => {
  const db = new FakeD1();
  const target = new URL(zaEventsUrl(ZA_LEAGUES[4]));
  const key = eventsCacheKey(target);
  const oldBody = JSON.stringify([{ eventId: 7, name: "Last good" }]);
  const oldTs = NOW - FOOTBALL_ZA_FRESH_MS - 12345;
  db.cache.set(key, { body: oldBody, updated_ms: oldTs });
  const { fetchImpl, calls } = makeFetch(() => jsonResponse({ error: "forbidden" }, 403));
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.body, oldBody);
  assert.equal(res?.headers["X-Cache"], "STALE-D1");
  assert.equal(res?.headers["X-D1-Age-Ms"], String(NOW - oldTs));
  assert.equal(db.cache.get(key)?.updated_ms, oldTs);
  assert.equal(calls.length, 1);
});

test("events proxy returns null (generic fallback) when cache is missing and upstream fails", async () => {
  const db = new FakeD1();
  const target = new URL(zaEventsUrl(ZA_LEAGUES[0]));
  const { fetchImpl } = makeFetch(() => jsonResponse({ error: "forbidden" }, 403));
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res, null);
});

test("events proxy still serves fresh upstream data when D1 is broken", async () => {
  const db = new FakeD1();
  db.failReads = true;
  db.failWrites = true;
  const target = new URL(zaEventsUrl(ZA_LEAGUES[2]));
  const newBody = JSON.stringify([{ eventId: 801, name: "Fresh" }]);
  const { fetchImpl } = makeFetch((url) => {
    if (isZaEventsTarget(url)) return new Response(newBody, { status: 200 });
    return jsonResponse(url.searchParams.getAll("eventIds").map((id) => emopItem(id)));
  });
  const originalError = console.error;
  console.error = () => {};
  try {
    const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
    assert.equal(res?.status, 200);
    assert.equal(res?.body, newBody);
    assert.equal(res?.headers["X-Cache"], "MISS-D1-REFRESHED");
  } finally {
    console.error = originalError;
  }
});

// ── Proxy resolution: EMOP ────────────────────────────────────────────────

function seedEmop(db: FakeD1, ids: string[], updatedMs: number, tag = "cached"): void {
  for (const id of ids) {
    db.emop.set(id, {
      item_json: JSON.stringify({ event: { eventId: Number(id) }, tag }),
      updated_ms: updatedMs,
    });
  }
}

test("EMOP proxy rebuilds a batch in requested order from fresh D1 rows", async () => {
  const db = new FakeD1();
  seedEmop(db, ["1", "2", "3"], NOW - 1000);
  const target = new URL(zaEmopUrl(["3", "1", "2"]));
  const { fetchImpl, calls } = makeFetch(() => {
    throw new Error("upstream must not be called for fresh EMOP rows");
  });
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.headers["X-Cache"], "HIT-D1-EMOP");
  const items = JSON.parse(res!.body) as Array<{ event: { eventId: number } }>;
  assert.deepEqual(items.map((it) => it.event.eventId), [3, 1, 2]);
  assert.equal(calls.length, 0);
});

test("EMOP proxy refreshes only stale/missing ids and keeps fresh ones", async () => {
  const db = new FakeD1();
  seedEmop(db, ["1"], NOW - FOOTBALL_ZA_FRESH_MS - 1000, "stale");
  seedEmop(db, ["2"], NOW - 1000, "fresh");
  const target = new URL(zaEmopUrl(["2", "1", "3"]));
  const { fetchImpl, calls } = makeFetch((url) => {
    assert.ok(isZaEmopTarget(url));
    const ids = url.searchParams.getAll("eventIds");
    assert.deepEqual(ids.sort(), ["1", "3"]);
    return jsonResponse(ids.map((id) => ({ event: { eventId: Number(id) }, tag: "new" })));
  });
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.headers["X-Cache"], "REFRESHED-D1-EMOP");
  assert.equal(calls.length, 1);
  const items = JSON.parse(res!.body) as Array<{ event: { eventId: number }; tag: string }>;
  assert.deepEqual(items.map((it) => it.event.eventId), [2, 1, 3]);
  assert.deepEqual(items.map((it) => it.tag), ["fresh", "new", "new"]);
  assert.equal(db.emop.get("1")?.updated_ms, NOW);
  assert.equal(db.emop.get("2")?.updated_ms, NOW - 1000);
  assert.equal(db.emop.get("3")?.updated_ms, NOW);
});

test("EMOP proxy serves stale rows when upstream fails", async () => {
  const db = new FakeD1();
  seedEmop(db, ["1"], NOW - FOOTBALL_ZA_FRESH_MS - 1000, "stale");
  const target = new URL(zaEmopUrl(["1", "2"]));
  const { fetchImpl } = makeFetch(() => jsonResponse({ error: "forbidden" }, 403));
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.headers["X-Cache"], "STALE-D1-EMOP");
  const items = JSON.parse(res!.body) as Array<{ event: { eventId: number }; tag: string }>;
  assert.equal(items.length, 1);
  assert.equal(items[0].event.eventId, 1);
  assert.equal(items[0].tag, "stale");
});

test("EMOP proxy returns 502 when upstream fails and nothing is cached", async () => {
  const db = new FakeD1();
  const target = new URL(zaEmopUrl(["1", "2"]));
  const { fetchImpl } = makeFetch(() => jsonResponse({ error: "forbidden" }, 403));
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 502);
  assert.equal(res?.headers["X-Cache"], "D1-EMOP-ERROR");
  assert.equal(JSON.parse(res!.body).error, "football_feed_proxy_failed");
});

test("EMOP proxy returns [] when upstream succeeds but has no markets for ids", async () => {
  const db = new FakeD1();
  const target = new URL(zaEmopUrl(["1"]));
  const { fetchImpl, calls } = makeFetch(() => jsonResponse([]));
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res?.status, 200);
  assert.equal(res?.body, "[]");
  assert.equal(calls.length, 1);
});

test("EMOP proxy bypasses D1 for non-standard market requests", async () => {
  const db = new FakeD1();
  seedEmop(db, ["1"], NOW - 1000);
  const target = new URL(zaEmopUrl(["1"], ["[Win/Draw/Win]"]));
  const { fetchImpl, calls } = makeFetch(() => jsonResponse([]));
  const res = await resolveFootballZaFeed(target, { DB: asDb(db) }, { fetchImpl, now: () => NOW });
  assert.equal(res, null);
  assert.equal(calls.length, 0);
});

// ── Internal refresh route auth + SELF trigger ────────────────────────────

test("internal refresh route enforces POST + x-api-key before fetching", async () => {
  const db = new FakeD1();
  const { fetchImpl, calls } = refreshFetch({ emptyEvents: true });
  const env = { DB: asDb(db), BACKEND_API_KEY: "secret-key" };
  const deps = { fetchImpl, now: () => NOW };

  const getRes = await handleFootballZaRefresh(
    new Request("https://striketips-mcp.internal/internal/football-za-refresh", {
      method: "GET",
      headers: { "x-api-key": "secret-key" },
    }),
    env,
    deps,
  );
  assert.equal(getRes.status, 405);

  const noKey = await handleFootballZaRefresh(
    new Request("https://striketips-mcp.internal/internal/football-za-refresh", { method: "POST" }),
    env,
    deps,
  );
  assert.equal(noKey.status, 401);

  const wrongKey = await handleFootballZaRefresh(
    new Request("https://striketips-mcp.internal/internal/football-za-refresh", {
      method: "POST",
      headers: { "x-api-key": "nope" },
    }),
    env,
    deps,
  );
  assert.equal(wrongKey.status, 401);
  assert.equal(calls.length, 0);

  const okRes = await handleFootballZaRefresh(
    new Request("https://striketips-mcp.internal/internal/football-za-refresh", {
      method: "POST",
      headers: { "x-api-key": "secret-key" },
    }),
    env,
    deps,
  );
  assert.equal(okRes.status, 200);
  const summary = await okRes.json();
  assert.equal(summary.ok, true);
  assert.equal(summary.leagues.length, 6);
  assert.equal(calls.length, 6);
  assert.equal(db.cache.size, 6);
});

test("internal refresh returns 502 when every league fetch is blocked", async () => {
  const db = new FakeD1();
  const { fetchImpl } = refreshFetch({ failAll: true });
  const env = { DB: asDb(db), BACKEND_API_KEY: "secret-key" };
  const res = await handleFootballZaRefresh(
    new Request("https://striketips-mcp.internal/internal/football-za-refresh", {
      method: "POST",
      headers: { "x-api-key": "secret-key" },
    }),
    env,
    { fetchImpl, now: () => NOW },
  );
  assert.equal(res.status, 502);
  assert.equal((await res.json()).ok, false);
});

test("triggerFootballZaRefresh calls SELF.fetch on the internal route with the API key", async () => {
  const db = new FakeD1();
  let seenUrl = "";
  let seenInit: RequestInit | undefined;
  const self = {
    fetch: async (input: RequestInfo | URL, init?: RequestInit) => {
      seenUrl = String(input);
      seenInit = init;
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    },
  } as unknown as Fetcher;
  let waited: Promise<unknown> | null = null;
  const ctx = {
    waitUntil(promise: Promise<unknown>) {
      waited = promise;
    },
  };
  const env = { DB: asDb(db), BACKEND_API_KEY: "secret-key", SELF: self };
  assert.equal(triggerFootballZaRefresh(env, ctx), true);
  assert.equal(seenUrl, FOOTBALL_INTERNAL_REFRESH_URL);
  assert.equal(seenInit?.method, "POST");
  assert.equal(new Headers(seenInit?.headers).get("x-api-key"), "secret-key");
  await waited;
});

test("triggerFootballZaRefresh skips safely when the SELF binding is missing", () => {
  const db = new FakeD1();
  let waited = false;
  const ctx = {
    waitUntil() {
      waited = true;
    },
  };
  const originalError = console.error;
  console.error = () => {};
  try {
    assert.equal(triggerFootballZaRefresh({ DB: asDb(db), BACKEND_API_KEY: "secret-key" }, ctx), false);
    assert.equal(waited, false);
  } finally {
    console.error = originalError;
  }
});
