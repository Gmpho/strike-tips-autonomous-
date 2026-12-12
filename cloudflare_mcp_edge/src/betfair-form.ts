// Betfair SA form bridge — Cloudflare-side egress (12 Dec 2026).
//
// `exchange.betfairsa.co.za` sits behind Cloudflare and answers every Modal
// datacenter request with the "Just a moment…" challenge (HTTP 403, text/html).
// Browser impersonation used to slip past it from a home IP; by 12 Dec 2026 the
// challenge followed that too, so age / gear / days-since-run / owner / claim /
// comments went dark on the SA card.
//
// The Worker fetches the raw payload and parks it in KV; Modal parses it with
// the same `BetfairSA._parse_market` it always used. Deliberately dumb: no
// parsing here, so the gear normalisation and day arithmetic stay in one place.
//
// KV budget (free tier 1,000 writes/day): one put per run, ≥55 min apart
// (~26/day). Subrequests: 1 list + N details + 1 read + 1 put ≤ 45.

export interface BetfairFormEnv {
  ODDS_KV: KVNamespace;
}

export const BETFAIR_FORM_KEY = "betfair:form:v1";
export const BETFAIR_MIN_REFRESH_MS = 55 * 60_000;
const TTL_SECS = 3 * 3600;
/** Detail fetches per run — the cursor rotates through the meeting list. */
const DETAILS_PER_RUN = 40;
const MAX_LISTED_MARKETS = 400;
const MAX_DETAIL_BYTES = 120_000;

const BASE = "https://exchange.betfairsa.co.za";

// The fingerprint the exchange's Cloudflare rule set accepts. The plain
// `fetch()` UA in a Worker is a giveaway; these mirror a real Chrome on the
// site's own /sport/7 page.
const HEADERS: Record<string, string> = {
  accept: "application/json, text/plain, */*",
  "accept-language": "en-ZA,en;q=0.9",
  referer: `${BASE}/customer/sport/7`,
  origin: BASE,
  "sec-fetch-dest": "empty",
  "sec-fetch-mode": "cors",
  "sec-fetch-site": "same-origin",
  "user-agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
};

export interface BetfairFormPayload {
  ts: string;
  runs: number;
  /** Raw `/all?timeRange=…` response, untouched. */
  all: unknown;
  /** marketId → raw `/api/market/{id}` response. */
  markets: Record<string, unknown>;
  /** Next market in the rotation. */
  cursor: number;
  /** Market ids seen on the last list fetch (for rotation bounds). */
  ids?: string[];
  error?: string;
}

async function getJson(url: string, timeoutMs = 20_000): Promise<unknown | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { headers: HEADERS, signal: controller.signal });
    if (res.status !== 200) return null;
    const ct = (res.headers.get("content-type") || "").toLowerCase();
    const text = await res.text();
    if (!ct.includes("json") && !/^[[{]/.test(text.trimStart())) return null;
    try {
      return JSON.parse(text);
    } catch {
      return null;
    }
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

interface MarketRef {
  id: string;
  start?: number;
}

/** Market ids from the `/all` payload — same shape `BetfairSA` walks. */
export function marketRefs(all: unknown): MarketRef[] {
  const out: MarketRef[] = [];
  const seen = new Set<string>();
  if (!Array.isArray(all)) return out;
  for (const group of all) {
    if (!group || typeof group !== "object") continue;
    const events = (group as { events?: unknown }).events;
    if (!Array.isArray(events)) continue;
    for (const event of events) {
      if (!event || typeof event !== "object") continue;
      const markets = (event as { markets?: unknown }).markets;
      if (!Array.isArray(markets)) continue;
      for (const market of markets) {
        if (!market || typeof market !== "object") continue;
        const raw = market as { marketId?: unknown; id?: unknown; startTime?: unknown };
        const id = String(raw.marketId ?? raw.id ?? "");
        if (!id || seen.has(id)) continue;
        seen.add(id);
        const start = Number(raw.startTime) || undefined;
        out.push({ id, start });
      }
    }
  }
  return out.slice(0, MAX_LISTED_MARKETS);
}

export interface BetfairCronResult {
  ok: boolean;
  skipped?: boolean;
  listed: number;
  fetched: number;
  failed: number;
  stored: number;
  cursor: number;
  error?: string;
}

/**
 * Fetch the form payload and park it in KV. Never throws — a failure must
 * never affect the Betway/SportyBet crons sharing this scheduled handler.
 */
export async function cronFetchBetfairForm(
  env: BetfairFormEnv,
  now: number = Date.now(),
): Promise<BetfairCronResult> {
  const empty = { ok: false, listed: 0, fetched: 0, failed: 0, stored: 0, cursor: 0 };
  let prev: BetfairFormPayload | null = null;
  try {
    prev = (await env.ODDS_KV.get(BETFAIR_FORM_KEY, "json")) as BetfairFormPayload | null;
  } catch {
    prev = null;
  }
  const prevTs = prev?.ts ? Date.parse(prev.ts) : NaN;
  if (Number.isFinite(prevTs) && now - prevTs < BETFAIR_MIN_REFRESH_MS) {
    return { ...empty, ok: true, skipped: true, stored: Object.keys(prev?.markets || {}).length };
  }

  const all = await getJson(`${BASE}/customer/api/horse-racing/7/all?timeRange=TODAY`, 25_000);
  if (!all) {
    return { ...empty, error: "list fetch refused (Cloudflare challenge?)" };
  }
  const refs = marketRefs(all);
  if (!refs.length) {
    return { ...empty, error: "list had no markets" };
  }

  // Rotate: only markets whose off-time has not long passed, starting where the
  // last run stopped so a 300-market card is covered over several runs.
  const nowSecs = Math.floor(now / 1000);
  const live = refs.filter((r) => !r.start || r.start > nowSecs - 2 * 3600);
  if (!live.length) return { ...empty, ok: true, listed: refs.length, error: "no live markets" };
  const start = Math.abs(Number(prev?.cursor) || 0) % live.length;
  const batch: MarketRef[] = [];
  for (let i = 0; i < Math.min(DETAILS_PER_RUN, live.length); i += 1) {
    batch.push(live[(start + i) % live.length]);
  }

  // Carry the previous run's parsed payloads so the card fills over the day
  // instead of each run overwriting the last. Drop ones the new list no longer
  // mentions (finished meetings).
  const listedIds = new Set(live.map((r) => r.id));
  const markets: Record<string, unknown> = {};
  for (const [id, payload] of Object.entries(prev?.markets || {})) {
    if (!listedIds.has(id)) continue;
    const size = JSON.stringify(payload).length;
    if (size > MAX_DETAIL_BYTES) continue;
    markets[id] = payload;
  }

  let fetched = 0;
  let failed = 0;
  const results = await Promise.allSettled(
    batch.map(async (ref) => {
      const data = await getJson(`${BASE}/customer/api/market/${ref.id}`, 20_000);
      return { id: ref.id, data };
    }),
  );
  for (const result of results) {
    if (result.status !== "fulfilled" || !result.value.data) {
      failed += 1;
      continue;
    }
    const serialised = JSON.stringify(result.value.data);
    if (serialised.length > MAX_DETAIL_BYTES) {
      failed += 1;
      continue;
    }
    markets[result.value.id] = result.value.data;
    fetched += 1;
  }

  const payload: BetfairFormPayload = {
    ts: new Date(now).toISOString(),
    runs: (Number(prev?.runs) || 0) + 1,
    all,
    markets,
    cursor: live.length ? (start + batch.length) % live.length : 0,
    ids: liveIds(live),
  };
  if (failed && !fetched) payload.error = `all ${failed} detail fetch(es) refused`;

  try {
    await env.ODDS_KV.put(BETFAIR_FORM_KEY, JSON.stringify(payload), {
      expirationTtl: TTL_SECS,
    });
  } catch (err) {
    return {
      ok: false,
      listed: refs.length,
      fetched,
      failed,
      stored: Object.keys(markets).length,
      cursor: payload.cursor,
      error: `kv put failed: ${String(err)}`,
    };
  }
  return {
    ok: fetched > 0,
    listed: refs.length,
    fetched,
    failed,
    stored: Object.keys(markets).length,
    cursor: payload.cursor,
    error: payload.error,
  };
}

function liveIds(refs: MarketRef[]): string[] {
  return refs.map((r) => r.id);
}
