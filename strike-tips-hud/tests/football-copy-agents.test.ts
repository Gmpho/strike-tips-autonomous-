import assert from 'node:assert/strict';
import test from 'node:test';

const DEFAULT_BANKROLL_ZAR = 177464;

interface AgentSlipLegInput {
  fixture_id: string;
  market_code?: string;
  market_key: string;
  selection_label: string;
  book_odds: number;
}

interface BetSlipLeg {
  fixtureId: string;
  marketKey: string;
  marketLabel: string;
  oddsAtAdd: number;
}

function computeScaledStake(bankrollZar: number, recommendedKellyPct: number): number {
  const safeBankroll =
    Number.isFinite(bankrollZar) && bankrollZar > 0 ? bankrollZar : DEFAULT_BANKROLL_ZAR;
  const safeKelly =
    Number.isFinite(recommendedKellyPct) && recommendedKellyPct > 0 ? recommendedKellyPct : 0;
  return Math.max(10, Math.round(safeBankroll * (safeKelly / 100)));
}

function buildBetSlipLegsFromAgentSlip(legs: AgentSlipLegInput[]): BetSlipLeg[] {
  if (!Array.isArray(legs)) return [];
  return legs
    .filter((leg) => leg && typeof leg.fixture_id === 'string' && leg.fixture_id.trim().length > 0)
    .map((leg) => ({
      fixtureId: leg.fixture_id,
      marketKey: leg.market_key || leg.market_code || 'home',
      marketLabel: leg.selection_label || leg.market_key || 'Selection',
      oddsAtAdd: typeof leg.book_odds === 'number' && leg.book_odds > 1 ? leg.book_odds : 1.01,
    }));
}

function isH2hEmpty(
  h2h: { homeWins?: number; draws?: number; awayWins?: number; recent?: unknown[] } | null | undefined,
): boolean {
  const totalResults = (h2h?.homeWins ?? 0) + (h2h?.draws ?? 0) + (h2h?.awayWins ?? 0);
  const recentCount = Array.isArray(h2h?.recent) ? h2h.recent.length : 0;
  return totalResults === 0 && recentCount === 0;
}

test('computeScaledStake scales bankroll by recommended Kelly % with R10 floor', () => {
  // 177464 * 1.5% = 2661.96 -> 2662
  assert.equal(computeScaledStake(177464, 1.5), 2662);
  // 1000 * 0.5% = 5 -> clamped to R10 minimum
  assert.equal(computeScaledStake(1000, 0.5), 10);
  // Invalid/zero bankroll falls back to DEFAULT_BANKROLL_ZAR (177464 * 2.0% = 3549)
  assert.equal(computeScaledStake(0, 2.0), 3549);
  assert.equal(computeScaledStake(Number.NaN, 1.0), 1775);
});

test('buildBetSlipLegsFromAgentSlip maps agent slip legs into BetSlipLeg[] format', () => {
  const hydrated = buildBetSlipLegsFromAgentSlip([
    {
      fixture_id: 'fix-101',
      market_code: '1X2',
      market_key: 'home',
      selection_label: 'Arsenal Win',
      book_odds: 2.15,
    },
    {
      fixture_id: 'fix-102',
      market_key: 'over25',
      selection_label: 'Over 2.5 Goals',
      book_odds: 1.9,
    },
    {
      fixture_id: '   ',
      market_key: 'away',
      selection_label: 'Invalid',
      book_odds: 3.0,
    },
  ]);

  assert.equal(hydrated.length, 2);
  assert.deepEqual(hydrated[0], {
    fixtureId: 'fix-101',
    marketKey: 'home',
    marketLabel: 'Arsenal Win',
    oddsAtAdd: 2.15,
  });
  assert.deepEqual(hydrated[1], {
    fixtureId: 'fix-102',
    marketKey: 'over25',
    marketLabel: 'Over 2.5 Goals',
    oddsAtAdd: 1.9,
  });
});

test('isH2hEmpty detects missing/zero H2H payloads and allows populated H2H', () => {
  assert.equal(isH2hEmpty(null), true);
  assert.equal(isH2hEmpty(undefined), true);
  assert.equal(isH2hEmpty({ homeWins: 0, draws: 0, awayWins: 0, recent: [] }), true);
  assert.equal(isH2hEmpty({ homeWins: 2, draws: 1, awayWins: 0, recent: [] }), false);
  assert.equal(
    isH2hEmpty({
      homeWins: 0,
      draws: 0,
      awayWins: 0,
      recent: [{ date: '2026-01-10', home: 'A', away: 'B', score: '1-1' }],
    }),
    false,
  );
});
