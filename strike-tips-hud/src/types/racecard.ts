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
  /** Top selection model win probability 0..1. null when unknown. */
  probability: number | null;
  /** Computaform top speed horse for this race, when available. */
  top_speed_horse?: string | null;
  /** Computaform top 3 CFORM ratings horses, when available. */
  top_cform?: string[] | null;
  /** Published tipster selection for this race, when available. */
  tipster?: string | null;
  /** Published draw bias summary for this race, when available. */
  draw_bias?: string | null;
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
  /** Computaform speed rating (SA/UK), null when unavailable. */
  speed_rating?: number | null;
  /** Computaform CF / HR rating, null when unavailable. */
  cf_rating?: number | null;
  /** Jockey win percentage from Computaform stats, null when unavailable. */
  jockey_win_pct?: number | null;
  /** Trainer win percentage from Computaform stats, null when unavailable. */
  trainer_win_pct?: number | null;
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
  /** Published tack, e.g. "Blinkers" or "Hood · Tongue Tie". null when none published. */
  gear?: string | null;
  /** Jockey claiming allowance as published. null when none or not published. */
  claim?: string | null;
  /** Board's own non-runner flag. Never inferred from the jockey name. */
  non_runner?: boolean;
}

/** One entry in meeting-level jockey/trainer statistics. */
export interface PdfEnrichmentStatEntry {
  name: string;
  wins?: number | null;
  runs?: number | null;
  win_pct?: number | null;
  places?: number | null;
  first3_pct?: number | null;
  stakes?: string | number | null;
  detail?: string | null;
}

/** Meeting-level statistics from Computaform SA/UK PDFs. */
export interface PdfEnrichmentMeetingStats {
  top_jockeys?: PdfEnrichmentStatEntry[];
  whos_hot?: PdfEnrichmentStatEntry[];
  top_trainers?: PdfEnrichmentStatEntry[];
}

/** One collateral formline entry for a race. */
export interface PdfEnrichmentCollateralFormline {
  race?: string | number | null;
  date?: string | null;
  track?: string | null;
  distance?: string | null;
  going?: string | null;
  winner?: string | null;
  runner?: string | null;
  margin?: string | null;
  weight?: string | null;
  text?: string | null;
  [key: string]: unknown;
}

/** Per-race enrichment payload from GET /api/racing/pdf-enrichment. */
export interface PdfEnrichmentRace {
  top_speed_horse?: string | null;
  top_cform?: string[];
  tipster?: string | null;
  draw_bias?: string | null;
  collateral_formlines?: Array<PdfEnrichmentCollateralFormline | string>;
  down_in_class?: string | null;
  betting?: string | null;
}

/** Per-runner enrichment payload from GET /api/racing/pdf-enrichment. */
export interface PdfEnrichmentRunner {
  speed_rating?: number | null;
  cf_rating?: number | null;
  hr?: number | null;
  jockey_win_pct?: number | null;
  trainer_win_pct?: number | null;
  jt_stat?: string | null;
  jockey_stats?: string | null;
  trainer_stats?: string | null;
  pdf_comment?: string | null;
}

/** Published Winning Form legacy intel (SA only). Never blended with model edges. */
export interface WinningFormPick {
  race: number;
  horse: string;
  number: number;
  note?: string | null;
}

export interface WinningFormStarPick {
  stars?: number;
  horse: string;
  number: number;
  jockey?: string | null;
}

export interface WinningFormMagicTips {
  top_bet?: WinningFormPick | null;
  value_bet?: WinningFormPick | null;
  best_bets?: WinningFormPick[];
  races?: Record<string, WinningFormStarPick[]>;
}

export interface WinningFormMoneyHorse {
  race: number;
  number: number;
  horse: string;
  backing?: string | null;
  op?: string | null;
  sp?: string | null;
  finish?: string | null;
  comment?: string | null;
  date?: string | null;
  course?: string | null;
  class?: string | null;
  distance?: string | null;
  jockey?: string | null;
  /** Specialists / Important Changes use `note` instead of a run comment. */
  note?: string | null;
}

export interface WinningFormMoneyHorses {
  runners?: WinningFormMoneyHorse[];
  specialists?: WinningFormMoneyHorse[];
  important?: WinningFormMoneyHorse[];
  notes?: WinningFormMoneyHorse[];
}

export interface WinningFormStatBlock {
  runs?: number | null;
  wins?: number | null;
  seconds?: number | null;
  thirds?: number | null;
  win_pct?: number | null;
  place_pct?: number | null;
}

export interface WinningFormHotEntry {
  name: string;
  hot?: number | null;
  last30?: WinningFormStatBlock;
  course?: WinningFormStatBlock;
  season?: WinningFormStatBlock;
  los_seq?: number | null;
}

export interface WinningFormWhosHot {
  jockeys?: WinningFormHotEntry[];
  trainers?: WinningFormHotEntry[];
}

export interface WinningFormPredict {
  number: number;
  horse: string;
  pred_lbh?: number | null;
  jockey?: string | null;
  mass?: number | null;
  draw?: number | null;
  mr?: number | null;
}

export interface WinningFormPredicts {
  races?: Record<string, WinningFormPredict[]>;
}

export interface WinningFormJtCombo {
  trainer: string;
  jockey: string;
  runs?: number | null;
  wins?: number | null;
  seconds?: number | null;
  thirds?: number | null;
  win_pct?: number | null;
  place_pct?: number | null;
}

export interface WinningFormJtCombos {
  races?: Record<string, WinningFormJtCombo[]>;
}

/** Cached Winning Form payload attached by /api/racing/pdf-enrichment. */
export interface WinningFormEnrichment {
  available: boolean;
  source?: string | null;
  as_of?: string | null;
  stale?: boolean;
  degraded_sections?: string[];
  /** Present when unavailable (e.g. "not_cached"). */
  reason?: string | null;
  /** True when a background refresh was queued after a cache miss. */
  refresh_queued?: boolean;
  magic_tips?: WinningFormMagicTips;
  money_horses?: WinningFormMoneyHorses;
  whos_hot?: WinningFormWhosHot;
  wf_predicts?: WinningFormPredicts;
  jt_combos?: WinningFormJtCombos;
}

/** Response contract for GET /api/racing/pdf-enrichment?track=...&race_day=... */
export interface PdfEnrichmentData {
  available: boolean;
  source_pdf?: string | null;
  meeting_date?: string | null;
  races?: Record<string, PdfEnrichmentRace>;
  runners?: Record<string, PdfEnrichmentRunner>;
  meeting_stats?: PdfEnrichmentMeetingStats | null;
  /** Optional cached Winning Form published intel (SA). Never fetched on click. */
  winning_form?: WinningFormEnrichment | null;
}

/** Header KPI strip. Any field may be absent; the renderer prints "—". */
export interface RacecardHeadline {
  nap?: string;
  next_best?: string;
  best_exotic?: string;
  /** Big-price value play (not a banker) when a >10.0 edge pick exists. */
  value_longshot?: string;
  /** Race label for the headline plays, e.g. "R4 · 1600m". */
  race_label?: string;
  /** Honest support label for NAP, e.g. "Edge 12.4%" or "★★★ board pick". */
  nap_note?: string;
  /** Honest support label for NEXT BEST. */
  next_best_note?: string;
  /** Honest support label for VALUE LONGSHOT. */
  value_longshot_note?: string;
  /** Short computed line under the KPI card — never a fabricated claim. */
  note?: string;
}

/** Minimal exotic play for PDF (real API data only). */
export interface RacecardExoticCombination {
  race: number;
  banker?: string | number | null;
  savers?: Array<string | number> | null;
  distance_m?: number | null;
}

export interface RacecardExoticPlay {
  pool: string;
  legs: number[];
  combinations?: RacecardExoticCombination[] | null;
  estimated_combinations?: number | null;
  estimated_dividend?: number | null;
  reasoning?: string | null;
  source?: string | null;
  official?: Record<string, number[]> | null;
  event_date?: string | null;
  track?: string | null;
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
  /** Optional cached Strike Tips logo data URL for the PDF banner. */
  logoDataUrl?: string | null;
  /** Optional collateral formlines keyed by race number (capped at 8 rows in PDF). */
  collateral_formlines_by_race?: Record<number, PdfEnrichmentCollateralFormline[]>;
  /** Optional meeting-level jockey/trainer statistics from Computaform SA/UK. */
  meeting_stats?: PdfEnrichmentMeetingStats | null;
  /** Optional Computaform SA/UK PDF source identifier. */
  enrichment_source?: string | null;
  /** Optional published Winning Form tips & strike rates (separate source). */
  winning_form?: WinningFormEnrichment | null;
  /** Optional real exotics plays for this meeting (AI analysis / TAB reference). */
  exotics?: RacecardExoticPlay[] | null;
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
