// Map the live race board onto the PDF Picks data contract.
//
// This module is the only place that decides what counts as a printable fact.
// Three rules, applied in order:
//
//   1. Form prose: the published `timeForm` note wins. A researched swarm
//      insight is next, and a deterministic field blurb is labelled "field
//      note" — never dressed up as form study. `runner_comments` is last.
//
//   2. Form codes: the raw code is kept for audit and decoded to plain English
//      for the page. Anything ambiguous stays exactly as published.
//
//   3. Everything else: no venue, price, rating or result is inferred. Missing
//      becomes null and the PDF prints "—".

import type { RaceEvent, Runner } from '../types/index.ts';
import type {
  EvidenceRef,
  InsightKind,
  PdfEnrichmentCollateralFormline,
  PdfEnrichmentData,
  PdfEnrichmentMeetingStats,
  PdfEnrichmentRace,
  PdfEnrichmentRunner,
  RacecardEdition,
  WinningFormEnrichment,
  RacecardPdfData,
  RacecardRunnerRow,
  RacecardSummaryRow,
} from '../types/racecard.ts';
import { decodeFormCode, FORM_LEGEND, formCell } from './formCode.ts';
import { looksLikePromptLeak, summariseFormInsight } from './formInsight.ts';

export interface RacecardMeeting {
  /** Stable id for the picker: `${course}::${race_day}`. */
  key: string;
  track: string;
  raceDay: string;
  races: number;
  runners: number;
}

const DAY_UNKNOWN = 'Unknown';

/** Parse a price that might be a number, "3.50", or "SP"/"-" (=> null). */
function realOdds(value: Runner['odds'] | null | undefined): number | null {
  if (typeof value === 'number') return Number.isFinite(value) && value > 0 ? value : null;
  const parsed = Number.parseFloat(String(value ?? ''));
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

/**
 * Fold a horse name for comparison against Computaform data.
 *
 * Computaform typesets names with curly apostrophes and accents (`CAPTAIN’S
 * ELECT`, `OBJET D’ ART`, `SHE’S CHOSEN`) and sometimes drops the apostrophe
 * entirely, while the board carries one ASCII spelling. An exact-character
 * lookup silently drops the ratings for ~4% of SA runners (55 of 1244 cached
 * names, measured 15 Dec 2026), so fold case, quotes, dashes and diacritics on
 * both sides — a name is still matched exactly, just spelled the way both
 * publishers meant it.
 */
export function normalizeHorseName(name: string | null | undefined): string {
  return String(name ?? '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[\u2018\u2019\u02bc\u2032\u00b4`]/g, "'")
    .replace(/'/g, '')
    .replace(/[\u2010-\u2015]/g, '-')
    .replace(/\s+/g, ' ')
    .trim()
    .toUpperCase();
}

/**
 * A claiming allowance as published, or null.
 *
 * The feed sends "0" for "no claim", and printing "Claim 0" implies a weight
 * concession the horse does not get. Only a real allowance is printed, and the
 * figure is shown as published — no unit is invented for it.
 */
function realClaim(value: string | number | null | undefined): string | null {
  const raw = String(value ?? '').trim();
  if (!raw) return null;
  const n = Number.parseFloat(raw);
  if (Number.isFinite(n) && n <= 0) return null;
  return raw;
}

/** A form string is only printable when it is a form string, not a placeholder. */
export function realForm(value: Runner['form'] | null | undefined): string {
  const form = String(value ?? '').trim();
  if (!form) return '';
  if (['n/a', 'na', 'none', '?', 'unknown'].includes(form.toLowerCase())) return '';
  return form;
}

function edgeOf(runner: Runner | undefined): number | null {
  return typeof runner?.edge === 'number' && Number.isFinite(runner.edge) ? runner.edge : null;
}

function probabilityOf(runner: Runner | undefined): number | null {
  const p = runner?.winProbability;
  return typeof p === 'number' && Number.isFinite(p) && p > 0 && p <= 1 ? p : null;
}

function raceNumber(event: RaceEvent): number {
  const n = Number.parseInt(String(event.raceNumber ?? ''), 10);
  return Number.isFinite(n) ? n : 0;
}

function raceDayOf(event: RaceEvent): string {
  return event.race_day && /^\d{4}-\d{2}-\d{2}$/.test(event.race_day) ? event.race_day : DAY_UNKNOWN;
}

function normalizedCourse(course: string | null | undefined): string {
  return String(course ?? '').replace(/\s+/g, ' ').trim();
}

function meetingKey(event: RaceEvent): string {
  // The live board can emit the same course with stray whitespace (e.g.
  // "Fairview" and " Fairview" on 18 Dec 2026). One meeting must be one card.
  return `${normalizedCourse(event.course)}::${raceDayOf(event)}`;
}

/** A non-runner can be flagged by the feed or only in the published note. */
export function isNonRunner(runner: Runner): boolean {
  if (runner.non_runner === true) return true;
  const note = `${runner.timeForm ?? ''} ${runner.swarmInsight ?? ''} ${runner.runner_comments ?? ''}`;
  return /\bnon[- ]?runner\b/i.test(note);
}

/** The best value play in a race, by model edge. */
function pickRunner(event: RaceEvent): Runner | undefined {
  const withEdge = event.runners
    .filter(
      (r) =>
        !isNonRunner(r) &&
        typeof r.edge === 'number' &&
        Number.isFinite(r.edge),
    )
    .sort((a, b) => (b.edge as number) - (a.edge as number));
  if (withEdge.length > 0 && (withEdge[0].edge as number) > 0) return withEdge[0];
  const boardValue = event.aiSelections?.value;
  if (
    boardValue &&
    !isNonRunner(boardValue) &&
    !(_redFlaggedNote(boardValue) && _oddsValue(boardValue) >= 50)
  ) {
    return boardValue;
  }
  if (withEdge.length > 0) return withEdge[0];
  // UK/star cards: no measured edge, but the board still rates runners.
  const byStars = [...(event.runners ?? [])]
    .filter((r) => !isNonRunner(r) && typeof r.starRating === 'number' && (r.starRating as number) > 0)
    .sort((a, b) => (Number(b.starRating) || 0) - (Number(a.starRating) || 0));
  return byStars[0];
}

function _oddsValue(r: Runner | undefined): number {
  if (!r) return 0;
  const n = typeof r.odds === 'number' ? r.odds : Number.parseFloat(String(r.odds ?? ''));
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function _redFlaggedNote(runner: Runner): boolean {
  const text = String(runner.timeForm ?? runner.swarmInsight ?? '').toLowerCase();
  if (!text.trim()) return false;
  return [
    'of little account',
    'easily passed over',
    "can't be fancied",
    'cannot be fancied',
    "can't be recommended",
    'hard to recommend',
    'no chance',
    'tailed off',
    'never a factor',
    'always behind',
    'makes no appeal',
    'nothing to recommend',
  ].some((flag) => text.includes(flag));
}

function dangerRunner(event: RaceEvent): Runner | undefined {
  const pick = pickRunner(event);
  const isSame = (a: Runner | undefined, b: Runner | undefined) =>
    Boolean(a?.name && b?.name && a!.name.toLowerCase().trim() === b!.name.toLowerCase().trim());

  const boardOutsider = event.aiSelections?.outsider;
  if (boardOutsider && !isSame(boardOutsider, pick)) {
    // Trust the board's outsider unless it's an obvious red-flagged market-bottom
    // no-hoper (stale snapshots / old generator). The fixed backend now emits a
    // real one; this only catches the bad legacy case.
    const odds = _oddsValue(boardOutsider);
    const red = _redFlaggedNote(boardOutsider);
    const marketBottom = odds >= 50;
    if (!(red && marketBottom)) return boardOutsider;
  }

  const withEdge = (event.runners ?? [])
    .filter((r) => !isNonRunner(r) && typeof r.edge === 'number' && Number.isFinite(r.edge) && (r.edge as number) > 0)
    .sort((a, b) => (b.edge as number) - (a.edge as number));
  const valueDanger = withEdge.find((r) => !isSame(r, pick) && _oddsValue(r) >= 5.0);
  if (valueDanger) return valueDanger;

  // UK/star fallback: supported runner at a live price, not the longest shot.
  const candidates = (event.runners ?? [])
    .filter((r) => !isNonRunner(r) && !isSame(r, pick))
    .map((r) => ({ r, odds: _oddsValue(r), stars: Number(r.starRating) || 0 }))
    .filter((x) => x.odds >= 5.0 && x.odds <= 34.0 && x.stars >= 2 && !_redFlaggedNote(x.r))
    .sort((a, b) => b.stars - a.stars || b.odds - a.odds);
  if (candidates[0]) return candidates[0].r;

  // Last resort: highest odds that isn't the pick and isn't red-flagged.
  const fallback = [...(event.runners ?? [])]
    .filter((r) => !isNonRunner(r) && !isSame(r, pick) && !_redFlaggedNote(r))
    .sort((a, b) => _oddsValue(b) - _oddsValue(a))[0];
  return fallback && !isSame(fallback, pick) ? fallback : undefined;
}

/**
 * Which note describes this runner, and where did it come from?
 *
 * `timeForm` is the published TimeForm prose the dashboard shows as "Form
 * Insight". Swarm blurbs are only "insight" when they were researched
 * (`insightSource` web/chroma); a `field_only` blurb is generated from the
 * runner's own fields and is labelled as such.
 */
export function insightFor(runner: Runner): { text: string; kind: InsightKind | null } {
  const published = summariseFormInsight(runner.timeForm);
  if (published.text) return { text: published.text, kind: 'form' };

  const source = String(runner.insightSource ?? '').toLowerCase();
  const swarmSource = String(runner.swarmInsight ?? '');
  const swarm = looksLikePromptLeak(swarmSource)
    ? { text: '' }
    : summariseFormInsight(swarmSource, 2);
  if (swarm.text) {
    return {
      text: swarm.text,
      kind: source === 'web' || source === 'chroma' ? 'swarm' : 'field',
    };
  }

  const commentSource = String(runner.runner_comments ?? '');
  const comment = looksLikePromptLeak(commentSource)
    ? { text: '' }
    : summariseFormInsight(commentSource, 2);
  if (comment.text) return { text: comment.text, kind: 'comments' };

  return { text: '', kind: null };
}

function angleFor(pick: Runner | undefined, danger?: Runner | undefined): string {
  // The overview ANGLE column carries only our measured model edge. Published
  // form commentary is per-runner prose (it belongs to one horse, not the
  // race) and already prints under FORM NOTES next to that runner's name; a
  // nameless extract in this column left readers unable to tell whose comment
  // it was.
  // The text must name either the Top selection or the Value danger so the
  // reader knows which runner the angle refers to.
  const edge = edgeOf(pick);
  const price = realOdds(pick?.odds);
  const name = pick?.name?.trim();
  if (edge !== null && price !== null) {
    const who = name ? `Top selection ${name}` : 'Top selection';
    return `${who}: model edge ${edge > 0 ? '+' : ''}${edge.toFixed(1)}% against a captured price of ${price.toFixed(2)}.`;
  }
  if (edge !== null) {
    const who = name ? `Top selection ${name}` : 'Top selection';
    return `${who}: model edge ${edge > 0 ? '+' : ''}${edge.toFixed(1)}%; no price captured.`;
  }
  const dangerName = danger?.name?.trim();
  if (dangerName) return `Value danger ${dangerName}: no measured edge on this race.`;
  return 'No measured edge on this race.';
}

function verdictFor(runner: Runner, isPick: boolean, isDanger: boolean): string {
  const stored = String(runner.verdict ?? '').trim();
  if (stored) return stored;
  const edge = edgeOf(runner);
  if (isPick && edge !== null && edge > 0) {
    return `Top pick · +${edge.toFixed(1)}% edge at the captured price.`;
  }
  if (isDanger && edge !== null && edge > 0) return `Danger · +${edge.toFixed(1)}% edge.`;
  if (edge !== null && edge <= 0) return 'No edge at the captured price.';
  return 'No edge measured.';
}

/** Every meeting on the board, biggest card first. */
export function listRacecardMeetings(events: RaceEvent[]): RacecardMeeting[] {
  const byKey = new Map<string, RacecardMeeting>();

  for (const event of events) {
    const key = meetingKey(event);
    const existing = byKey.get(key);
    const runners = event.runners?.length ?? 0;
    if (existing) {
      existing.races += 1;
      existing.runners += runners;
    } else {
      byKey.set(key, {
        key,
        track: normalizedCourse(event.course),
        raceDay: raceDayOf(event),
        races: 1,
        runners,
      });
    }
  }

  return [...byKey.values()].sort(
    (a, b) => b.races - a.races || a.track.localeCompare(b.track),
  );
}

function finiteNumOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/**
 * A speed/CF rating is a positive figure.
 *
 * Computaform prints 0 for an unrated runner, and 0 is not a rating — the live
 * Wolverhampton card rendered "0", "52 / 0" and "63 / 0" where the source
 * published no figure. Values that are not positive become null and print a
 * dash, so the card never shows a rating nobody published.
 */
function ratingOrNull(value: unknown): number | null {
  const n = finiteNumOrNull(value);
  return n !== null && n > 0 ? n : null;
}

function findRaceEnrichment(
  enrichment: PdfEnrichmentData | null | undefined,
  raceNo: number,
): PdfEnrichmentRace | undefined {
  if (!enrichment?.available || !enrichment.races) return undefined;
  return (
    enrichment.races[String(raceNo)] ??
    enrichment.races[`R${raceNo}`] ??
    enrichment.races[`Race ${raceNo}`]
  );
}

function findRunnerEnrichment(
  enrichment: PdfEnrichmentData | null | undefined,
  raceNo: number,
  horseName: string,
): PdfEnrichmentRunner | undefined {
  if (!enrichment?.available || !enrichment.runners) return undefined;
  const runners = enrichment.runners;
  const clean = String(horseName ?? '').trim();
  if (!clean) return undefined;

  const upper = clean.toUpperCase();
  const direct =
    runners[`${raceNo}::${clean}`] ??
    runners[`${raceNo}::${upper}`] ??
    runners[clean] ??
    runners[upper];
  if (direct) return direct;

  // Second pass: same name, different typesetting (curly quotes, accents).
  // Keys are `${raceNo}::${NAME}`; the race number is preferred but a bare or
  // differently-numbered key still matches, because a wrong-race rating is
  // only ever used where the name itself is identical.
  const target = normalizeHorseName(clean);
  if (!target) return undefined;

  const targetRace = String(raceNo);
  let otherRace: PdfEnrichmentRunner | undefined;
  for (const [key, val] of Object.entries(runners)) {
    const sep = key.indexOf('::');
    const keyRace = sep === -1 ? null : key.slice(0, sep).trim();
    const keyName = sep === -1 ? key : key.slice(sep + 2);
    if (normalizeHorseName(keyName) !== target) continue;
    if (keyRace === null || keyRace === targetRace) return val;
    if (!otherRace) otherRace = val;
  }
  return otherRace;
}

function normalizeFormlines(
  items: Array<PdfEnrichmentCollateralFormline | string> | undefined,
): PdfEnrichmentCollateralFormline[] {
  if (!Array.isArray(items) || items.length === 0) return [];
  return items
    .map((entry): PdfEnrichmentCollateralFormline | null => {
      if (typeof entry === 'string') {
        const text = entry.trim();
        return text ? { text } : null;
      }
      if (entry && typeof entry === 'object') return entry;
      return null;
    })
    .filter((x): x is PdfEnrichmentCollateralFormline => x !== null);
}

function hasMeetingStats(stats: PdfEnrichmentMeetingStats | null | undefined): boolean {
  if (!stats) return false;
  return Boolean(
    (stats.top_jockeys && stats.top_jockeys.length > 0) ||
      (stats.whos_hot && stats.whos_hot.length > 0) ||
      (stats.top_trainers && stats.top_trainers.length > 0),
  );
}

/** True when the named runner is actually in this race and not scratched. */
function isActiveRunnerName(event: RaceEvent, name: string): boolean {
  const target = normalizeHorseName(name);
  if (!target) return false;
  return (event.runners ?? []).some(
    (r) => !isNonRunner(r) && normalizeHorseName(r.name) === target,
  );
}

/** True when the named runner is a non-runner on this race's board. */
function isScratchedName(event: RaceEvent, name: string): boolean {
  const target = normalizeHorseName(name);
  if (!target) return false;
  return (event.runners ?? []).some(
    (r) => isNonRunner(r) && normalizeHorseName(r.name) === target,
  );
}

/**
 * Computaform's "top speed" can name a horse that has since been scratched.
 * Fall back to the highest speed rating among the active runners instead of
 * recommending a non-runner.
 */
function activeTopSpeedHorse(
  event: RaceEvent,
  enrichment: PdfEnrichmentData | null | undefined,
  raceNo: number,
): string | null {
  let best: { name: string; rating: number } | null = null;
  for (const runner of event.runners ?? []) {
    if (isNonRunner(runner)) continue;
    const enrich = findRunnerEnrichment(enrichment, raceNo, runner.name);
    const rating = ratingOrNull(enrich?.speed_rating);
    if (rating === null) continue;
    if (!best || rating > best.rating) best = { name: runner.name, rating };
  }
  return best?.name ?? null;
}

export interface BuildRacecardOptions {
  edition?: RacecardEdition;
  /** ISO timestamp; defaults to now so the PDF reports its real generation time. */
  generatedAt?: string;
  /** Optional Computaform SA/UK PDF enrichment from /api/racing/pdf-enrichment. */
  enrichment?: PdfEnrichmentData | null;
  /** Optional preloaded Strike Tips logo data URL for the PDF banner. */
  logoDataUrl?: string | null;
  /** Optional real exotics plays for this meeting. */
  exotics?: RacecardPdfData['exotics'];
}

/**
 * Build a PDF-ready card for one meeting.
 *
 * Returns null when the meeting has no races — an empty card is never worth
 * downloading, and the caller should show an empty state instead.
 */
export function buildRacecardData(
  events: RaceEvent[],
  meetingKeyOrTrack: string,
  options: BuildRacecardOptions = {},
): RacecardPdfData | null {
  const meetings = listRacecardMeetings(events);
  const meeting =
    meetings.find((m) => m.key === meetingKeyOrTrack) ??
    meetings.find((m) => m.track === meetingKeyOrTrack) ??
    null;

  if (!meeting) return null;

  const races = events
    .filter((e) => meetingKey(e) === meeting.key)
    .sort((a, b) => raceNumber(a) - raceNumber(b));

  if (races.length === 0) return null;

  const generatedAt = options.generatedAt ?? new Date().toISOString();
  const edition = options.edition ?? 'single';
  const enrichment = options.enrichment?.available ? options.enrichment : null;

  const collateralByRace: Record<number, PdfEnrichmentCollateralFormline[]> = {};

  const summaryRows: RacecardSummaryRow[] = races.map((event) => {
    const raceNo = raceNumber(event);
    const pick = pickRunner(event);
    const danger = dangerRunner(event);
    const raceEnrich = findRaceEnrichment(enrichment, raceNo);
    const formlines = normalizeFormlines(raceEnrich?.collateral_formlines);
    if (formlines.length > 0) {
      collateralByRace[raceNo] = formlines;
    }

    const topCform = Array.isArray(raceEnrich?.top_cform)
      ? raceEnrich.top_cform
          .map((s) => String(s).trim())
          .filter((name) => name && !isScratchedName(event, name))
      : [];

    const rawTopSpeed = raceEnrich?.top_speed_horse?.trim() || null;
    const topSpeedHorse =
      rawTopSpeed && isActiveRunnerName(event, rawTopSpeed)
        ? rawTopSpeed
        : activeTopSpeedHorse(event, enrichment, raceNo);

    const exoticPlay = pick?.name && danger?.name
      ? `Swinger: ${pick.name} / ${danger.name}`
      : pick?.name
        ? `Win: ${pick.name}`
        : '';

    return {
      race: raceNo,
      top_pick: pick?.name ?? '',
      value_danger: danger?.name ?? '',
      exotic_play: exoticPlay,
      angle: angleFor(pick, danger),
      edge_pct: edgeOf(pick),
      probability: probabilityOf(pick),
      top_speed_horse: topSpeedHorse,
      top_cform: topCform.length > 0 ? topCform : null,
      tipster: raceEnrich?.tipster?.trim() || null,
      draw_bias: raceEnrich?.draw_bias?.trim() || null,
    };
  });

  const runnerRows: RacecardRunnerRow[] = races.flatMap((event) => {
    const pick = pickRunner(event);
    const danger = dangerRunner(event);
    const raceNo = raceNumber(event);

    return (event.runners ?? []).map((runner) => {
      const rawForm = realForm(runner.form);
      const insight = insightFor(runner);
      const runnerEnrich = findRunnerEnrichment(enrichment, raceNo, runner.name);

      return {
        race_no: raceNo,
        draw: typeof runner.draw === 'number' ? runner.draw : null,
        horse: runner.name,
        jockey_trainer: [runner.jockeyName, runner.trainerName ?? runner.trainer]
          .filter(Boolean)
          .join(' / '),
        odds: realOdds(runner.odds),
        speed_fig: ratingOrNull(runner.official_rating),
        speed_rating: ratingOrNull(runnerEnrich?.speed_rating),
        // UK Computaform publishes SR + HR, not a CF rating. Never relabel HR
        // as CF: a missing CF stays a dash.
        cf_rating: ratingOrNull(runnerEnrich?.cf_rating),
        jockey_win_pct: finiteNumOrNull(runnerEnrich?.jockey_win_pct),
        trainer_win_pct: finiteNumOrNull(runnerEnrich?.trainer_win_pct),
        days_since_run:
          typeof runner.daysSinceRun === 'number' ? runner.daysSinceRun : null,
        form_raw: rawForm,
        form_plain: formCell(rawForm),
        insight: insight.text,
        insight_kind: insight.kind,
        verdict: verdictFor(runner, runner === pick, runner === danger),
        pedigree: String(runner.pedigree ?? '').trim() || null,
        owner: String(runner.owner ?? '').trim() || null,
        gear: String(runner.gear ?? '').trim() || null,
        claim: realClaim(runner.jockey_claim),
        non_runner: isNonRunner(runner),
      };
    });
  });

  // Headline: best board picks across the card.
  // Prefer a measured positive edge (SA). When no edge exists (UK star cards),
  // fall back to the board's own value pick ranked by stars — honest, and never
  // labelled as a measured edge.
  const rankedByEdge = races
    .map((event) => ({ event, pick: pickRunner(event) }))
    .filter((entry) => {
      const edge = edgeOf(entry.pick);
      return edge !== null && edge > 0;
    })
    .sort((a, b) => (edgeOf(b.pick) as number) - (edgeOf(a.pick) as number));

  const starOf = (r: Runner | undefined): number =>
    typeof r?.starRating === 'number' && Number.isFinite(r.starRating) ? r.starRating : 0;

  const rankedByBoard = races
    .map((event) => ({ event, pick: pickRunner(event) }))
    .filter((entry) => Boolean(entry.pick?.name))
    .sort((a, b) => {
      const sa = starOf(a.pick);
      const sb = starOf(b.pick);
      if (sb !== sa) return sb - sa;
      const pa = probabilityOf(a.pick) ?? 0;
      const pb = probabilityOf(b.pick) ?? 0;
      if (pb !== pa) return pb - pa;
      const oa = realOdds(a.pick?.odds) ?? 999;
      const ob = realOdds(b.pick?.odds) ?? 999;
      return oa - ob;
    });

  const oddsOf = (r: Runner | undefined): number | null => realOdds(r?.odds);
  const isBankerPrice = (r: Runner | undefined): boolean => {
    const o = oddsOf(r);
    return o !== null && o <= 10.0;
  };
  const isLongshotPrice = (r: Runner | undefined): boolean => {
    const o = oddsOf(r);
    return o !== null && o >= 12.0;
  };

  const edgeRanked = rankedByEdge;
  const bankerRanked = edgeRanked.filter((e) => isBankerPrice(e.pick));
  const longshotRanked = edgeRanked.filter((e) => isLongshotPrice(e.pick));

  // NAP/NEXT BEST should be realistic bankers when available.
  const rankedForHeadline = bankerRanked.length > 0 ? bankerRanked : (edgeRanked.length > 0 ? edgeRanked : rankedByBoard);
  const napEntry = rankedForHeadline[0];
  const nextBestEntry = rankedForHeadline.find((entry, i) => i > 0 && entry.pick?.name !== napEntry?.pick?.name);
  const nap = napEntry?.pick;
  const nextBest = nextBestEntry?.pick;
  const napRace = napEntry?.event;
  const nextBestRace = nextBestEntry?.event;

  // Big-price value gets its own slot; never promote it as banker when a banker exists.
  const longshotEntry = longshotRanked.find((entry) => entry.pick?.name !== nap?.name && entry.pick?.name !== nextBest?.name)
    ?? (bankerRanked.length > 0 ? edgeRanked.find((entry) => isLongshotPrice(entry.pick) && entry.pick?.name !== nap?.name && entry.pick?.name !== nextBest?.name) : undefined);
  const valueLongshot = longshotEntry?.pick;
  const valueLongshotRace = longshotEntry?.event;

  const distance = napRace?.distance_m;
  const raceLabel = napRace
    ? `R${raceNumber(napRace)}${distance ? ` · ${distance}m` : ''}`
    : undefined;

  const edgeLabel = (pick: Runner | undefined): string | undefined => {
    const edge = edgeOf(pick);
    if (edge !== null && edge > 0) return `Edge ${edge.toFixed(1)}%`;
    const stars = starOf(pick);
    if (stars > 0) {
      // ASCII only: jsPDF's built-in Helvetica cannot encode Unicode stars.
      const count = Math.max(1, Math.min(5, Math.round(stars)));
      return `${count}/5 board pick`;
    }
    return pick?.name ? 'Board pick' : undefined;
  };

  const evidence: EvidenceRef[] = [
    { source: 'Live race board snapshot', as_of: generatedAt },
  ];

  if (races.some((event) => (event.runners ?? []).some((r) => r.timeForm))) {
    evidence.push({ source: 'TimeForm racecard commentary (published)', as_of: generatedAt });
  }

  if (races.some((event) => (event.runners ?? []).every((r) => !r.timeForm && r.swarmInsight))) {
    evidence.push({ source: 'Swarm form notes', as_of: generatedAt });
  }

  if (
    races.some((event) =>
      (event.runners ?? []).some((r) => r.gear || typeof r.daysSinceRun === 'number'),
    )
  ) {
    evidence.push({ source: 'Betfair SA extended form feed', as_of: generatedAt });
  }

  if (enrichment) {
    const pdfSource = enrichment.source_pdf
      ? `Computaform SA/UK PDF (${enrichment.source_pdf})`
      : 'Computaform SA/UK PDF';
    evidence.push({
      source: pdfSource,
      as_of: enrichment.meeting_date || generatedAt,
    });
  }

  const winningForm: WinningFormEnrichment | null =
    enrichment?.winning_form?.available ? enrichment.winning_form : null;
  if (winningForm) {
    evidence.push({
      source: 'Winning Form (published tips & strike rates)',
      as_of: winningForm.as_of || generatedAt,
    });
  }

  const notes: string[] = [
    'Form notes are extracts of published commentary, kept verbatim. The full note is on the dashboard.',
    'Prices are the last captured snapshot, not a live quote. Verify before acting.',
  ];

  if (runnerRows.some((r) => decodeFormCode(r.form_raw).decoded)) notes.push(FORM_LEGEND);
  if (runnerRows.some((r) => r.odds === null)) {
    notes.push('Runners without a captured price show a dash and carry no price-based angle.');
  }

  const meetingStats = hasMeetingStats(enrichment?.meeting_stats)
    ? enrichment?.meeting_stats ?? null
    : null;

  const hasMeasuredEdge = rankedByEdge.length > 0;
  const nextBestLabel = nextBestRace
    ? `R${raceNumber(nextBestRace)}${edgeLabel(nextBest) ? ` · ${edgeLabel(nextBest)}` : ''}`
    : edgeLabel(nextBest);
  const longshotLabel = valueLongshotRace
    ? `R${raceNumber(valueLongshotRace)}${edgeLabel(valueLongshot) ? ` · ${edgeLabel(valueLongshot)}` : ''}`
    : edgeLabel(valueLongshot);
  const raceNums = races.map((r) => raceNumber(r)).filter((n) => n > 0);
  const firstRace = raceNums.length ? Math.min(...raceNums) : null;
  const lastRace = raceNums.length ? Math.max(...raceNums) : null;
  const bestExotic = (nap?.name && firstRace !== null && lastRace !== null && lastRace - firstRace >= 2)
    ? `PA R${firstRace}-R${lastRace}: anchor ${nap.name}`
    : (nap?.name && nextBest?.name ? `Exacta/Swinger: ${nap.name} / ${nextBest.name}` : '');

  return {
    id: `${meeting.key}-${edition}`,
    track: meeting.track,
    race_day: meeting.raceDay,
    going: null, // the board does not publish going; never invent one
    edition,
    generated_at: generatedAt,
    headline: {
      nap: nap?.name,
      next_best: nextBest?.name,
      best_exotic: bestExotic,
      value_longshot: valueLongshot?.name,
      race_label: raceLabel,
      nap_note: nap ? (edgeLabel(nap) ? `${raceLabel ?? `R${raceNumber(napRace!)}`} · ${edgeLabel(nap)}` : raceLabel) : undefined,
      next_best_note: nextBest ? nextBestLabel : undefined,
      value_longshot_note: valueLongshot ? longshotLabel : undefined,
      note: hasMeasuredEdge
        ? `${bankerRanked.length > 0
            ? `${bankerRanked.length} banker-price edge play${bankerRanked.length === 1 ? '' : 's'} (<=10.0)`
            : `${rankedByEdge.length} of ${races.length} race${races.length === 1 ? '' : 's'} carry a measured model edge`}${longshotRanked.length > 0 ? `; ${longshotRanked.length} big-price value play${longshotRanked.length === 1 ? '' : 's'} shown separately` : ''}.`
        : 'No measured model edge on this card; headline picks follow the board rating.',
    },
    evidence,
    summaryRows,
    runnerRows,
    notes,
    ...(options.logoDataUrl ? { logoDataUrl: options.logoDataUrl } : {}),
    ...(Object.keys(collateralByRace).length > 0
      ? { collateral_formlines_by_race: collateralByRace }
      : {}),
    ...(meetingStats ? { meeting_stats: meetingStats } : {}),
    ...(enrichment?.source_pdf ? { enrichment_source: enrichment.source_pdf } : {}),
    ...(winningForm ? { winning_form: winningForm } : {}),
    ...(options.exotics && options.exotics.length > 0 ? { exotics: options.exotics } : {}),
  };
}
