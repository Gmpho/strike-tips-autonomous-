// Pure betting math utilities: odds conversion, multi-bet & Each-Way calculator,
// and Dutching stake splitter. Zero external dependencies, NaN-safe.

export type OddsInputFormat = 'decimal' | 'fractional' | 'american';

export type MultiBetType =
  | 'singles'
  | 'doubles'
  | 'trebles'
  | 'accumulator'
  | 'yankee'
  | 'lucky15';

export interface MultiBetResult {
  type: MultiBetType;
  label: string;
  betsCount: number;
  totalStake: number;
  ewTotalStake: number;
  projectedWinReturn: number;
  projectedPlaceReturn: number;
  projectedTotalReturn: number;
  projectedProfit: number;
  valid: boolean;
  note?: string;
}

export interface DutchingEntry {
  id: string;
  label: string;
  decimalOdds: number;
}

export interface DutchingRow extends DutchingEntry {
  impliedPct: number;
  stake: number;
  payout: number;
  profit: number;
}

export interface DutchingResult {
  rows: DutchingRow[];
  totalStake: number;
  overroundPct: number;
  projectedPayout: number;
  projectedProfit: number;
  hasEdge: boolean;
}

export function parseOddsToDecimal(raw: string | number | null | undefined): number | null {
  if (typeof raw === 'number') {
    return Number.isFinite(raw) && raw > 1 ? raw : null;
  }
  if (!raw) return null;
  const s = String(raw).trim().toUpperCase();
  if (!s) return null;
  if (s === 'EVS' || s === 'EVEN' || s === 'EVENS') return 2.0;

  // Fractional: e.g. "5/2" or "7-4"
  const fracMatch = /^(\d+(?:\.\d+)?)\s*[/-]\s*(\d+(?:\.\d+)?)$/.exec(s);
  if (fracMatch) {
    const num = Number(fracMatch[1]);
    const den = Number(fracMatch[2]);
    if (Number.isFinite(num) && Number.isFinite(den) && num > 0 && den > 0) {
      return Number((1 + num / den).toFixed(4));
    }
    return null;
  }

  // American: e.g. "+150" or "-120"
  if (/^[+-]\d+$/.test(s)) {
    const val = Number(s);
    if (!Number.isFinite(val) || val === 0) return null;
    if (val > 0) return Number((1 + val / 100).toFixed(4));
    return Number((1 + 100 / Math.abs(val)).toFixed(4));
  }

  // Plain decimal
  const dec = Number(s);
  if (Number.isFinite(dec) && dec > 1) return Number(dec.toFixed(4));
  return null;
}

export function decimalToFractional(decimalOdds: number): string {
  if (!Number.isFinite(decimalOdds) || decimalOdds <= 1) return '—';
  const net = decimalOdds - 1;
  if (Math.abs(net - 1) < 0.01) return 'EVS';
  const denominators = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 20, 25, 40, 50, 100];
  let bestNum = Math.max(1, Math.round(net));
  let bestDen = 1;
  let bestErr = Math.abs(bestNum - net);

  for (const d of denominators) {
    const n = Math.max(1, Math.round(net * d));
    const err = Math.abs(n / d - net);
    if (err < bestErr) {
      bestErr = err;
      bestNum = n;
      bestDen = d;
    }
  }
  return `${bestNum}/${bestDen}`;
}

export function decimalToAmerican(decimalOdds: number): string {
  if (!Number.isFinite(decimalOdds) || decimalOdds <= 1) return '—';
  if (decimalOdds >= 2) {
    return `+${Math.round((decimalOdds - 1) * 100)}`;
  }
  return `${Math.round(-100 / (decimalOdds - 1))}`;
}

export function impliedProbabilityPct(decimalOdds: number): number {
  if (!Number.isFinite(decimalOdds) || decimalOdds <= 1) return 0;
  return Number(((1 / decimalOdds) * 100).toFixed(2));
}

function combinations<T>(items: T[], k: number): T[][] {
  if (k <= 0 || k > items.length) return [];
  if (k === 1) return items.map((item) => [item]);
  const out: T[][] = [];
  for (let i = 0; i <= items.length - k; i++) {
    const head = items[i];
    const tailCombos = combinations(items.slice(i + 1), k - 1);
    for (const tail of tailCombos) {
      out.push([head, ...tail]);
    }
  }
  return out;
}

function buildMultiGroups(type: MultiBetType, oddsList: number[]): number[][] {
  const n = oddsList.length;
  switch (type) {
    case 'singles':
      return combinations(oddsList, 1);
    case 'doubles':
      return combinations(oddsList, 2);
    case 'trebles':
      return combinations(oddsList, 3);
    case 'accumulator':
      return n >= 2 ? [oddsList] : [];
    case 'yankee':
      if (n < 4) return [];
      const y4 = oddsList.slice(0, 4);
      return [...combinations(y4, 2), ...combinations(y4, 3), ...combinations(y4, 4)];
    case 'lucky15':
      if (n < 4) return [];
      const l4 = oddsList.slice(0, 4);
      return [
        ...combinations(l4, 1),
        ...combinations(l4, 2),
        ...combinations(l4, 3),
        ...combinations(l4, 4),
      ];
  }
}

export function getMultiBetMeta(type: MultiBetType): { label: string; minLegs: number; exactFour?: boolean } {
  switch (type) {
    case 'singles':
      return { label: 'Singles', minLegs: 1 };
    case 'doubles':
      return { label: 'Doubles', minLegs: 2 };
    case 'trebles':
      return { label: 'Trebles', minLegs: 3 };
    case 'accumulator':
      return { label: 'Accumulator', minLegs: 2 };
    case 'yankee':
      return { label: 'Yankee (11)', minLegs: 4, exactFour: true };
    case 'lucky15':
      return { label: 'Lucky 15', minLegs: 4, exactFour: true };
  }
}

export function calculateMultiBet(
  type: MultiBetType,
  rawOdds: number[],
  unitStake: number,
  eachWay: boolean,
  ewFraction: number, // e.g., 0.25 for 1/4 odds, 0.2 for 1/5 odds
): MultiBetResult {
  const meta = getMultiBetMeta(type);
  const validOdds = rawOdds.filter((o) => Number.isFinite(o) && o > 1);
  const safeStake = Number.isFinite(unitStake) && unitStake > 0 ? unitStake : 0;
  const safeFraction = Number.isFinite(ewFraction) && ewFraction > 0 && ewFraction <= 1 ? ewFraction : 0.25;

  if (validOdds.length < meta.minLegs) {
    return {
      type,
      label: meta.label,
      betsCount: 0,
      totalStake: 0,
      ewTotalStake: 0,
      projectedWinReturn: 0,
      projectedPlaceReturn: 0,
      projectedTotalReturn: 0,
      projectedProfit: 0,
      valid: false,
      note: `Need at least ${meta.minLegs} selections`,
    };
  }

  const groups = buildMultiGroups(type, validOdds);
  const betsCount = groups.length;
  const totalStake = betsCount * safeStake;
  const ewTotalStake = eachWay ? totalStake * 2 : totalStake;

  let winReturn = 0;
  let placeReturn = 0;
  for (const combo of groups) {
    const winMult = combo.reduce((acc, o) => acc * o, 1);
    winReturn += safeStake * winMult;
    if (eachWay) {
      const placeMult = combo.reduce((acc, o) => acc * (1 + (o - 1) * safeFraction), 1);
      placeReturn += safeStake * placeMult;
    }
  }

  const totalReturn = winReturn + placeReturn;
  return {
    type,
    label: meta.label,
    betsCount,
    totalStake: Number(totalStake.toFixed(2)),
    ewTotalStake: Number(ewTotalStake.toFixed(2)),
    projectedWinReturn: Number(winReturn.toFixed(2)),
    projectedPlaceReturn: Number(placeReturn.toFixed(2)),
    projectedTotalReturn: Number(totalReturn.toFixed(2)),
    projectedProfit: Number((totalReturn - ewTotalStake).toFixed(2)),
    valid: true,
    note:
      meta.exactFour && validOdds.length > 4
        ? `Calculated on first 4 selections (${betsCount} bets)`
        : undefined,
  };
}

export function calculateDutching(
  entries: DutchingEntry[],
  totalStake: number,
): DutchingResult {
  const valid = entries.filter((e) => Number.isFinite(e.decimalOdds) && e.decimalOdds > 1);
  const safeStake = Number.isFinite(totalStake) && totalStake > 0 ? totalStake : 0;

  if (valid.length === 0) {
    return {
      rows: [],
      totalStake: safeStake,
      overroundPct: 0,
      projectedPayout: 0,
      projectedProfit: 0,
      hasEdge: false,
    };
  }

  const impliedSum = valid.reduce((sum, e) => sum + 1 / e.decimalOdds, 0);
  const overroundPct = impliedSum * 100;

  const rows: DutchingRow[] = valid.map((e) => {
    const inv = 1 / e.decimalOdds;
    const share = impliedSum > 0 ? inv / impliedSum : 0;
    const stake = safeStake * share;
    const payout = stake * e.decimalOdds;
    return {
      ...e,
      impliedPct: Number((inv * 100).toFixed(2)),
      stake: Number(stake.toFixed(2)),
      payout: Number(payout.toFixed(2)),
      profit: Number((payout - safeStake).toFixed(2)),
    };
  });

  const projectedPayout = impliedSum > 0 ? safeStake / impliedSum : 0;
  const projectedProfit = projectedPayout - safeStake;

  return {
    rows,
    totalStake: Number(safeStake.toFixed(2)),
    overroundPct: Number(overroundPct.toFixed(2)),
    projectedPayout: Number(projectedPayout.toFixed(2)),
    projectedProfit: Number(projectedProfit.toFixed(2)),
    hasEdge: overroundPct > 0 && overroundPct < 100,
  };
}
