// Racing-Odds.com edge bridge — Cloudflare-side egress (12 Dec 2026).
//
// The site answers Modal datacenter egress with a bare 403 (~4.9 KB block
// page), so the "live US price feed" had been dead all day while still burning
// one request per race per 5-minute cycle. It is plain HTML (no SPA), so the
// Worker fetches the pages and parks them in KV; Modal parses them with the
// existing `RacingOddsAPI._parse_meeting_page` / `_parse_race_detail`, and
// `_fetch()` returns the bridged bytes before touching the network.
//
// Deliberately dumb: no price parsing here. The only structure we look for is
// race detail links (`/daily/<course>/<date>/<time>`) so the batch is bounded
// to the races nearest the off — the same window the Python parser uses.
//
// Subrequest budget per free-tier request (50): 1 KV read + ≤12 meeting pages
// + ≤8 detail pages + 1 KV put = 22.

export interface RacingOddsEnv {
  ODDS_KV: KVNamespace;
}

export const RACING_ODDS_KEY = "racingodds:pages:v1";
/** Prices move, so refresh often — but never on every HUD poll. */
export const RACING_ODDS_MIN_REFRESH_MS = 10 * 60_000;
const TTL_SECS = 30 * 60;
const MAX_MEETINGS = 12;
const MAX_DETAILS = 8;
const MAX_PAGE_BYTES = 400_000;
/** Meeting cards are re-read this often; detail runs fill the gap. */
const MEETING_REFRESH_MS = 30 * 60_000;

const BASE = "https://www.racing-odds.com";
const HEADERS: Record<string, string> = {
  accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
  "accept-language": "en-US,en;q=0.9",
  "user-agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
};

/** Mirrors `US_CA_SLUGS` in core_agent/skills/parsers/racing_odds_api.py. */
export const US_CA_SLUGS: readonly string[] = [
  "gulfstream",
  "belmont-park",
  "laurel-park",
  "fair-grounds",
  "woodbine",
  "mountaineer",
  "charles-town",
  "turfway-park",
  "turf-paradise",
  "oaklawn-park",
  "remington-park",
  "delta-downs",
  "evangeline-downs",
  "zia-park",
  "penn-national",
  "tampa-bay-downs",
  "will-rogers-downs",
  "monmouth-park",
  "santa-anita-park",
];

export interface RacingOddsPayload {
  ts: string;
  runs: number;
  /** Request path (leading slash) → raw HTML, exactly as Python asks for it. */
  pages: Record<string, string>;
  /** The subset of `pages` that are `/racecourse/...` cards, kept separately
   *  so a detail-only run still knows which courses to draw races from. */
  meetingPages?: Record<string, string>;
  meetingTs?: string;
  cursor: number;
  error?: string;
}

export interface RacingOddsRunResult {
  ok: boolean;
  skipped?: boolean;
  meetings: number;
  details: number;
  pages: number;
  cursor: number;
  error?: string;
}

async function getHtml(path: string, timeoutMs = 15_000): Promise<string | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${BASE}${path}`, {
      headers: HEADERS,
      signal: controller.signal,
      redirect: "follow",
    });
    if (res.status !== 200) return null;
    const text = await res.text();
    if (!text || text.length < 500) return null;
    // A Cloudflare challenge or a "blocked" interstitial is not a racecard.
    const head = text.slice(0, 4000).toLowerCase();
    if (head.includes("just a moment") || head.includes("attention required")) {
      return null;
    }
    return text.length > MAX_PAGE_BYTES ? text.slice(0, MAX_PAGE_BYTES) : text;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

interface DetailRef {
  path: string;
  /** Minutes since midnight (UTC) parsed from the link, when available. */
  minute: number | null;
}

const DETAIL_RE = /href="(\/daily\/([a-z0-9-]+)\/(\d{4}-\d{2}-\d{2})\/([^"/]+))"/gi;

/** Race detail links on a meeting page, filtered to one ISO day. */
export function detailRefs(html: string, isoDay: string): DetailRef[] {
  const out: DetailRef[] = [];
  const seen = new Set<string>();
  for (const match of html.matchAll(DETAIL_RE)) {
    const path = match[1];
    if (match[3] !== isoDay || seen.has(path)) continue;
    seen.add(path);
    out.push({ path, minute: parseMinute(match[4]) });
  }
  return out;
}

function parseMinute(token: string): number | null {
  const m = /^(\d{1,2})[-:]?(\d{2})$/.exec(token);
  if (!m) return null;
  const h = Number(m[1]);
  const min = Number(m[2]);
  if (!Number.isFinite(h) || !Number.isFinite(min) || h > 23 || min > 59) return null;
  return h * 60 + min;
}

/**
 * Fetch meeting pages plus the nearest detail pages, park the raw HTML in KV.
 * Never throws — a failure must not disturb the Betway/SportyBet/Betfair crons.
 */
export async function cronFetchRacingOdds(
  env: RacingOddsEnv,
  now: number = Date.now(),
): Promise<RacingOddsRunResult> {
  const empty = { ok: false, meetings: 0, details: 0, pages: 0, cursor: 0 };
  let prev: RacingOddsPayload | null = null;
  try {
    prev = (await env.ODDS_KV.get(RACING_ODDS_KEY, "json")) as RacingOddsPayload | null;
  } catch {
    prev = null;
  }
  const prevTs = prev?.ts ? Date.parse(prev.ts) : NaN;
  if (Number.isFinite(prevTs) && now - prevTs < RACING_ODDS_MIN_REFRESH_MS) {
    return { ...empty, ok: true, skipped: true, pages: Object.keys(prev?.pages || {}).length };
  }

  // Meeting cards change only when meetings flip, so they are refreshed every
  // MEETING_REFRESH_MS and *details* get the rest of the runs. Alternating is
  // deliberate: 12 meeting pages + 8 detail pages in one request gets the
  // detail pages rate-limited (only the first ever came back 200).
  const isoDay = new Date(now).toISOString().slice(0, 10);
  const prevMeetingTs = prev?.meetingTs ? Date.parse(prev.meetingTs) : NaN;
  const storedMeetings = prev?.meetingPages || {};
  const needMeetings =
    !Object.keys(storedMeetings).length ||
    !Number.isFinite(prevMeetingTs) ||
    now - prevMeetingTs >= MEETING_REFRESH_MS;

  const meetingPages: Record<string, string> = { ...storedMeetings };
  const pages: Record<string, string> = { ...storedMeetings };
  let cursor = Math.abs(Number(prev?.cursor) || 0) % US_CA_SLUGS.length;
  let meetingTs = prev?.meetingTs;
  let details = 0;

  if (needMeetings) {
    // Rotate through the slug list so every course is covered across runs.
    const slugs: string[] = [];
    for (let i = 0; i < Math.min(MAX_MEETINGS, US_CA_SLUGS.length); i += 1) {
      slugs.push(US_CA_SLUGS[(cursor + i) % US_CA_SLUGS.length]);
    }
    const fetched = await Promise.allSettled(
      slugs.map(async (slug) => {
        const path = `/racecourse/${slug}`;
        return { path, html: await getHtml(path) };
      }),
    );
    for (const result of fetched) {
      if (result.status !== "fulfilled" || !result.value.html) continue;
      meetingPages[result.value.path] = result.value.html;
      pages[result.value.path] = result.value.html;
    }
    cursor = (cursor + slugs.length) % US_CA_SLUGS.length;
    meetingTs = new Date(now).toISOString();
  } else {
    // Draw detail links from the stored US/CA cards only — the cards carry
    // navigation links to every meeting on the site, and spending the batch
    // on Sydney/Saga races wastes it.
    const refs: DetailRef[] = [];
    const seen = new Set<string>();
    for (const [path, html] of Object.entries(meetingPages)) {
      const slug = path.replace("/racecourse/", "");
      if (!US_CA_SLUGS.includes(slug)) continue;
      for (const ref of detailRefs(html, isoDay)) {
        // Cards link out to every meeting on the site; keep only US/CA races,
        // which is all the Python side asks for.
        const course = ref.path.split("/")[2];
        if (!US_CA_SLUGS.includes(course)) continue;
        if (seen.has(ref.path)) continue;
        seen.add(ref.path);
        refs.push(ref);
      }
    }
    const nowMinute =
      new Date(now).getUTCHours() * 60 + new Date(now).getUTCMinutes();
    // Prefer upcoming races (and those just off, within 10 min) over long-past
    // ones. This mirrors the Python PRICE_WINDOW and keeps the batch on the
    // races the card will actually show, not this morning's finished cards.
    const rank = (minute: number | null): number => {
      if (minute == null) return Number.MAX_SAFE_INTEGER;
      const delta = minute - nowMinute;
      return delta >= -10 ? delta : 100_000 + Math.abs(delta);
    };
    refs.sort((a, b) => rank(a.minute) - rank(b.minute));
    const batch = refs.slice(0, MAX_DETAILS);

    // Pairwise with a gap and one retry — concurrent details trip the limit.
    for (let i = 0; i < batch.length; i += 2) {
      const results = await Promise.allSettled(
        batch.slice(i, i + 2).map(async (ref) => {
          let html = await getHtml(ref.path);
          if (!html) {
            await new Promise((resolve) => setTimeout(resolve, 400));
            html = await getHtml(ref.path);
          }
          return { path: ref.path, html };
        }),
      );
      for (const result of results) {
        if (result.status !== "fulfilled" || !result.value.html) continue;
        pages[result.value.path] = result.value.html;
        details += 1;
      }
      if (i + 2 < batch.length) {
        await new Promise((resolve) => setTimeout(resolve, 350));
      }
    }
  }

  const payload: RacingOddsPayload = {
    ts: new Date(now).toISOString(),
    runs: (Number(prev?.runs) || 0) + 1,
    pages,
    meetingPages,
    meetingTs,
    cursor,
  };
  if (!details && !needMeetings) {
    payload.error = "no detail pages fetched this run";
  }

  try {
    await env.ODDS_KV.put(RACING_ODDS_KEY, JSON.stringify(payload), {
      expirationTtl: TTL_SECS,
    });
  } catch (err) {
    return {
      ...empty,
      meetings: Object.keys(meetingPages).length,
      details,
      pages: Object.keys(pages).length,
      error: `kv put failed: ${String(err)}`,
    };
  }

  return {
    ok: details > 0,
    meetings: Object.keys(meetingPages).length,
    details,
    pages: Object.keys(pages).length,
    cursor: payload.cursor,
    error: payload.error,
  };
}
