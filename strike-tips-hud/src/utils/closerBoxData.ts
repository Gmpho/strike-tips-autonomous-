// Map the live race board onto the Closer Box data contract.
//
// This module is the only place that decides what counts as a printable fact.
// Anything the board doesn't actually know becomes null — the PDF then prints
// "—" instead of a number someone might act on. No venue, price or result is
// ever inferred here.

import type { RaceEvent, Runner } from '../types/index.ts';
import type {
  CloserBoxEdition,
  CloserBoxRunnerRow,
  CloserBoxSummaryRow,
  EvidenceRef,
  RacecardPdfData,
} from '../types/closerBox.ts';

export interface CloserBoxMeeting {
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

/** A form string is only printable when it is a form string, not a placeholder. */
function realForm(value: Runner['form']): string {
  const form = String(value ?? '').trim();
  if (!form) return 'N/A';
  if (['n/a', 'na', '-', '--', 'none', '?', 'unknown'].includes(form.toLowerCase())) return 'N/A';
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

function meetingKey(event: RaceEvent): string {
  return `${event.course}::${raceDayOf(event)}`;
}

/** The best value play in a race, by model edge. */
function pickRunner(event: RaceEvent): Runner | undefined {
  const withEdge = event.runners
    .filter((r) => typeof r.edge === 'number' && Number.isFinite(r.edge))
    .sort((a, b) => (b.edge as number) - (a.edge as number));
  if (withEdge.length > 0 && (withEdge[0].edge as number) > 0) return withEdge[0];
  return event.aiSelections?.value ?? withEdge[0];
}

function dangerRunner(event: RaceEvent): Runner | undefined {
  if (event.aiSelections?.outsider) return event.aiSelections.outsider;
  // Second-highest positive edge is the honest "danger" when the board has one.
  const withEdge = event.runners
    .filter((r) => typeof r.edge === 'number' && Number.isFinite(r.edge))
    .sort((a, b) => (b.edge as number) - (a.edge as number));
  return withEdge[1];
}

function angleFor(pick: Runner | undefined): string {
  const insight = String(pick?.swarmInsight ?? '').trim();
  if (insight) return insight;
  const edge = edgeOf(pick);
  const price = realOdds(pick?.odds);
  if (edge !== null && price !== null) {
    return `Model edge ${edge > 0 ? '+' : ''}${edge.toFixed(1)}% against a captured price of ${price.toFixed(2)}.`;
  }
  if (edge !== null) {
    return `Model edge ${edge > 0 ? '+' : ''}${edge.toFixed(1)}%; no price captured.`;
  }
  return 'No measured edge on this race.';
}

function verdictFor(runner: Runner, isPick: boolean, isDanger: boolean): string {
  const stored = String(runner.verdict ?? '').trim();
  if (stored) return stored;
  const edge = edgeOf(runner);
  if (isPick && edge !== null && edge > 0) return `Top pick · +${edge.toFixed(1)}% edge at the captured price.`;
  if (isDanger && edge !== null && edge > 0) return `Danger · +${edge.toFixed(1)}% edge.`;
  if (edge !== null && edge <= 0) return 'No edge at the captured price.';
  return 'No edge measured.';
}

/** Every meeting on the board, biggest card first. */
export function listCloserBoxMeetings(events: RaceEvent[]): CloserBoxMeeting[] {
  const byKey = new Map<string, CloserBoxMeeting>();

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
        track: event.course,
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

export interface BuildCloserBoxOptions {
  edition?: CloserBoxEdition;
  /** ISO timestamp; defaults to now so the PDF reports its real generation time. */
  generatedAt?: string;
}

/**
 * Build a PDF-ready card for one meeting.
 *
 * Returns null when the meeting has no races — an empty card is never worth
 * downloading, and the caller should show an empty state instead.
 */
export function buildCloserBoxData(
  events: RaceEvent[],
  meetingKeyOrTrack: string,
  options: BuildCloserBoxOptions = {},
): RacecardPdfData | null {
  const meetings = listCloserBoxMeetings(events);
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

  const summaryRows: CloserBoxSummaryRow[] = races.map((event) => {
    const pick = pickRunner(event);
    const danger = dangerRunner(event);
    return {
      race: raceNumber(event),
      top_pick: pick?.name ?? '',
      value_danger: danger?.name ?? '',
      // Exotic construction lives in the exotics board, not the race board.
      // Leaving it blank prints "—" rather than guessing a pool.
      exotic_play: '',
      angle: angleFor(pick),
      edge_pct: edgeOf(pick),
      probability: probabilityOf(pick),
    };
  });

  const runnerRows: CloserBoxRunnerRow[] = races.flatMap((event) => {
    const pick = pickRunner(event);
    const danger = dangerRunner(event);
    const raceNo = raceNumber(event);

    return (event.runners ?? []).map((runner) => ({
      race_no: raceNo,
      draw: typeof runner.draw === 'number' ? runner.draw : null,
      horse: runner.name,
      jockey_trainer: [runner.jockeyName, runner.trainerName ?? runner.trainer]
        .filter(Boolean)
        .join(' / '),
      odds: realOdds(runner.odds),
      speed_fig: typeof runner.official_rating === 'number' ? runner.official_rating : null,
      verdict: verdictFor(runner, runner === pick, runner === danger),
      form: realForm(runner.form),
    }));
  });

  // Headline: the two biggest measured edges across the card.
  const ranked = races
    .map((event) => ({ event, pick: pickRunner(event) }))
    .filter((entry) => edgeOf(entry.pick) !== null)
    .sort((a, b) => (edgeOf(b.pick) as number) - (edgeOf(a.pick) as number));

  const nap = ranked[0]?.pick;
  const nextBest = ranked[1]?.pick;
  const napRace = ranked[0]?.event;

  const distance = napRace?.distance_m;
  const raceLabel = napRace
    ? `R${raceNumber(napRace)}${distance ? ` · ${distance}m` : ''}`
    : undefined;

  const evidence: EvidenceRef[] = [
    { source: 'Live race board snapshot', as_of: generatedAt },
  ];

  const hasRealForm = runnerRows.some((r) => r.form !== 'N/A');
  if (hasRealForm) {
    evidence.push({ source: 'Form grid as published on the racecard', as_of: generatedAt });
  }

  const hasBetfairGear = races.some((event) =>
    (event.runners ?? []).some((r) => r.gear || typeof r.daysSinceRun === 'number'),
  );
  if (hasBetfairGear) {
    evidence.push({ source: 'Betfair SA extended form feed', as_of: generatedAt });
  }

  const notes: string[] = [
    'Prices are the last captured snapshot, not a live quote. Verify before acting.',
    'Paper analysis only. No stake is implied by this card.',
  ];
  if (runnerRows.some((r) => r.odds === null)) {
    notes.push('Runners without a captured price show a dash and carry no price-based angle.');
  }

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
      best_exotic: '',
      race_label: raceLabel,
      note:
        ranked.length > 0
          ? `${ranked.length} of ${races.length} race${races.length === 1 ? '' : 's'} carry a measured model edge. Everything else is left blank on purpose.`
          : 'No race on this card carries a measured model edge yet.',
    },
    evidence,
    summaryRows,
    runnerRows,
    notes,
  };
}
