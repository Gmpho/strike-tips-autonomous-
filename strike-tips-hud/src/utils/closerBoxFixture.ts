// Synthetic Closer Box fixture — TEST DATA ONLY.
//
// This exists so the PDF renderer has a stable golden target and so the
// on-ramp for a fresh install has something to render before any live race
// has been published. It is never served as a real card: the generator only
// ever receives this through the golden test or an explicit `?fixture=1`
// preview flag.
//
// Note the deliberate gaps — one runner has no price, one has no rating, one
// has no Form Insight. Those must render as "—" / "N/A" and stay that way.

import type { RacecardPdfData } from '../types/closerBox.ts';

export const CLOSER_BOX_FIXTURE: RacecardPdfData = {
  id: 'fixture-kenilworth-2026-12-16-single',
  track: 'Kenilworth',
  race_day: '2026-12-16',
  going: 'Good',
  edition: 'single',
  generated_at: '2026-12-16T04:30:00+02:00',
  headline: {
    nap: 'Marching Mac',
    next_best: 'Winter Sonata',
    best_exotic: 'R5 Place Accumulator',
    race_label: 'R4 · 1600m',
    note: 'Paper ledger only. Edges are model probabilities against captured prices; no stake is implied.',
  },
  evidence: [
    { source: 'TAB4 racecard PDF', as_of: '2026-12-16T04:12:00+02:00' },
    { source: 'Edge KV odds snapshot', as_of: '2026-12-16T04:26:00+02:00' },
    {
      source: 'Betfair SA form feed',
      as_of: '2026-12-16T04:20:00+02:00',
      form_insight_id: 'fi-8f2c1a',
    },
  ],
  summaryRows: [
    {
      race: 1,
      top_pick: 'Copper Ridge',
      value_danger: 'Silent Verdict',
      exotic_play: 'Straight forecast',
      angle: 'Front-runner draws gate 1 over the short course.',
      edge_pct: 6.2,
      probability: 0.31,
    },
    {
      race: 2,
      top_pick: 'Lady Bastion',
      value_danger: 'Golden Dhow',
      exotic_play: 'Quinella box (3)',
      angle: 'Two credible leaders and nothing else priced under 10.0.',
      edge_pct: 3.8,
      probability: 0.24,
    },
    {
      race: 3,
      top_pick: 'Thunder Reserve',
      value_danger: 'Capetown Sam',
      exotic_play: 'Trifecta key',
      angle: 'Handicap compressed; the market has no opinion worth following.',
      edge_pct: null,
      probability: null,
    },
    {
      race: 4,
      top_pick: 'Marching Mac',
      value_danger: 'Winter Sonata',
      exotic_play: 'Exacta straight',
      angle: 'Steps up in trip second-up out; price still reflects the maiden run.',
      edge_pct: 9.4,
      probability: 0.36,
    },
    {
      race: 5,
      top_pick: 'Harbour Lights',
      value_danger: 'First Sip',
      exotic_play: 'Place accumulator anchor',
      angle: 'Consistent placings, priced as a win-only proposition.',
      edge_pct: 4.1,
      probability: 0.28,
    },
  ],
  runnerRows: [
    {
      race_no: 4,
      draw: 3,
      horse: 'Marching Mac',
      jockey_trainer: 'R Fourie / G Kotzen',
      odds: 4.5,
      speed_fig: 92,
      verdict: 'Top pick — edge holds at the captured price.',
      form: '3-1-2',
    },
    {
      race_no: 4,
      draw: 7,
      horse: 'Winter Sonata',
      jockey_trainer: 'C Orffer / J Snaith',
      odds: 6.0,
      speed_fig: 88,
      verdict: 'Next best — the danger if the pace collapses.',
      form: '2-4-1',
    },
    {
      race_no: 4,
      draw: 1,
      horse: 'Quiet Rebellion',
      jockey_trainer: 'A Domeyer / C Bass-Robinson',
      odds: 9.5,
      speed_fig: null,
      verdict: 'Monitor — no rating captured, no stake case.',
      form: 'N/A',
    },
    {
      race_no: 4,
      draw: 9,
      horse: 'Peregrine Blue',
      jockey_trainer: 'L Mxothwa / B Crawford',
      odds: null,
      speed_fig: 74,
      verdict: 'No price captured at generation time.',
      form: 'N/A',
    },
    {
      race_no: 5,
      draw: 2,
      horse: 'Harbour Lights',
      jockey_trainer: 'G Lerena / S Tarry',
      odds: 3.8,
      speed_fig: 95,
      verdict: 'Place anchor — priced for the win, paid for the place.',
      form: '1-2-3',
    },
    {
      race_no: 5,
      draw: 6,
      horse: 'First Sip',
      jockey_trainer: 'K de Melo / D Kannemeyer',
      odds: 7.5,
      speed_fig: 84,
      verdict: 'Danger — needs the early lead to be worth it.',
      form: '4-1-5',
    },
  ],
  notes: [
    'Prices are the last captured snapshot, not a live quote. Verify before acting.',
    'USA meetings appear in analysis only and never carry a stake row.',
  ],
};
