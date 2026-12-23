import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import {
  WebStandardStreamableHTTPServerTransport,
} from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js";
import { z } from "zod";
import { racingKnowledge, searchKnowledge, getKnowledge, getTrackKnowledge, listKnowledgePaths, listTrackPaths } from "./generated/racing-knowledge";
import { cronFetchBetway, cronFetchSportyBet, RAW_CURSOR_KEY, RAW_SLOTS } from "./betway-cron";
import { createTrafficFetcher } from "./betway-traffic";
import { BETFAIR_FORM_KEY, cronFetchBetfairForm } from "./betfair-form";
import { RACING_ODDS_KEY, cronFetchRacingOdds } from "./racing-odds";
import {
  FOOTBALL_INTERNAL_REFRESH_PATH,
  decodeFeedProxyTarget,
  handleFootballZaRefresh,
  resolveFootballZaFeed,
  triggerFootballZaRefresh,
} from "./football-za";

// The cron's colo is refused by Betway; HUD requests arrive at a colo that
// answers 200. Refresh from that traffic instead, in the background.
const triggerBetwayTrafficFetch = createTrafficFetcher({
  fetchBetway: (env) => cronFetchBetway(env),
  log: (line) => console.log(line),
});

// Betfair SA form (gear/age/owner/claims) is behind a Cloudflare challenge on
// Modal datacenter egress. Fetch it from the request colo instead; the cron
// enforces its own 55-minute gap, so this only decides *when* to try.
const triggerBetfairFormFetch = createTrafficFetcher({
  fetchBetway: async (env) => {
    const r = await cronFetchBetfairForm(env);
    return { ok: r.ok, daily: 0, fetched: r.fetched, failed: r.failed, slots: [], next: r.cursor };
  },
  log: (line) => console.log(line.replace("betway-traffic-fetch", "betfair-form-fetch")),
  minGapMs: 5 * 60_000,
});

// Racing-Odds.com answers Modal with a bare 403, so its racecards ride the same
// edge bridge. The cron carries its own 10-minute throttle.
const triggerRacingOddsFetch = createTrafficFetcher({
  fetchBetway: async (env) => {
    const r = await cronFetchRacingOdds(env);
    return { ok: r.ok, daily: 0, fetched: r.details, failed: 0, slots: [], next: r.cursor };
  },
  log: (line) => console.log(line.replace("betway-traffic-fetch", "racing-odds-fetch")),
  minGapMs: 5 * 60_000,
});

export interface Env {
  BACKEND_API_URL: string;
  BACKEND_API_KEY: string;
  SEARCH_API_KEY?: string;
  TAVILY_API_KEY?: string;
  EXA_API_KEY?: string;
  DB: D1Database;
  ODDS_KV: KVNamespace;
  /** Service binding to this Worker; lets scheduled() reach the placed fetch(). */
  SELF?: Fetcher;
}

// ── Security helpers ────────────────────────────────────────────────

const MAX_STR = 500;

function isAuthorized(request: Request, env: Env): boolean {
  return !!env.BACKEND_API_KEY && request.headers.get("x-api-key") === env.BACKEND_API_KEY;
}

// The live host is Cloudflare Pages. The Vercel project is retired (Nov-2026);
// its origins were the fallback here, so a browser on an unknown origin was
// told to allow vercel.app and then blocked anyway — a CORS error pointing at
// a host that serves nothing.
const PRIMARY_ORIGIN = "https://strike-tips-hud.pages.dev";

const ALLOWED_ORIGINS = new Set([
  PRIMARY_ORIGIN,
  "http://localhost:3000",
  "http://localhost:5173",
]);

// In-memory edge cache to prevent Betway rate limits on rapid repeated calls
const betwayMemoryCache = new Map<string, { body: string; status: number; contentType: string; expiresAt: number }>();

// Last-known-good card, shared across isolates via the Cache API.
//
// The in-memory map above is per-isolate: a success in one colo is invisible
// to the next attempt in another, which is exactly how the monitor ended up
// logging five 403s in a row while a sibling isolate had a good body seconds
// earlier. `caches.default` is per-colo but shared by every isolate in it, so
// one success covers the whole colo and a challenged isolate can serve the
// last good prices instead of a Cloudflare challenge.
const LAST_GOOD_TTL_SECS = 30 * 60;
const LAST_GOOD_CACHE_NAME = "striketips-betway-lastgood";

// `caches.default` collides with lib.dom's CacheStorage typings in this
// project, so open a named cache instead — same API, same runtime behaviour.
async function openLastGoodCache() {
  try {
    return await caches.open(LAST_GOOD_CACHE_NAME);
  } catch {
    return null; // Cache API unavailable (local dev) — degrade to upstream
  }
}

function lastGoodRequest(cacheKey: string): Request {
  // Synthetic URL: the Cache API keys on the request, not on a real host.
  return new Request(`https://striketips-cache.local/lastgood/${encodeURIComponent(cacheKey)}`);
}

async function readLastGood(
  cacheKey: string,
): Promise<{ body: string; contentType: string; ageMs: number } | null> {
  try {
    const cache = await openLastGoodCache();
    if (!cache) return null;
    const hit = await cache.match(lastGoodRequest(cacheKey));
    if (!hit) return null;
    const body = await hit.text();
    if (!body || body.length < 50) return null;
    const storedAt = Number(hit.headers.get("X-Stored-At") || "0");
    return {
      body,
      contentType: hit.headers.get("Content-Type") || "application/json",
      // Unknown age is treated as stale, not fresh — it still works as the
      // last-good fallback, but never short-circuits the upstream fetch.
      ageMs: storedAt ? Date.now() - storedAt : Number.MAX_SAFE_INTEGER,
    };
  } catch {
    return null;
  }
}

async function writeLastGood(cacheKey: string, body: string, contentType: string): Promise<void> {
  try {
    const cache = await openLastGoodCache();
    if (!cache) return;
    await cache.put(
      lastGoodRequest(cacheKey),
      new Response(body, {
        status: 200,
        headers: {
          "Content-Type": contentType,
          "X-Stored-At": String(Date.now()),
          // A card older than this is only useful as a challenge fallback.
          "Cache-Control": `public, max-age=${LAST_GOOD_TTL_SECS}`,
        },
      }),
    );
  } catch {
    // Never fail the request because the cache layer failed.
  }
}


function corsHeaders(request: Request): Record<string, string> {
  const origin = request.headers.get("Origin") || "";
  const allow = ALLOWED_ORIGINS.has(origin) ? origin : PRIMARY_ORIGIN;
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, x-api-key, X-API-KEY, Authorization",
    "Access-Control-Max-Age": "86400",
    "Cross-Origin-Resource-Policy": "cross-origin",
    "Vary": "Origin",
  };
}

function json(data: unknown, status = 200, request?: Request): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json", ...(request ? corsHeaders(request) : { "Access-Control-Allow-Origin": PRIMARY_ORIGIN }) },
  });
}

function error(msg: string, status = 400, request?: Request): Response {
  return json({ error: msg }, status, request);
}

function getNum(search: URLSearchParams, key: string): number | null {
  const v = search.get(key);
  if (v === null) return null;
  const n = Number(v);
  return isNaN(n) ? null : n;
}

function getStr(search: URLSearchParams, key: string): string | null {
  const v = search.get(key);
  if (v === null) return null;
  return v.slice(0, MAX_STR);
}

// ── PURE FUNCTIONS (shared between REST + MCP) ──────────────────────

function calcEdge(odds: number, prob: number) {
  const implied = 1.0 / odds;
  const edge = prob - implied;
  return {
    implied_probability: Math.round(implied * 10000) / 10000,
    mathematical_edge: Math.round(edge * 10000) / 10000,
    has_value_advantage: edge >= 0.05,
  };
}

function calcKelly(odds: number, prob: number, bankroll: number) {
  const b = odds - 1.0;
  const p = prob;
  const q = 1.0 - p;
  const kelly = b > 0 ? 0.5 * ((b * p - q) / b) : 0.0;
  const stake_percent = Math.min(Math.max(0.0, kelly), 0.05);
  return {
    stake_percentage_allocation: Math.round(stake_percent * 10000) / 10000,
    suggested_stake_zar: Math.round(bankroll * stake_percent * 100) / 100,
    governance_ceiling_tripped: kelly > 0.05,
  };
}

function checkCircuit(dailyLoss: number, peak: number, current: number) {
  const drawdown = ((peak - current) / peak) * 100.0;
  const halted = dailyLoss >= 20.0 || drawdown >= 50.0;
  return {
    daily_loss_percentage: Math.round(dailyLoss * 100) / 100,
    drawdown_percentage: Math.round(drawdown * 100) / 100,
    circuit_breaker_tripped: halted,
    operational_status: halted ? "HALTED" : "OPERATIONAL",
  };
}

function runBayesian(wins: number, bets: number, prior: number) {
  if (bets < wins) return { error: "total_bets must be >= historical_wins" };
  const alpha_prior = prior * 10.0;
  const beta_prior = (1.0 - prior) * 10.0;
  const post_alpha = alpha_prior + wins;
  const post_beta = beta_prior + (bets - wins);
  return {
    calibrated_probability_prior: Math.round((post_alpha / (post_alpha + post_beta)) * 10000) / 10000,
    sample_weight_confidence: post_alpha + post_beta,
  };
}

function scanKeywords(text: string) {
  const keywords = ["scratch", "market mover", "heavy rain", "change of jockey", "non-runner", "going", "withdrawn"];
  const detected = keywords.filter((kw) => text.toLowerCase().includes(kw));
  return { extracted_context_flags: detected };
}

function evaluateRace(track: string, raceNumber: number) {
  return {
    track: track.toLowerCase(),
    race_number: raceNumber,
    endpoint: `/api/racing/evaluate/${track}/${raceNumber}`,
    status: "ANALYSIS_COMPLETE",
  };
}

function verifyRaceCard(track: string, runners: number) {
  const valid = runners >= 3;
  return {
    track: track.toLowerCase(),
    total_verified_runners: valid ? runners : 0,
    sanity_check_passed: valid,
    action: valid ? "NONE" : "TRIGGER_RECOVERY",
  };
}

function triggerPatch(selector: string) {
  return {
    broken_node: selector.slice(0, 200),
    generated_patch: "div.runner-name-container > span",
    status: "PATCH_RELOADED",
  };
}

// ── D1 / KV HELPERS (parameterized queries + LIKE escape) ──────────

function escapeLike(s: string): string {
  return s.replace(/[%_\\]/g, "\\$&");
}

async function searchFormInsights(db: D1Database, track: string, runnerName: string) {
  const searchTerm = `%${escapeLike(runnerName.slice(0, 100))}%`;
  const trackFilter = track ? escapeLike(track.toLowerCase().slice(0, 100)) : "";
  const { results } = await db.prepare(
    `SELECT id, horse, content, type, track, race_number, date, metadata_json, created_at
     FROM form_insights
     WHERE (LOWER(track) = ?1 OR ?1 = '')
       AND (LOWER(horse) LIKE ?2 OR content LIKE ?2)
     ORDER BY created_at DESC
     LIMIT 20`,
  ).bind(trackFilter, searchTerm).all();
  return results || [];
}

async function getOddsSnapshot(kv: KVNamespace, track: string, raceNumber: number) {
  // Single-put design: filter the full snapshot in code (per-event keys
  // were removed — their fan-out exhausted the KV daily write quota).
  const full = await kv.get("odds:full_snapshot", "text");
  if (!full) return { note: "No cached odds for this race" };
  try {
    const body = JSON.parse(full) as { events?: Record<string, Record<string, unknown>> };
    const events = body.events || {};
    const t = track.toLowerCase();
    for (const event of Object.values(events)) {
      const course = String(event.course || event.en || "").toLowerCase();
      const num = Number(event.raceNumber) || 0;
      if (num === raceNumber && (course.includes(t) || t.includes(course.split(":").pop()?.trim() || ""))) {
        return event;
      }
    }
    return { note: "No cached odds for this race" };
  } catch { return { error: "corrupted cache" }; }
}

async function ingestOdds(kv: KVNamespace, track: string, raceNumber: number, data: string) {
  const key = `odds:${track.toLowerCase().slice(0, 100)}:${raceNumber}`;
  await kv.put(key, data.slice(0, 100000), { expirationTtl: 180 });
}

interface InsightBody {
  doc_id: string; horse: string; content: string;
  type?: string; track?: string; race_number?: number; date?: string;
  metadata?: Record<string, unknown>;
}
async function ingestInsight(db: D1Database, body: InsightBody) {
  await db.prepare(
    `INSERT OR REPLACE INTO form_insights (doc_id, horse, content, type, track, race_number, date, metadata_json)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)`,
  ).bind(
    body.doc_id.slice(0, 200), body.horse.slice(0, 200), body.content.slice(0, 10000),
    body.type?.slice(0, 50) || "form_insight", body.track?.slice(0, 100) || null,
    body.race_number || null, body.date?.slice(0, 20) || null,
    JSON.stringify(body.metadata || {}).slice(0, 5000),
  ).run();
}

// Two independent odds writers share this Worker: Modal (datacenter IP,
// periodically blocked by Betway) and the home-network monitor (usually
// accepted). Keep them under separate keys and serve the newest card, so a
// blocked Modal cycle can never overwrite a good home snapshot — or vice
// versa when the home machine is off.
const SNAPSHOT_KEYS = ["odds:full_snapshot", "odds:full_snapshot_home"] as const;

function snapshotStamp(parsed: { timestamp?: unknown }): number {
  // Backend stamps naive UTC; Date.parse would treat it as browser-local.
  if (typeof parsed.timestamp !== "string") return NaN;
  const raw = parsed.timestamp;
  return Date.parse(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw) ? raw : `${raw}Z`);
}

async function freshestSnapshot(kv: KVNamespace): Promise<string | null> {
  let best: string | null = null;
  let bestTs = -Infinity;
  for (const key of SNAPSHOT_KEYS) {
    try {
      const raw = await kv.get(key, "text");
      if (!raw) continue;
      const parsed = JSON.parse(raw) as { timestamp?: unknown };
      const stamp = snapshotStamp(parsed);
      const ts = Number.isFinite(stamp) ? stamp : 0;
      if (ts >= bestTs) {
        bestTs = ts;
        best = raw;
      }
    } catch {
      // Corrupt entry must never hide a good one.
    }
  }
  return best;
}

// ── Free-tier web search cascade ─────────────────────────────────────

const SEARCH_BUDGETS: Record<string, number> = { tavily: 1000, exa: 1400 };

async function searchBudget(env: Env): Promise<Record<string, number>> {
  const d = new Date();
  const key = `search:budget:${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  try {
    return (await env.ODDS_KV.get(key, "json") as Record<string, number>) || {};
  } catch {
    return {};
  }
}

async function spendBudget(env: Env, provider: string): Promise<void> {
  const d = new Date();
  const key = `search:budget:${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  try {
    const cur = await searchBudget(env);
    cur[provider] = (cur[provider] || 0) + 1;
    await env.ODDS_KV.put(key, JSON.stringify(cur), { expirationTtl: 33 * 86400 });
  } catch {
    /* budget tracking is best-effort; never block search */
  }
}

interface SearchHit { title: string; url: string; snippet: string }

async function webSearchCascade(query: string, env: Env): Promise<object> {
  const q = `${query} horse racing`;
  const used = await searchBudget(env);

  // 1. Tavily — direct answers + clean text.
  if (env.TAVILY_API_KEY && (used.tavily || 0) < SEARCH_BUDGETS.tavily) {
    try {
      const resp = await fetch("https://api.tavily.com/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: env.TAVILY_API_KEY, query: q, max_results: 5, include_answer: false }),
      });
      if (resp.ok) {
        const data = await resp.json() as { results?: Array<{ title: string; url: string; content: string }> };
        const results: SearchHit[] = (data.results || []).slice(0, 5).map(r => ({ title: r.title, url: r.url, snippet: (r.content || "").slice(0, 300) }));
        await spendBudget(env, "tavily");
        return { query, provider: "tavily", count: results.length, results };
      }
    } catch {
      /* fall through */
    }
  }

  // 2. Exa — semantic search (patterns, profiles, PDF sheets).
  if (env.EXA_API_KEY && (used.exa || 0) < SEARCH_BUDGETS.exa) {
    try {
      const resp = await fetch("https://api.exa.ai/search", {
        method: "POST",
        headers: { "Content-Type": "application/json", "x-api-key": env.EXA_API_KEY },
        body: JSON.stringify({ query: q, numResults: 5 }),
      });
      if (resp.ok) {
        const data = await resp.json() as { results?: Array<{ title: string; url: string; text: string }> };
        const results: SearchHit[] = (data.results || []).slice(0, 5).map(r => ({ title: r.title, url: r.url, snippet: (r.text || "").slice(0, 300) }));
        await spendBudget(env, "exa");
        return { query, provider: "exa", count: results.length, results };
      }
    } catch {
      /* fall through */
    }
  }

  // 3. Brave — legacy keyed path, no budget meter (paid key assumed).
  if (env.SEARCH_API_KEY) {
    try {
      const resp = await fetch(
        `https://api.search.brave.com/res/v1/web/search?q=${encodeURIComponent(q)}&count=5`,
        { headers: { "Accept": "application/json", "Accept-Encoding": "gzip", "X-Subscription-Token": env.SEARCH_API_KEY } },
      );
      if (resp.ok) {
        const data = await resp.json() as { web?: { results?: Array<{ title: string; url: string; description: string }> } };
        const results: SearchHit[] = data.web?.results?.slice(0, 5).map(r => ({ title: r.title, url: r.url, snippet: r.description })) || [];
        return { query, provider: "brave", count: results.length, results };
      }
    } catch {
      /* fall through */
    }
  }

  return { query, provider: "none", count: 0, results: [], error: "Web search unavailable (free-tier budgets exhausted and no Brave key). Set TAVILY_API_KEY / EXA_API_KEY secrets to enable." };
}

// ── ROUTE HANDLERS ──────────────────────────────────────────────────

async function handleGET(request: Request, url: URL, env: Env, ctx?: ExecutionContext): Promise<Response> {
  const { pathname, searchParams: q } = url;
  const path = pathname.toLowerCase();

  try {
    if (path === "/api/edge" || path === "/api/calculate-edge") {
      const odds = getNum(q, "decimal_odds");
      const prob = getNum(q, "estimated_prob");
      if (!odds || !prob) return error("decimal_odds and estimated_prob required");
      return json(calcEdge(odds, prob));
    }

    if (path === "/api/kelly" || path === "/api/calculate-max-position") {
      const odds = getNum(q, "decimal_odds");
      const prob = getNum(q, "estimated_prob");
      const bankroll = getNum(q, "total_bankroll");
      if (!odds || !prob || !bankroll) return error("decimal_odds, estimated_prob, total_bankroll required");
      return json(calcKelly(odds, prob, bankroll));
    }

    if (path === "/api/circuit" || path === "/api/check-circuit-breakers") {
      const loss = getNum(q, "current_daily_loss");
      const peak = getNum(q, "peak_historical_bankroll");
      const current = getNum(q, "current_bankroll");
      if (loss === null || !peak || !current) return error("current_daily_loss, peak_historical_bankroll, current_bankroll required");
      return json(checkCircuit(loss, peak, current));
    }

    if (path === "/api/bayesian" || path === "/api/run-bayesian-calibration") {
      const wins = getNum(q, "historical_wins");
      const bets = getNum(q, "total_bets");
      const prior = getNum(q, "initial_prior");
      if (wins === null || bets === null || prior === null) return error("historical_wins, total_bets, initial_prior required");
      return json(runBayesian(wins, bets, prior));
    }

    if (path === "/api/keywords" || path === "/api/scan-semantic-keywords") {
      const text = getStr(q, "raw_user_prompt") || getStr(q, "text") || "";
      if (!text) return error("raw_user_prompt or text required");
      return json(scanKeywords(text));
    }

    if (path === "/api/evaluate" || path === "/api/evaluate-race-matrix") {
      const track = getStr(q, "track");
      const raceNum = getNum(q, "race_number");
      if (!track || !raceNum) return error("track and race_number required");
      return json(evaluateRace(track, raceNum));
    }

    if (path === "/api/verify-card" || path === "/api/verify-race-card-array") {
      const track = getStr(q, "track");
      const runners = getNum(q, "total_scraped_runners");
      if (!track || runners === null) return error("track and total_scraped_runners required");
      return json(verifyRaceCard(track, runners));
    }

    if (path === "/api/patch-html" || path === "/api/trigger-tab-html-patch") {
      const selector = getStr(q, "broken_selector");
      if (!selector) return error("broken_selector required");
      return json(triggerPatch(selector));
    }

    if (path === "/api/racing/form" || path === "/api/search-past-races") {
      const track = getStr(q, "track") || "";
      const runner = getStr(q, "runner_name") || getStr(q, "runner") || "";
      if (!runner) return error("runner_name required");
      const results = await searchFormInsights(env.DB, track, runner);
      return json({ query: { track, runner_name: runner }, count: results.length, results });
    }

    if (path === "/api/racing/odds" || path === "/api/fetch-live-odds-stream") {
      const track = getStr(q, "track");
      const raceNum = getNum(q, "race_number");
      if (track && raceNum) {
        const data = await getOddsSnapshot(env.ODDS_KV, track, raceNum);
        return json(data);
      }
      // Return full snapshot when no specific track/race. Two writers exist:
      // Modal (often blocked by Betway) and the home-network monitor (works).
      // Serve whichever card is actually newer, never a fixed priority.
      const full = await freshestSnapshot(env.ODDS_KV);
      // Betway refuses the cron's colo but accepts this request's colo (JNB).
      // Piggyback a rate-limited raw fetch on HUD polling; it writes the same
      // betway:raw:* keys the Modal reader already consumes. Never awaited.
      //
      // This MUST run before the empty-card return. 12 Dec 2026: the Modal
      // cycle published nothing, its 5-minute KV card expired, and every HUD
      // poll took the early return below — so the one refresh that could have
      // refilled the bridge never fired and the board stayed empty all
      // morning. An empty KV is exactly when the fetch matters most.
      if (ctx) {
        const colo = String(
          (request as Request & { cf?: { colo?: string } }).cf?.colo || "",
        );
        triggerBetwayTrafficFetch(env, ctx, colo);
        triggerBetfairFormFetch(env, ctx, colo);
        triggerRacingOddsFetch(env, ctx, colo);
      }
      if (!full) return json({ note: "No snapshot available" });
      try {
        const parsed = JSON.parse(full) as Record<string, unknown>;
        const stamp = snapshotStamp(parsed as { timestamp?: unknown });
        // A 30-minute home card outlives short Docker stops; label its real
        // age so the HUD shows the quiet "prices Xm old" chip, not a card
        // that pretends to be live.
        if (Number.isFinite(stamp) && Date.now() - stamp > 5 * 60 * 1000) {
          parsed.stale = true;
          parsed.stale_since = parsed.timestamp;
        }
        parsed.snapshot_source = "worker";
        return json(parsed);
      } catch { return json({ error: "corrupted snapshot" }); }
    }

    // Diagnostics for the Cloudflare-side Betway cron: proves the fetch is
    // landing without exposing the parked payloads.
    if (path === "/api/betway/raw-meta") {
      if (!isAuthorized(request, env)) return json({ error: "unauthorized" }, 401);
      const cursor = await env.ODDS_KV.get(RAW_CURSOR_KEY, "json");
      const slots: { slot: number; ts: string | null; events: number }[] = [];
      for (let i = 0; i < RAW_SLOTS; i++) {
        const raw = await env.ODDS_KV.get(`betway:raw:slot:${i}`, "json") as
          { ts?: string; events?: Record<string, unknown> } | null;
        if (!raw) continue;
        slots.push({ slot: i, ts: raw.ts || null, events: Object.keys(raw.events || {}).length });
      }
      return json({ cursor, slots });
    }

    if (path === "/api/betfair/form") {
      // Raw bridge payload; Modal parses it with BetfairSA._parse_market.
      const raw = await env.ODDS_KV.get(BETFAIR_FORM_KEY, "text");
      if (!raw) return json({ note: "No Betfair form snapshot" });
      return new Response(raw, {
        headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
      });
    }

    if (path === "/api/racing-odds/pages") {
      // Same bridge, HTML payloads. Return the manifest by default so the
      // ~800 KB of racecards only travels when asked for explicitly.
      const raw = await env.ODDS_KV.get(RACING_ODDS_KEY, "text");
      if (!raw) return json({ note: "No racing-odds snapshot" });
      if (url.searchParams.get("full") !== "1") {
        try {
          const parsed = JSON.parse(raw) as {
            ts?: string;
            pages?: Record<string, string>;
            cursor?: number;
            error?: string;
          };
          const pages = parsed.pages || {};
          return json({
            ts: parsed.ts || null,
            cursor: parsed.cursor ?? null,
            error: parsed.error ?? null,
            count: Object.keys(pages).length,
            paths: Object.keys(pages).slice(0, 40),
            bytes: Object.values(pages).reduce((n, p) => n + p.length, 0),
          });
        } catch {
          return json({ note: "Unparsable racing-odds snapshot" });
        }
      }
      return new Response(raw, {
        headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
      });
    }

    if (path === "/api/racing/odds-hash") {
      // Hash-first HUD polling is the normal steady state, so this endpoint
      // MUST also piggyback the colo-sensitive refresh. 17 Dec 2026: KV was
      // empty, the HUD only ever asked for the hash (which returned "none")
      // and fell back to Modal's empty card, so the one refresh that could
      // refill KV (/api/racing/odds) was never called.
      if (ctx) {
        const colo = String(
          (request as Request & { cf?: { colo?: string } }).cf?.colo || "",
        );
        triggerBetwayTrafficFetch(env, ctx, colo);
        triggerBetfairFormFetch(env, ctx, colo);
        triggerRacingOddsFetch(env, ctx, colo);
      }
      const full = await freshestSnapshot(env.ODDS_KV);
      if (!full) return json({ snapshot_hash: "none", event_count: 0 });
      try {
        const parsed = JSON.parse(full) as { events?: Record<string, unknown> };
        const digest = await crypto.subtle.digest(
          "SHA-256", new TextEncoder().encode(full)
        );
        const hash = Array.from(new Uint8Array(digest))
          .map((b) => b.toString(16).padStart(2, "0"))
          .join("");
        return json({
          snapshot_hash: hash,
          event_count: Object.keys(parsed.events || {}).length,
          snapshot_source: "worker",
        });
      } catch {
        return json({ snapshot_hash: "none", event_count: 0 });
      }
    }

    // ── OKF Knowledge endpoints ────────────────────────────────────
    if (path === "/api/knowledge") {
      const pathArg = getStr(q, "path") || "";
      if (pathArg) {
        const entry = getKnowledge(pathArg);
        if (!entry) return json({ error: `knowledge path '${pathArg}' not found` }, 404);
        return json(entry);
      }
      return json({ paths: listKnowledgePaths(), count: listKnowledgePaths().length });
    }

    if (path === "/api/knowledge/search") {
      const query = getStr(q, "q") || getStr(q, "query") || "";
      if (!query) return error("q or query parameter required");
      const results = searchKnowledge(query);
      return json({ query, count: results.length, results: results.map(r => ({ path: r.path, score: r.score, metadata: r.entry.metadata })) });
    }

    if (path === "/api/knowledge/tracks") {
      const track = getStr(q, "track") || "";
      if (track) {
        const entry = getTrackKnowledge(track);
        if (!entry) return json({ error: `track '${track}' not found` }, 404);
        return json(entry);
      }
      const paths = listTrackPaths();
      const data = paths.map(p => ({ path: p, metadata: (racingKnowledge[p]?.metadata || {}) }));
      return json({ tracks: data, count: data.length });
    }

    if (path === "/api/health" || path === "/api/status") {
      return json({ status: "ok", service: "striketips-mcp", version: "2.0.0" });
    }

    // ── Betway proxy ──────────────────────────────────────────────────────────
    // Modal datacenter IPs are blocked by Betway's Cloudflare Bot Management.
    // This endpoint runs on Cloudflare's own edge (same network as Betway's CDN)
    // so the fetch succeeds. Auth-gated — only Modal's backend key can call this.
    if (path === "/api/fetch-betway") {
      if (!isAuthorized(request, env)) return json({ error: "unauthorized" }, 401);
      const betway_path = getStr(q, "path") || "GetDaily";
      const qs = getStr(q, "qs") || "sportId=horse-racing&period=Today&isVirtual=false&countryCode=ZA&timeZoneOffset=2";
      const cacheKey = `betway:${betway_path}:${qs}`;
      const freshTtlMs = betway_path === "GetDaily" ? 60_000 : 30_000;

      // 1. Per-isolate memory: the cheapest short-circuit.
      const now = Date.now();
      const memCached = betwayMemoryCache.get(cacheKey);
      if (memCached && now < memCached.expiresAt) {
        return new Response(memCached.body, {
          status: memCached.status,
          headers: { "Content-Type": memCached.contentType, "X-Cache": "HIT-EDGE-MEM" },
        });
      }

      // 2. Cross-isolate last-good, when it is still fresh enough to be trusted.
      const lastGood = await readLastGood(cacheKey);
      if (lastGood && lastGood.ageMs >= 0 && lastGood.ageMs < freshTtlMs) {
        return new Response(lastGood.body, {
          status: 200,
          headers: {
            "Content-Type": lastGood.contentType,
            "X-Cache": "HIT-EDGE-SHARED",
            "X-Stale-Age-Ms": String(lastGood.ageMs),
          },
        });
      }

      const betway_url = `https://www.betway.co.za/sportsapi/v1/TrackRacing/${betway_path}?${qs}`;
      try {
        const upstream = await fetch(betway_url, {
          headers: {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Referer": "https://www.betway.co.za/sport/horse-racing",
            "Origin": "https://www.betway.co.za",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-ZA,en;q=0.9",
            "Sec-Ch-Ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
          },
        });
        const body = await upstream.text();
        const contentType = upstream.headers.get("Content-Type") || "application/json";

        if (upstream.status === 200 && body.length > 50) {
          betwayMemoryCache.set(cacheKey, {
            body,
            status: upstream.status,
            contentType,
            expiresAt: now + freshTtlMs,
          });
          await writeLastGood(cacheKey, body, contentType);
        } else if (memCached || lastGood) {
          // Betway challenged this colo but we have a card from earlier — serve
          // it rather than handing the monitor a Cloudflare challenge it will
          // log as a fresh failure. Honest about how old it is.
          const stale = memCached ?? lastGood!;
          return new Response(stale.body, {
            status: 200,
            headers: {
              "Content-Type": stale.contentType,
              "X-Cache": "STALE-ON-CHALLENGE",
              "X-Stale-Age-Ms": stale === memCached
                ? String(Math.max(0, now - (memCached.expiresAt - freshTtlMs)))
                : String(lastGood!.ageMs),
            },
          });
        }

        return new Response(body, {
          status: upstream.status,
          headers: { "Content-Type": contentType },
        });
      } catch (err) {
        const stale = memCached ?? lastGood;
        if (stale) {
          return new Response(stale.body, {
            status: 200,
            headers: {
              "Content-Type": stale.contentType,
              "X-Cache": "STALE-ERROR-FALLBACK",
              "X-Stale-Age-Ms": stale === memCached
                ? String(Math.max(0, now - (memCached.expiresAt - freshTtlMs)))
                : String(lastGood!.ageMs),
            },
          });
        }
        return json({ error: "betway_proxy_failed", detail: String(err) }, 502);
      }
    }

    // ── Betway ZA Football feeds proxy ─────────────────────────────────────────
    // Modal/cloud egress can be blocked by Betway feeds. Proxy through CF edge.
    // Host allowlisted to prevent open-proxy abuse.
    if (path === "/api/fetch-football-feed") {
      // Public read proxy: host allowlist prevents open-proxy abuse.
      // `u` is URL-safe base64 of the target URL: Cloudflare's edge WAF
      // rejects a raw `?url=https%3A...` from Modal with its own 403 page
      // before this Worker even runs. Opaque base64 passes the WAF.
      // Do NOT run `u` through getStr(): its 500-char cap truncated 20-event
      // EMOP targets (~780 chars) and made upstream report missing cultureCode.
      let target = (q.get("url") || "").slice(0, 4096);
      const encoded = q.get("u") || "";
      if (!target && encoded) {
        const decoded = decodeFeedProxyTarget(encoded);
        if (decoded === null) return json({ error: "invalid_u" }, 400);
        target = decoded;
      }
      let u: URL;
      try { u = new URL(target); } catch { return json({ error: "invalid_url" }, 400); }
      const allowedHosts = new Set(["feeds-za2.betwayafrica.com", "feeds-roa2.betwayafrica.com", "feeds-api.betwayafrica.com"]);
      if (!allowedHosts.has(u.hostname) || !u.pathname.startsWith("/br/_apis/sport/")) {
        return json({ error: "host_not_allowed" }, 400);
      }
      // ZA league feeds + EMOP prices: D1 cache maintained by the placed
      // refresh (cron via SELF binding + on-demand refresh from this handler).
      const zaCached = await resolveFootballZaFeed(u, env);
      if (zaCached) {
        return new Response(zaCached.body, { status: zaCached.status, headers: zaCached.headers });
      }
      const cacheKey = `fbfeed:${u.toString()}`;
      const freshTtlMs = 60_000;
      const now = Date.now();
      const memCached = betwayMemoryCache.get(cacheKey);
      if (memCached && now < memCached.expiresAt) {
        return new Response(memCached.body, { status: memCached.status, headers: { "Content-Type": memCached.contentType, "X-Cache": "HIT-EDGE-MEM" } });
      }
      const lastGood = await readLastGood(cacheKey);
      if (lastGood && lastGood.ageMs >= 0 && lastGood.ageMs < freshTtlMs) {
        return new Response(lastGood.body, { status: 200, headers: { "Content-Type": lastGood.contentType, "X-Cache": "HIT-EDGE-SHARED", "X-Stale-Age-Ms": String(lastGood.ageMs) } });
      }
      try {
        const upstream = await fetch(u.toString(), {
          headers: {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-ZA,en;q=0.9",
            "Origin": "https://www.betway.co.za",
            "Referer": "https://www.betway.co.za/sport/soccer",
          },
        });
        const body = await upstream.text();
        const contentType = upstream.headers.get("Content-Type") || "application/json";
        if (upstream.status === 200 && body.length > 20) {
          betwayMemoryCache.set(cacheKey, { body, status: upstream.status, contentType, expiresAt: now + freshTtlMs });
          await writeLastGood(cacheKey, body, contentType);
        } else if (memCached || lastGood) {
          const stale = memCached ?? lastGood!;
          return new Response(stale.body, { status: 200, headers: { "Content-Type": stale.contentType, "X-Cache": "STALE-FALLBACK" } });
        }
        return new Response(body, { status: upstream.status, headers: { "Content-Type": contentType, "X-Cache": "MISS" } });
      } catch (err) {
        if (memCached || lastGood) {
          const stale = memCached ?? lastGood!;
          return new Response(stale.body, { status: 200, headers: { "Content-Type": stale.contentType, "X-Cache": "STALE-FALLBACK" } });
        }
        return json({ error: "football_feed_proxy_failed", detail: String(err) }, 502);
      }
    }

    return json({ error: "not found" }, 404);
  } catch {
    return json({ error: "internal error" }, 500);
  }
}

async function handlePOST(request: Request, url: URL, env: Env): Promise<Response> {
  if (!isAuthorized(request, env)) return json({ error: "unauthorized" }, 401);

  const path = url.pathname.toLowerCase();
  try {
    if (path === "/api/ingest-odds") {
      const body = (await request.json()) as { track: string; race_number: number; data: string };
      if (!body.track || !body.race_number || !body.data) return error("track, race_number, data required");
      await ingestOdds(
        env.ODDS_KV, body.track, body.race_number,
        typeof body.data === "string" ? body.data : JSON.stringify(body.data),
      );
      return json({ status: "ingested" });
    }

    if (path === "/api/ingest-snapshot") {
      const body = (await request.json()) as Record<string, unknown>;
      if (!body.events || typeof body.events !== "object") return error("events object required");
      const payload = JSON.stringify(body);
      const requested = String(request.headers.get("x-snapshot-key") || "odds:full_snapshot");
      // Only the two sanctioned keys — an arbitrary client must not be able
      // to plant a fake card in the reader's rotation.
      const kvKey = (SNAPSHOT_KEYS as readonly string[]).includes(requested)
        ? requested : "odds:full_snapshot";
      // Write-gate: KV free allows ~1k writes/day and the monitor pushes
      // every 5 min. Skip the write when nothing changed (overnight the
      // snapshot is static for hours). Reads are 100x cheaper quota-wise.
      const prev = await env.ODDS_KV.get(kvKey, "text");
      if (prev === payload) return json({ status: "unchanged" });
      // Single put only. The old per-event fan-out (~130 puts per push)
      // exhausted the daily write quota within the first hour, every day.
      // Readers filter the full snapshot in code instead.
      // The home monitor is the only egress Betway reliably accepts. Keep its
      // card for 30 min so a short Docker restart can't flip prod back to
      // Modal's blocked card; the reader stamps staleness from the timestamp.
      const ttl = kvKey === "odds:full_snapshot_home" ? 1800 : 300;
      await env.ODDS_KV.put(kvKey, payload, { expirationTtl: ttl });
      return json({ status: "ingested", key: kvKey, ttl, events: Object.keys(body.events as object).length });
    }

    if (path === "/api/ingest-insight") {
      const body = (await request.json()) as InsightBody;
      if (!body.doc_id || !body.horse || !body.content) return error("doc_id, horse, content required");
      await ingestInsight(env.DB, body);
      return json({ status: "ingested" });
    }

    return json({ error: "not found" }, 404);
  } catch {
    return json({ error: "internal error" }, 500);
  }
}

async function handleMCP(request: Request, env: Env): Promise<Response> {
  if (!isAuthorized(request, env)) return json({ error: "unauthorized" }, 401);

  const server = new McpServer({
    name: "StrikeTips-Autonomous-Core",
    version: "2.0.0",
  });

  server.tool("calculate_probability_edge", "Compute mathematical edge.",
    { decimal_odds: z.number().gt(1), estimated_prob: z.number().min(0).max(1) },
    async ({ decimal_odds, estimated_prob }) => ({
      content: [{ type: "text", text: JSON.stringify(calcEdge(decimal_odds, estimated_prob)) }],
    }),
  );

  server.tool("calculate_max_position", "Half-Kelly stake capped at 5%.",
    { decimal_odds: z.number().gt(1), estimated_prob: z.number().min(0).max(1), total_bankroll: z.number().gt(0) },
    async ({ decimal_odds, estimated_prob, total_bankroll }) => ({
      content: [{ type: "text", text: JSON.stringify(calcKelly(decimal_odds, estimated_prob, total_bankroll)) }],
    }),
  );

  server.tool("check_circuit_breakers", "Enforce 20% daily / 50% drawdown stop.",
    { current_daily_loss: z.number(), peak_historical_bankroll: z.number().gt(0), current_bankroll: z.number().gt(0) },
    async ({ current_daily_loss, peak_historical_bankroll, current_bankroll }) => ({
      content: [{ type: "text", text: JSON.stringify(checkCircuit(current_daily_loss, peak_historical_bankroll, current_bankroll)) }],
    }),
  );

  server.tool("run_bayesian_calibration", "Bayesian Beta-binomial update.",
    { historical_wins: z.number().int().min(0), total_bets: z.number().int().min(0), initial_prior: z.number().min(0).max(1) },
    async ({ historical_wins, total_bets, initial_prior }) => ({
      content: [{ type: "text", text: JSON.stringify(runBayesian(historical_wins, total_bets, initial_prior)) }],
    }),
  );

  server.tool("scan_semantic_keywords", "Extract racing keywords from text.",
    { raw_user_prompt: z.string() },
    async ({ raw_user_prompt }) => ({
      content: [{ type: "text", text: JSON.stringify(scanKeywords(raw_user_prompt)) }],
    }),
  );

  server.tool("evaluate_race_matrix", "Get evaluation status for a race.",
    { track: z.string(), race_number: z.number().int().positive() },
    async ({ track, race_number }) => ({
      content: [{ type: "text", text: JSON.stringify(evaluateRace(track, race_number)) }],
    }),
  );

  server.tool("verify_race_card_array", "Sanity-check runner count (>= 3).",
    { track: z.string(), total_scraped_runners: z.number().int().min(0) },
    async ({ track, total_scraped_runners }) => ({
      content: [{ type: "text", text: JSON.stringify(verifyRaceCard(track, total_scraped_runners)) }],
    }),
  );

  server.tool("trigger_tab_html_patch", "Self-healing CSS selector patch.",
    { broken_selector: z.string().max(200) },
    async ({ broken_selector }) => ({
      content: [{ type: "text", text: JSON.stringify(triggerPatch(broken_selector)) }],
    }),
  );

  server.tool("search_past_races", "Search historical form data via D1.",
    { track: z.string().max(100), runner_name: z.string().max(100) },
    async ({ track, runner_name }) => {
      const results = await searchFormInsights(env.DB, track, runner_name);
      return { content: [{ type: "text", text: JSON.stringify({ query: { track, runner_name }, count: results.length, results }) }] };
    },
  );

  server.tool("get_dream_simulation", "Monte-Carlo simulation from Dream Engine.",
    { track: z.string(), race_number: z.number().int().positive() },
    async ({ track, race_number }) => {
      const resp = await fetch(
        `${env.BACKEND_API_URL}/api/racing/dream-sim?track=${encodeURIComponent(track)}&race=${race_number}`,
        { headers: env.BACKEND_API_KEY ? { "X-API-KEY": env.BACKEND_API_KEY } : {} },
      );
      return { content: [{ type: "text", text: JSON.stringify(await resp.json()) }] };
    },
  );

  server.tool("fetch_live_odds_stream", "Cached odds from KV.",
    { track: z.string(), race_number: z.number().int().positive() },
    async ({ track, race_number }) => {
      const data = await getOddsSnapshot(env.ODDS_KV, track, race_number);
      return { content: [{ type: "text", text: JSON.stringify(data) }] };
    },
  );

  // ── OKF Knowledge tools ─────────────────────────────────────────
  server.tool("search_racing_knowledge", "Search OKF racing knowledge bundle for tracks, conditions, strategies.",
    { query: z.string().min(1).max(200) },
    async ({ query }) => {
      const results = searchKnowledge(query);
      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            query,
            count: results.length,
            results: results.map(r => ({
              path: r.path,
              score: r.score,
              title: r.entry.metadata.title || r.path,
              description: r.entry.metadata.description || "",
            })),
          }),
        }],
      };
    },
  );

  server.tool("list_racing_knowledge", "List all available knowledge paths in the OKF bundle.",
    {
      category: z.enum(["all", "tracks", "conditions", "strategies"]).default("all").describe("Filter by category"),
    },
    async ({ category }) => {
      const all = listKnowledgePaths();
      const filtered = category === "all" ? all : all.filter(p => p.startsWith(category + "/"));
      const items = filtered.map(p => ({
        path: p,
        metadata: racingKnowledge[p]?.metadata || {},
      }));
      return {
        content: [{ type: "text", text: JSON.stringify({ count: items.length, items }) }],
      };
    },
  );

  server.tool("get_racing_knowledge", "Get full OKF knowledge entry by path (e.g. tracks/kenilworth.md).",
    { path: z.string().min(1).max(200) },
    async ({ path }) => {
      const entry = getKnowledge(path);
      if (!entry) return { content: [{ type: "text", text: JSON.stringify({ error: `path '${path}' not found` }) }] };
      return { content: [{ type: "text", text: JSON.stringify({ path, metadata: entry.metadata, body: entry.body }) }] };
    },
  );

  server.tool("get_track_knowledge", "Get knowledge entry for a specific race track (partial name match).",
    { track_name: z.string().min(1).max(100) },
    async ({ track_name }) => {
      const entry = getTrackKnowledge(track_name);
      if (!entry) return { content: [{ type: "text", text: JSON.stringify({ error: `track '${track_name}' not found` }) }] };
      return { content: [{ type: "text", text: JSON.stringify({ metadata: entry.metadata, body: entry.body }) }] };
    },
  );

  // ── Web Search tool ──────────────────────────────────────────────
  // Cascade: Tavily (1000 free credits/mo, clean text) → Exa semantic
  // (~1400/mo) → Brave (legacy SEARCH_API_KEY). Monthly spend tracked in
  // KV; exhausted providers are skipped, never billed. Sep-2026: Brave
  // needed money, so Tavily+Exa free tiers carry edge search.
  server.tool("web_search_racing", "Search the web for up-to-date racing info (form, news, tips). Free-tier cascade: Tavily, then Exa, then Brave.",
    { query: z.string().min(1).max(500) },
    async ({ query }) => {
      const out = await webSearchCascade(query, env);
      return { content: [{ type: "text", text: JSON.stringify(out) }] };
    },
  );

  const transport = new WebStandardStreamableHTTPServerTransport({
    sessionIdGenerator: undefined,
  });
  await server.connect(transport);
  return await transport.handleRequest(request);
}

// ── WORKER ENTRY ────────────────────────────────────────────────────

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);
    const { pathname } = url;
    const method = request.method.toUpperCase();

    // CORS preflight
    if (method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(request) });
    }

    try {
      // Internal placed refresh endpoint: called by scheduled() through the
      // SELF service binding. Secret-gated here because the Worker route is
      // also publicly reachable.
      if (pathname === FOOTBALL_INTERNAL_REFRESH_PATH) {
        return await handleFootballZaRefresh(request, env);
      }

      if (pathname === "/mcp") {
        const resp = await handleMCP(request, env);
        // Add CORS headers to MCP response
        Object.entries(corsHeaders(request)).forEach(([k, v]) => resp.headers.set(k, v));
        return resp;
      }

      if (pathname.startsWith("/api/")) {
        if (method === "POST") {
          const resp = await handlePOST(request, url, env);
          Object.entries(corsHeaders(request)).forEach(([k, v]) => resp.headers.set(k, v));
          return resp;
        }
        const resp = await handleGET(request, url, env, ctx);
        Object.entries(corsHeaders(request)).forEach(([k, v]) => resp.headers.set(k, v));
        return resp;
      }

      if (pathname === "/") {
        return json({ service: "striketips-mcp", version: "2.0.0" }, 200, request);
      }

      return json({ error: "not found" }, 404, request);
    } catch {
      return json({ error: "internal error" }, 500, request);
    }
  },

  // Hourly fallback for the raw Betway/SportyBet KV bridge. The frequent
  // refresh rides on HUD traffic (src/betway-traffic.ts): cron invocations
  // land in a colo both bookmakers block, while the request colo answers 200.
  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(
      cronFetchBetway(env)
        .then((r) => console.log("betway-cron", JSON.stringify(r)))
        .catch((e) => console.error("betway-cron failed", String(e))),
    );
    // SportyBet blocks Modal egress entirely (HTTP 403), so the edge fetches it
    // on its own and parks prices in KV. Runs at most hourly to protect the
    // free-tier KV write budget; a failure here must never affect Betway.
    ctx.waitUntil(
      cronFetchSportyBet(env)
        .then((r) => console.log("sportybet-cron", JSON.stringify(r)))
        .catch((e) => console.error("sportybet-cron failed", String(e))),
    );
    // Betfair SA form: same edge bridge, its own 55-minute throttle.
    ctx.waitUntil(
      cronFetchBetfairForm(env)
        .then((r) => console.log("betfair-form-cron", JSON.stringify(r)))
        .catch((e) => console.error("betfair-form-cron failed", String(e))),
    );
    // Racing-Odds.com: the US card's only price source; own 10-minute throttle.
    ctx.waitUntil(
      cronFetchRacingOdds(env)
        .then((r) => console.log("racing-odds-cron", JSON.stringify(r)))
        .catch((e) => console.error("racing-odds-cron failed", String(e))),
    );
    // Football ZA feeds: fetch handler runs in the placed colo (South Africa),
    // unlike this scheduled() invocation. SELF.fetch hops to that handler via
    // the service binding so Betway ZA answers 200 and D1 gets real prices.
    triggerFootballZaRefresh(env, ctx);
  },
};
