// Temperature-scaled Softmax win probability engine for Strike Tips Predictor.
// Guarantees runner probabilities sum cleanly to 100.0% with honest edge flags.

import { decimalToFractional, parseOddsToDecimal } from './betting-calculators';

export type GoingCondition =
  | 'Firm'
  | 'Good to Firm'
  | 'Good'
  | 'Good to Soft'
  | 'Soft'
  | 'Heavy';

export const GOING_CONDITIONS: GoingCondition[] = [
  'Firm',
  'Good to Firm',
  'Good',
  'Good to Soft',
  'Soft',
  'Heavy',
];

const GOING_INDEX: Record<GoingCondition, number> = {
  Firm: 0,
  'Good to Firm': 1,
  Good: 2,
  'Good to Soft': 3,
  Soft: 4,
  Heavy: 5,
};

export interface PredictionWeights {
  form: number;
  tipsters: number;
  track: number;
  connections: number;
  market: number;
}

export const DEFAULT_PREDICTION_WEIGHTS: PredictionWeights = {
  form: 30,
  tipsters: 20,
  track: 20,
  connections: 15,
  market: 15,
};

export interface RunnerModelInput {
  id: string;
  name: string;
  oddsInput: string;
  formScore: number; // 1..10
  tipsterScore: number; // 1..10
  trackFit: number; // 1..10
  connectionsScore: number; // 1..10
  note?: string;
}

export type ValueSignal = 'Value' | 'Fair' | 'Short' | 'No Odds';

export interface RunnerPrediction {
  id: string;
  name: string;
  decimalOdds: number | null;
  compositeScore: number;
  adjustedTrackFit: number;
  winProbPct: number;
  impliedMarketProbPct: number | null;
  fairDecimalOdds: number;
  fairFractionalOdds: string;
  edgePct: number | null;
  signal: ValueSignal;
}

function clamp(n: number, min: number, max: number): number {
  if (!Number.isFinite(n)) return min;
  return Math.min(max, Math.max(min, n));
}

function adjustTrackFitForGoing(
  baseTrackFit: number,
  baselineGoing: GoingCondition,
  selectedGoing: GoingCondition,
  note?: string,
): number {
  const delta = GOING_INDEX[selectedGoing] - GOING_INDEX[baselineGoing];
  if (delta === 0) return clamp(baseTrackFit, 1, 10);

  const lower = (note ?? '').toLowerCase();
  const likesSoft = /soft|heavy|wet|mud|stay|stamina/.test(lower);
  const likesFast = /firm|fast|quick|speed|dry/.test(lower);

  let shift = 0;
  if (delta > 0) {
    // Ground turned softer
    shift = likesSoft ? Math.min(1.2, delta * 0.45) : likesFast ? -Math.min(1.2, delta * 0.4) : -delta * 0.1;
  } else {
    // Ground turned firmer
    shift = likesFast ? Math.min(1.2, Math.abs(delta) * 0.45) : likesSoft ? -Math.min(1.2, Math.abs(delta) * 0.4) : 0;
  }
  return clamp(Number((baseTrackFit + shift).toFixed(2)), 1, 10);
}

export function runSoftmaxPrediction(
  runners: RunnerModelInput[],
  weights: PredictionWeights,
  sharpness: number,
  selectedGoing: GoingCondition,
  baselineGoing: GoingCondition = 'Good',
): RunnerPrediction[] {
  if (runners.length === 0) return [];

  const parsedOdds = runners.map((r) => parseOddsToDecimal(r.oddsInput));
  const rawImplied = parsedOdds.map((o) => (o && o > 1 ? 1 / o : null));
  const impliedSum = rawImplied.reduce<number>((sum, p) => sum + (p ?? 0), 0);

  // Convert normalized market share onto a 1..10 factor scale so all 5 weights stay comparable
  const avgShare = runners.length > 0 ? 1 / runners.length : 0.2;
  const normalizedMarketScores = rawImplied.map((p) => {
    if (p === null || impliedSum <= 0) return 5.0;
    const share = p / impliedSum;
    return clamp(5 + (share - avgShare) * 14, 1, 10);
  });

  const activeWeightSum =
    Math.max(0, weights.form) +
    Math.max(0, weights.tipsters) +
    Math.max(0, weights.track) +
    Math.max(0, weights.connections) +
    Math.max(0, weights.market);

  const denom = activeWeightSum > 0 ? activeWeightSum : 1;

  const adjustedTrack = runners.map((r) =>
    adjustTrackFitForGoing(r.trackFit, baselineGoing, selectedGoing, r.note),
  );

  const scores = runners.map((r, i) => {
    if (activeWeightSum === 0) return 5.0;
    return (
      (clamp(r.formScore, 1, 10) * Math.max(0, weights.form) +
        clamp(r.tipsterScore, 1, 10) * Math.max(0, weights.tipsters) +
        adjustedTrack[i] * Math.max(0, weights.track) +
        clamp(r.connectionsScore, 1, 10) * Math.max(0, weights.connections) +
        normalizedMarketScores[i] * Math.max(0, weights.market)) /
      denom
    );
  });

  const temp = clamp(sharpness, 0.2, 3.0);
  const maxScore = Math.max(...scores);
  const expVals = scores.map((s) => Math.exp((s - maxScore) * temp));
  const expSum = expVals.reduce((acc, v) => acc + v, 0);

  // Round to 1 decimal while guaranteeing exact sum === 100.0%
  const rawPcts = expVals.map((v) => (expSum > 0 ? (v / expSum) * 100 : 100 / runners.length));
  const roundedPcts = rawPcts.map((p) => Math.round(p * 10) / 10);
  const diffTenths = Math.round((100 - roundedPcts.reduce((a, b) => a + b, 0)) * 10);
  if (diffTenths !== 0 && roundedPcts.length > 0) {
    let maxIdx = 0;
    for (let i = 1; i < roundedPcts.length; i++) {
      if (roundedPcts[i] > roundedPcts[maxIdx]) maxIdx = i;
    }
    roundedPcts[maxIdx] = Number((roundedPcts[maxIdx] + diffTenths / 10).toFixed(1));
  }

  return runners
    .map((r, i): RunnerPrediction => {
      const probPct = Math.max(0.1, roundedPcts[i]);
      const fairDecimal = 100 / probPct;
      const impliedPct =
        parsedOdds[i] !== null && parsedOdds[i]! > 1
          ? Number(((1 / parsedOdds[i]!) * 100).toFixed(1))
          : null;
      const edgePct = impliedPct !== null ? Number((probPct - impliedPct).toFixed(1)) : null;

      let signal: ValueSignal = 'No Odds';
      if (edgePct !== null) {
        if (edgePct >= 3) signal = 'Value';
        else if (edgePct <= -3) signal = 'Short';
        else signal = 'Fair';
      }

      return {
        id: r.id,
        name: r.name,
        decimalOdds: parsedOdds[i],
        compositeScore: Number(scores[i].toFixed(2)),
        adjustedTrackFit: adjustedTrack[i],
        winProbPct: probPct,
        impliedMarketProbPct: impliedPct,
        fairDecimalOdds: Number(fairDecimal.toFixed(2)),
        fairFractionalOdds: decimalToFractional(fairDecimal),
        edgePct,
        signal,
      };
    })
    .sort((a, b) => b.winProbPct - a.winProbPct);
}
