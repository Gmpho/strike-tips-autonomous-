// Pure builders for the autonomous Betway-ready multis on the Paid Features
// "Autonomous Bots" page.
//
// Candidate legs come only from feeds the HUD already trusts:
// - soccer: OPEN gatekeeper slips from /api/football/agents/feed (one leg per
//   fixture, best EV kept)
// - racing: runners on the live HUD race board carrying a model edge
//   (RaceAnalyzer value bets stamp `edge` + `winProbability`)
//
// Tickets are balanced splits of the candidate pool: 10 racing legs at a
// target of 6 become 5 + 5, 12 become 6 + 6. A ticket is never built under
// the minimum leg count — the weakest legs are dropped instead, and the
// caller surfaces that count. Nothing here places a bet; the tickets render
// as copy-ready Betway multibet text.

import type { RaceEvent, Runner } from '../types';
import type { CopyAgentPersona } from './agent-feed';
import { formatKickoffCompact, formatLeagueLabel, formatSelectionLabel } from './football-display.ts';

export type MultiSport = 'soccer' | 'racing';

export const SOCCER_MULTI_MIN_LEGS = 4;
export const SOCCER_MULTI_MAX_LEGS = 11;
export const RACING_MULTI_MIN_LEGS = 4;
export const RACING_MULTI_MAX_LEGS = 8;
export const RACING_MULTI_MIN_EDGE_PCT = 3.0;

export interface MultiLeg {
  key: string;
  sport: MultiSport;
  fixtureId?: string;
  marketKey?: string;
  marketCode?: string;
  homeTeam?: string;
  awayTeam?: string;
  league?: string;
  title: string;
  subtitle: string;
  selection: string;
  bookOdds: number;
  fairOdds: number;
  edgePct: number;
  startsAtIso?: string;
}

export interface MultiTicket {
  sport: MultiSport;
  legs: MultiLeg[];
  combinedBookOdds: number;
  combinedFairOdds: number;
  netEvPct: number;
  kellyPct: number;
}

export interface MultiBuildResult {
  tickets: MultiTicket[];
  excludedLegs: MultiLeg[];
  candidateCount: number;
}

const round4 = (n: number): number => Math.round(n * 10000) / 10000;

function clampTarget(targetLegs: number, minLegs: number, maxLegs: number): number {
  const t = Math.floor(Number(targetLegs));
  if (!Number.isFinite(t)) return minLegs;
  return Math.min(maxLegs, Math.max(minLegs, t));
}

/** Balanced tickets of roughly `targetLegs` each, never under `minLegs`.
 *  Input must be sorted strongest-first; weakest legs are excluded when a
 *  balanced split would otherwise strand a ticket below the minimum. */
export function splitBalancedTickets<T>(
  items: readonly T[],
  targetLegs: number,
  minLegs: number,
): { tickets: T[][]; excluded: T[] } {
  const pool = [...items];
  const excluded: T[] = [];
  if (pool.length < minLegs) return { tickets: [], excluded: [...pool] };

  const sizesFor = (n: number): number[] => {
    const count = Math.max(1, Math.ceil(n / targetLegs));
    const base = Math.floor(n / count);
    const extra = n % count;
    return Array.from({ length: count }, (_, i) => base + (i < extra ? 1 : 0));
  };

  let sizes = sizesFor(pool.length);
  while (sizes.length > 1 && Math.min(...sizes) < minLegs) {
    excluded.push(pool.pop() as T);
    if (pool.length < minLegs) return { tickets: [], excluded };
    sizes = sizesFor(pool.length);
  }

  const tickets: T[][] = [];
  let idx = 0;
  for (const size of sizes) {
    tickets.push(pool.slice(idx, idx + size));
    idx += size;
  }
  return { tickets, excluded };
}

/** Quarter-Kelly on the combined ticket, capped at 2.5% (persona doctrine). */
export function combinedKellyPct(combinedBookOdds: number, combinedFairOdds: number): number {
  if (combinedBookOdds <= 1 || combinedFairOdds <= 1) return 0;
  const b = combinedBookOdds - 1;
  const p = 1 / combinedFairOdds;
  const q = 1 - p;
  const fullKelly = (b * p - q) / b;
  if (fullKelly <= 0) return 0;
  return round4(Math.min(2.5, fullKelly * 0.25 * 100));
}

function compareLegs(a: MultiLeg, b: MultiLeg): number {
  if (a.edgePct !== b.edgePct) return b.edgePct - a.edgePct;
  const ta = a.startsAtIso ? Date.parse(a.startsAtIso) : Number.NaN;
  const tb = b.startsAtIso ? Date.parse(b.startsAtIso) : Number.NaN;
  if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return ta - tb;
  return a.title.localeCompare(b.title);
}

function legsInStartOrder(legs: MultiLeg[]): MultiLeg[] {
  return [...legs].sort((a, b) => {
    const ta = a.startsAtIso ? Date.parse(a.startsAtIso) : Number.POSITIVE_INFINITY;
    const tb = b.startsAtIso ? Date.parse(b.startsAtIso) : Number.POSITIVE_INFINITY;
    if (ta !== tb) return ta - tb;
    return a.title.localeCompare(b.title);
  });
}

export function buildMultiTickets(
  candidates: readonly MultiLeg[],
  opts: { targetLegs: number; minLegs: number; maxLegs: number },
): MultiBuildResult {
  const target = clampTarget(opts.targetLegs, opts.minLegs, opts.maxLegs);
  const sorted = [...candidates]
    .filter((l) => Number.isFinite(l.bookOdds) && l.bookOdds > 1 && Number.isFinite(l.fairOdds) && l.fairOdds > 1)
    .sort(compareLegs);
  const { tickets: groups, excluded } = splitBalancedTickets(sorted, target, opts.minLegs);

  const tickets: MultiTicket[] = groups.map((group) => {
    const legs = legsInStartOrder(group);
    const combinedBookOdds = round4(legs.reduce((acc, l) => acc * l.bookOdds, 1));
    const combinedFairOdds = round4(legs.reduce((acc, l) => acc * l.fairOdds, 1));
    return {
      sport: (legs[0]?.sport ?? 'soccer') as MultiSport,
      legs,
      combinedBookOdds,
      combinedFairOdds,
      netEvPct: Math.round(((combinedBookOdds / combinedFairOdds) - 1) * 10000) / 100,
      kellyPct: combinedKellyPct(combinedBookOdds, combinedFairOdds),
    };
  });

  return { tickets, excludedLegs: excluded, candidateCount: sorted.length };
}

/** One soccer leg per fixture from OPEN gatekeeper slips, best edge kept. */
export function soccerCandidatesFromAgents(
  agents: readonly CopyAgentPersona[],
  nowMs: number = Date.now(),
): MultiLeg[] {
  const byFixture = new Map<string, MultiLeg>();
  for (const agent of agents) {
    for (const slip of agent.slips ?? []) {
      if (slip.status !== 'OPEN') continue;
      const lockMs = slip.locks_at ? Date.parse(slip.locks_at) : Number.NaN;
      if (Number.isFinite(lockMs) && lockMs <= nowMs) continue;
      for (const leg of slip.legs ?? []) {
        const fixtureId = (leg.fixture_id || '').trim();
        if (!fixtureId) continue;
        if (!(leg.book_odds > 1) || !(leg.fair_odds > 1)) continue;
        const kickoffMs = leg.kickoff_iso ? Date.parse(leg.kickoff_iso) : Number.NaN;
        if (Number.isFinite(kickoffMs) && kickoffMs <= nowMs) continue;
        const prettyLeague = formatLeagueLabel(leg.league);
        const kickoffText = formatKickoffCompact(leg.kickoff_iso);
        const readableSelection = formatSelectionLabel(
          leg.market_key,
          leg.home_team,
          leg.away_team,
          leg.selection_label,
          leg.market_code,
        );
        const candidate: MultiLeg = {
          key: `${fixtureId}:${leg.market_code || leg.market_key}`,
          sport: 'soccer',
          fixtureId,
          marketKey: leg.market_key || leg.market_code || '',
          marketCode: leg.market_code || '',
          homeTeam: leg.home_team,
          awayTeam: leg.away_team,
          league: prettyLeague || leg.league || '',
          title: `${leg.home_team} vs ${leg.away_team}`,
          subtitle: [prettyLeague, kickoffText].filter(Boolean).join(' · '),
          selection: readableSelection,
          bookOdds: leg.book_odds,
          fairOdds: leg.fair_odds,
          edgePct: Number.isFinite(leg.edge_pct) ? leg.edge_pct : 0,
          startsAtIso: leg.kickoff_iso || undefined,
        };
        const existing = byFixture.get(fixtureId);
        if (!existing || candidate.edgePct > existing.edgePct) {
          byFixture.set(fixtureId, candidate);
        }
      }
    }
  }
  return [...byFixture.values()].sort(compareLegs);
}

export function parseDecimalOdds(value: number | string | undefined): number {
  if (typeof value === 'number') return Number.isFinite(value) && value > 1 ? value : 0;
  if (typeof value !== 'string') return 0;
  const raw = value.trim();
  const fraction = /^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/.exec(raw);
  if (fraction) {
    const b = Number(fraction[2]);
    return b > 0 ? 1 + Number(fraction[1]) / b : 0;
  }
  const n = Number.parseFloat(raw);
  return Number.isFinite(n) && n > 1 ? n : 0;
}

function sastTodayIso(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Africa/Johannesburg',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date());
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? '';
  return `${get('year')}-${get('month')}-${get('day')}`;
}

function raceStartIso(event: RaceEvent): string | undefined {
  const time = String(event.t || '').trim();
  if (!/^\d{1,2}:\d{2}/.test(time)) return undefined;
  const day = /^\d{4}-\d{2}-\d{2}$/.test(event.race_day || '') ? (event.race_day as string) : sastTodayIso();
  const hhmm = time.slice(0, 5).padStart(5, '0');
  const iso = `${day}T${hhmm}:00+02:00`;
  return Number.isFinite(Date.parse(iso)) ? iso : undefined;
}

function runnerEdge(runner: Runner, bookOdds: number): { fairOdds: number; edgePct: number } | null {
  const wp = typeof runner.winProbability === 'number' ? runner.winProbability : 0;
  if (wp > 0 && wp < 1) {
    return { fairOdds: round4(1 / wp), edgePct: Math.round((wp * bookOdds - 1) * 10000) / 100 };
  }
  const edge = typeof runner.edge === 'number' ? runner.edge : Number.NaN;
  if (Number.isFinite(edge) && edge > -100) {
    return { fairOdds: round4(bookOdds / (1 + edge / 100)), edgePct: Math.round(edge * 100) / 100 };
  }
  return null;
}

/** One racing leg per race: the board's best model-edge runner. Races that
 *  have already jumped (SAST start in the past) are excluded. */
export function racingCandidatesFromEvents(
  events: readonly RaceEvent[],
  opts: { minEdgePct?: number; nowMs?: number } = {},
): MultiLeg[] {
  const minEdge = opts.minEdgePct ?? RACING_MULTI_MIN_EDGE_PCT;
  const nowMs = opts.nowMs ?? Date.now();
  const out: MultiLeg[] = [];

  for (const event of events) {
    const startsAtIso = raceStartIso(event);
    if (startsAtIso && Date.parse(startsAtIso) <= nowMs) continue;
    const raceLabel = `R${event.raceNumber || '?'} ${event.course || ''}`.trim();
    let best: MultiLeg | null = null;
    for (const runner of event.runners ?? []) {
      if (runner.non_runner === true) continue;
      const name = (runner.name || '').trim();
      if (!name) continue;
      const bookOdds = parseDecimalOdds(runner.odds);
      if (bookOdds <= 1) continue;
      const priced = runnerEdge(runner, bookOdds);
      if (!priced || priced.edgePct < minEdge) continue;
      const candidate: MultiLeg = {
        key: `${event.course}:${event.raceNumber}:${name}`,
        sport: 'racing',
        title: `${name} — ${raceLabel}`,
        subtitle: [event.course, startsAtIso ? new Date(startsAtIso).toLocaleString() : event.t].filter(Boolean).join(' · '),
        selection: raceLabel,
        bookOdds,
        fairOdds: priced.fairOdds,
        edgePct: priced.edgePct,
        startsAtIso,
      };
      if (!best || candidate.edgePct > best.edgePct) best = candidate;
    }
    if (best) out.push(best);
  }
  return out.sort(compareLegs);
}

/** Betway-shaped copy text for one ticket (manual placement, no auto-bet). */
export function formatBetwayTicketText(ticket: MultiTicket, suggestedStakeZar?: number): string {
  const lines: string[] = [
    `Multibet (${ticket.legs.length}) — Combined ${ticket.combinedBookOdds.toFixed(2)}`,
  ];
  if (suggestedStakeZar !== undefined && Number.isFinite(suggestedStakeZar) && suggestedStakeZar > 0) {
    lines.push(`Wager Amount: R ${suggestedStakeZar.toFixed(2)}`);
    lines.push(`Potential Return: R ${(suggestedStakeZar * ticket.combinedBookOdds).toFixed(2)}`);
  }
  lines.push('');
  ticket.legs.forEach((leg, idx) => {
    lines.push(`${idx + 1}. ${leg.title} — ${leg.selection} @ ${leg.bookOdds.toFixed(2)}`);
    if (leg.subtitle) {
      lines.push(`   ${leg.subtitle}`);
    }
  });
  lines.push('');
  lines.push(`Total Odds: ${ticket.combinedBookOdds.toFixed(2)}`);
  return lines.join('\n');
}
