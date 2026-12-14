// PDF Picks data contract.
//
// Every number printed in the PDF must be traceable to an `evidence` entry or
// marked as published form. Anything the board doesn't actually know stays
// null and the renderer prints "—". That rule is the point of the product: no
// invented confidence, no guessed venues, no fake prices, no fabricated form
// prose. The Python mirror lives in `core_agent/schemas/racecard_pdf.py`.

export type RacecardEdition = 'single' | 'daily' | 'monthly';

/** Where a printed figure came from. `as_of` is an ISO timestamp (SAST day). */
export interface EvidenceRef {
  source: string;
  as_of: string;
  /** Row id in the form-insights store when the figure is a stored insight. */
  form_insight_id?: string;
}

/** One row of the meeting overview table (one race). */
export interface RacecardSummaryRow {
  race: number;
  top_pick: string;
  value_danger: string;
  exotic_play: string;
  angle: string;
  /** Edge in percent (e.g. 8.4 = +8.4%). null when the model has no edge. */
  edge_pct: number | null;
  /** Model win probability 0..1. null when unknown. */
  probability: number | null;
}

/** Which source a runner's insight text came from. */
export type InsightKind = 'form' | 'swarm' | 'field' | 'comments';

/** One row of a per-race runner table, plus its embedded form note. */
export interface RacecardRunnerRow {
  race_no: number;
  draw: number | null;
  horse: string;
  jockey_trainer: string;
  /** Decimal price. null = no real price captured; never print "SP". */
  odds: number | null;
  /** Official rating / speed figure when a real one exists. */
  speed_fig: number | null;
  days_since_run: number | null;
  /** Raw published form code, e.g. "3121/30". Empty when not published. */
  form_raw: string;
  /** Plain-English running line, e.g. "Last 6: 3rd, won, 2nd, won / 3rd, unplaced". */
  form_plain: string;
  /** Verbatim extract of the published Form Insight (see formInsight.ts). */
  insight: string;
  /** Provenance of `insight`: only 'form' may be labelled "Form Insight". */
  insight_kind: InsightKind | null;
  verdict: string;
  pedigree: string | null;
  owner: string | null;
}

/** Header KPI strip. Any field may be absent; the renderer prints "—". */
export interface RacecardHeadline {
  nap?: string;
  next_best?: string;
  best_exotic?: string;
  /** Race label for the headline plays, e.g. "R4 · 1600m". */
  race_label?: string;
  /** Short computed line under the KPI card — never a fabricated claim. */
  note?: string;
}

export interface RacecardPdfData {
  id: string;
  /** Meeting name as published. Never invented. */
  track: string;
  /** SAST race day, YYYY-MM-DD. */
  race_day: string;
  going: string | null;
  edition: RacecardEdition;
  /** ISO timestamp the card was generated. */
  generated_at: string;
  headline?: RacecardHeadline | null;
  evidence: EvidenceRef[];
  summaryRows: RacecardSummaryRow[];
  runnerRows: RacecardRunnerRow[];
  /** Optional operator notes printed as footnotes. */
  notes?: string[];
}

/** Human label used in the banner and the filename. */
export function editionLabel(edition: RacecardEdition): string {
  switch (edition) {
    case 'single':
      return 'Single Card';
    case 'daily':
      return 'Daily Unlimited';
    case 'monthly':
      return 'Monthly Review';
    default:
      return 'PDF Picks';
  }
}

/** Label for the form-note block, keyed to where the text really came from. */
export function insightLabel(kind: InsightKind | null): string {
  switch (kind) {
    case 'form':
      return 'Form Insight (extract)';
    case 'swarm':
      return 'Swarm Insight (extract)';
    case 'comments':
      return 'Racecard comment';
    case 'field':
      return 'Field note';
    default:
      return 'Form Insight (extract)';
  }
}
