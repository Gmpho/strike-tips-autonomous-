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
  RacecardEdition,
  RacecardPdfData,
  RacecardRunnerRow,
  RacecardSummaryRow,
} from '../types/racecard.ts';
import { decodeFormCode, FORM_LEGEND, formCell } from './formCode.ts';
import { summariseFormInsight } from './formInsight.ts';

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
  const withEdge = event.runners
    .filter((r) => typeof r.edge === 'number' && Number.isFinite(r.edge))
    .sort((a, b) => (b.edge as number) - (a.edge as number));
  return withEdge[1];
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
  const swarm = summariseFormInsight(runner.swarmInsight, 2);
  if (swarm.text) {
    return {
      text: swarm.text,
      kind: source === 'web' || source === 'chroma' ? 'swarm' : 'field',
    };
  }

  const comment = summariseFormInsight(runner.runner_comments, 2);
  if (comment.text) return { text: comment.text, kind: 'comments' };

  return { text: '', kind: null };
}

function angleFor(pick: Runner | undefined): string {
  const insight = summariseFormInsight(pick?.timeForm, 1).text;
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

export interface BuildRacecardOptions {
  edition?: RacecardEdition;
  /** ISO timestamp; defaults to now so the PDF reports its real generation time. */
  generatedAt?: string;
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

  const summaryRows: RacecardSummaryRow[] = races.map((event) => {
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

  const runnerRows: RacecardRunnerRow[] = races.flatMap((event) => {
    const pick = pickRunner(event);
    const danger = dangerRunner(event);
    const raceNo = raceNumber(event);

    return (event.runners ?? []).map((runner) => {
      const rawForm = realForm(runner.form);
      const insight = insightFor(runner);

      return {
        race_no: raceNo,
        draw: typeof runner.draw === 'number' ? runner.draw : null,
        horse: runner.name,
        jockey_trainer: [runner.jockeyName, runner.trainerName ?? runner.trainer]
          .filter(Boolean)
          .join(' / '),
        odds: realOdds(runner.odds),
        speed_fig: typeof runner.official_rating === 'number' ? runner.official_rating : null,
        days_since_run:
          typeof runner.daysSinceRun === 'number' ? runner.daysSinceRun : null,
        form_raw: rawForm,
        form_plain: formCell(rawForm),
        insight: insight.text,
        insight_kind: insight.kind,
        verdict: verdictFor(runner, runner === pick, runner === danger),
        pedigree: String(runner.pedigree ?? '').trim() || null,
        owner: String(runner.owner ?? '').trim() || null,
      };
    });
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

  const notes: string[] = [
    'Form notes are extracts of published commentary, kept verbatim. The full note is on the dashboard.',
    'Prices are the last captured snapshot, not a live quote. Verify before acting.',
  ];

  if (runnerRows.some((r) => decodeFormCode(r.form_raw).decoded)) notes.push(FORM_LEGEND);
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
