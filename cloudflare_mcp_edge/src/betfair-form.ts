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
/**
 * Detail fetches per run. South African markets are always refreshed first
 * (every run); remaining slots rotate through the rest of the card.
 */
const DETAILS_PER_RUN = 28;
const MAX_LISTED_MARKETS = 400;
const MAX_DETAIL_BYTES = 120_000;
/** Polite parallel fan-out — 40 at once tripped Cloudflare 403 waves. */
const FETCH_CONCURRENCY = 4;
/** One extra attempt for transient failures (SA failures tried first). */
const RETRY_BUDGET = 6;

const SA_TRACK_RE =
  /^(?:fairview|greyville|kenilworth|durbanville|scottsville|vaal(?:\s+classic)?|turffontein|arlington|flamingo park|pei|mauritius)\b/i;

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
  /** Markets whose detail fetch failed this run (diagnostics). */
  failedIds?: string[];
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

export interface MarketRef {
  id: string;
  /** Off-time in epoch milliseconds (normalised from seconds if needed). */
  start?: number;
  /** True for South African meetings — always prioritised for detail fetch. */
  sa?: boolean;
}

/** Market ids from the `/all` payload — same shape `BetfairSA` walks. */
export function marketRefs(all: unknown): MarketRef[] {
  const out: MarketRef[] = [];
  const seen = new Set<string>();
  if (!Array.isArray(all)) return out;
  for (const group of all) {
    if (!group || typeof group !== "object") continue;
    const groupName = String((group as { name?: unknown }).name ?? "").trim();
    const groupIsSa = /^(?:rsa|south africa)$/i.test(groupName);
    const events = (group as { events?: unknown }).events;
    if (!Array.isArray(events)) continue;
    for (const event of events) {
      if (!event || typeof event !== "object") continue;
      const eventName = String((event as { name?: unknown }).name ?? "").trim();
      const isSa = groupIsSa || SA_TRACK_RE.test(eventName);
      const markets = (event as { markets?: unknown }).markets;
      if (!Array.isArray(markets)) continue;
      for (const market of markets) {
        if (!market || typeof market !== "object") continue;
        const raw = market as { marketId?: unknown; id?: unknown; startTime?: unknown };
        const id = String(raw.marketId ?? raw.id ?? "");
        if (!id || seen.has(id)) continue;
        seen.add(id);
        const rawStart = Number(raw.startTime);
        const startMs = Number.isFinite(rawStart) && rawStart > 0
          ? (rawStart < 1e11 ? rawStart * 1000 : rawStart)
          : undefined;
        out.push({ id, start: startMs, sa: isSa || undefined });
      }
    }
  }
  return out.slice(0, MAX_LISTED_MARKETS);
}

/**
 * Pick this run's detail batch: every live SA market first (earliest off
 * first), then a rotating slice of the rest. Keeps Fairview/Greyville from
 * waiting hours behind a global rotation when a fetch wave fails.
 */
export function selectBetfairBatch(
  live: MarketRef[],
  cursor: number,
  limit: number = DETAILS_PER_RUN,
): { batch: MarketRef[]; nextCursor: number } {
  const sa = live
    .filter((r) => r.sa)
    .sort((a, b) => (a.start ?? Number.MAX_SAFE_INTEGER) - (b.start ?? Number.MAX_SAFE_INTEGER));
  const saBatch = sa.slice(0, limit);
  const rest = live.filter((r) => !r.sa);
  const remaining = Math.max(0, limit - saBatch.length);
  const start = rest.length ? Math.abs(Number(cursor) || 0) % rest.length : 0;
  const restBatch: MarketRef[] = [];
  for (let i = 0; i < Math.min(remaining, rest.length); i += 1) {
    restBatch.push(rest[(start + i) % rest.length]);
  }
  const nextCursor = rest.length ? (start + restBatch.length) % rest.length : 0;
  return { batch: [...saBatch, ...restBatch], nextCursor };
}

async function fetchMarketBatch(
  batch: MarketRef[],
  concurrency: number = FETCH_CONCURRENCY,
): Promise<{ ok: Array<{ id: string; data: unknown }>; failed: MarketRef[] }> {
  const ok: Array<{ id: string; data: unknown }> = [];
  const failed: MarketRef[] = [];
  let next = 0;
  const workers = Array.from(
    { length: Math.min(concurrency, batch.length) },
    async () => {
      while (next < batch.length) {
        const ref = batch[next];
        next += 1;
        const data = await getJson(`${BASE}/customer/api/market/${ref.id}`, 20_000);
        if (data) {
          const size = JSON.stringify(data).length;
          if (size <= MAX_DETAIL_BYTES) {
            ok.push({ id: ref.id, data });
            continue;
          }
        }
        failed.push(ref);
      }
    },
  );
  await Promise.all(workers);
  return { ok, failed };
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

  // Only markets whose off-time has not long passed (startTime is epoch ms).
  const live = refs.filter((r) => !r.start || r.start > now - 2 * 3600 * 1000);
  if (!live.length) return { ...empty, ok: true, listed: refs.length, error: "no live markets" };
  const { batch, nextCursor } = selectBetfairBatch(live, Number(prev?.cursor) || 0);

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

  const first = await fetchMarketBatch(batch);
  // One bounded retry for transient Cloudflare refusals; SA races go first so
  // a meeting cannot lose its whole card to a 403 wave.
  const retryRefs = [...first.failed]
    .sort((a, b) => Number(Boolean(b.sa)) - Number(Boolean(a.sa)))
    .slice(0, RETRY_BUDGET);
  const retried = retryRefs.length ? await fetchMarketBatch(retryRefs) : { ok: [], failed: [] };

  for (const row of [...first.ok, ...retried.ok]) {
    markets[row.id] = row.data;
  }
  const fetched = first.ok.length + retried.ok.length;
  const stillFailed = first.failed.filter(
    (r) => !retried.ok.some((row) => row.id === r.id),
  );
  const failed = stillFailed.length;

  const payload: BetfairFormPayload = {
    ts: new Date(now).toISOString(),
    runs: (Number(prev?.runs) || 0) + 1,
    all,
    markets,
    cursor: nextCursor,
    ids: liveIds(live),
    ...(stillFailed.length ? { failedIds: stillFailed.map((r) => r.id) } : {}),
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
