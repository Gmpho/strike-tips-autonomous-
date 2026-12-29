// Autonomous multis: balanced multibet ticket splits + candidate builders.
// Run: node --test tests/autonomous-multis.test.ts
import assert from 'node:assert/strict';
import test from 'node:test';
import {
  buildMultiTickets,
  combinedKellyPct,
  formatMultibetTicketText,
  parseDecimalOdds,
  racingCandidatesFromEvents,
  soccerCandidatesFromAgents,
  splitBalancedTickets,
  type MultiLeg,
} from '../src/lib/autonomous-multis.ts';

function leg(n: number, edgePct = 10 - n, bookOdds = 2.0): MultiLeg {
  return {
    key: `leg-${n}`,
    sport: 'racing',
    title: `Leg ${n}`,
    subtitle: 'Turffontein',
    selection: `R${n}`,
    bookOdds,
    fairOdds: bookOdds / (1 + edgePct / 100),
    edgePct,
    startsAtIso: `2026-12-28T12:${String(n).padStart(2, '0')}:00+02:00`,
  };
}

const pool = (n: number): MultiLeg[] => Array.from({ length: n }, (_, i) => leg(i + 1));

test('splitBalancedTickets splits 10 racing legs 5+5 and 12 legs 6+6', () => {
  const ten = splitBalancedTickets(pool(10), 6, 4);
  assert.deepEqual(ten.tickets.map((t) => t.length), [5, 5]);
  assert.equal(ten.excluded.length, 0);

  const twelve = splitBalancedTickets(pool(12), 6, 4);
  assert.deepEqual(twelve.tickets.map((t) => t.length), [6, 6]);
});

test('splitBalancedTickets never strands a ticket under the minimum', () => {
  // 9 candidates at target 4 would balance to 3+3+3; the weakest leg is
  // dropped instead of shipping three sub-minimum tickets.
  const nine = Array.from({ length: 9 }, (_, i) => leg(i + 1));
  nine.sort((a, b) => b.edgePct - a.edgePct);
  const { tickets, excluded } = splitBalancedTickets(nine, 4, 4);
  assert.deepEqual(tickets.map((t) => t.length), [4, 4]);
  assert.equal(excluded.length, 1);
  assert.equal(excluded[0].key, 'leg-9');
});

test('splitBalancedTickets returns no tickets below the minimum pool', () => {
  const { tickets, excluded } = splitBalancedTickets(pool(3), 6, 4);
  assert.equal(tickets.length, 0);
  assert.equal(excluded.length, 3);
});

test('buildMultiTickets compounds odds, EV and quarter-Kelly', () => {
  const { tickets } = buildMultiTickets(pool(5), { targetLegs: 6, minLegs: 4, maxLegs: 8 });
  assert.equal(tickets.length, 1);
  const t = tickets[0];
  assert.equal(t.legs.length, 5);
  assert.ok(Math.abs(t.combinedBookOdds - 32) < 1e-9);
  assert.ok(t.netEvPct > 0);
  assert.ok(t.kellyPct > 0 && t.kellyPct <= 2.5);
  assert.equal(combinedKellyPct(1.5, 2.0), 0);
});

test('soccerCandidatesFromAgents keeps the best OPEN leg per fixture', () => {
  const mkSlip = (id: string, status: string, edge: number, odds: number) => ({
    id,
    status: status as never,
    slip_type: 'SINGLE' as const,
    combined_book_odds: odds,
    combined_fair_odds: odds,
    net_ev_pct: edge,
    recommended_kelly_pct: 1,
    agent_stake_zar: 100,
    locks_at: '2030-01-01T00:00:00Z',
    legs: [{
      fixture_id: 'fx-1',
      league: 'EPL',
      home_team: 'Arsenal',
      away_team: 'Chelsea',
      market_code: 'HOME_WIN',
      market_key: '1',
      selection_label: 'Arsenal vs Chelsea — 1',
      book_odds: odds,
      fair_odds: odds / (1 + edge / 100),
      edge_pct: edge,
      kickoff_iso: '2030-01-01T12:00:00Z',
    }],
  });
  const agents = [{
    slug: 'value_sniper',
    name: 'Sniper',
    risk_profile: 'CONSERVATIVE',
    bankroll_balance: 10000,
    total_roi_pct: 0,
    avg_clv_pct: 0,
    win_streak: 0,
    slips: [mkSlip('a', 'OPEN', 5, 2.1), mkSlip('b', 'OPEN', 9, 2.4), mkSlip('c', 'SETTLED', 20, 3.0)],
  }] as never;
  const candidates = soccerCandidatesFromAgents(agents, Date.parse('2026-12-27T00:00:00Z'));
  assert.equal(candidates.length, 1);
  assert.equal(candidates[0].edgePct, 9);
  assert.equal(candidates[0].bookOdds, 2.4);
});

test('racingCandidatesFromEvents picks the best edge per race and skips past races', () => {
  const now = Date.parse('2026-12-28T10:00:00+02:00');
  const events = [
    {
      id: 'e1',
      course: 'Turffontein',
      t: '14:30',
      raceNumber: '1',
      race_day: '2026-12-28',
      runners: [
        { name: 'Anahita', odds: '5/2', edge: 8.0, winProbability: 0.4 },
        { name: 'Slowcoach', odds: 9.0, edge: 1.0 },
        { name: 'Scratched', odds: 2.0, edge: 12.0, non_runner: true },
      ],
    },
    {
      id: 'e2',
      course: 'Turffontein',
      t: '09:00',
      raceNumber: '2',
      race_day: '2026-12-28',
      runners: [{ name: 'Early', odds: 2.0, edge: 9.0 }],
    },
    {
      id: 'e3',
      course: 'Turffontein',
      t: '15:05',
      raceNumber: '3',
      race_day: '2026-12-28',
      runners: [{ name: 'Ziyasha', odds: 2.0, winProbability: 0.55 }],
    },
  ] as never;
  const candidates = racingCandidatesFromEvents(events, { nowMs: now });
  assert.deepEqual(candidates.map((c) => c.title.split(' — ')[0]).sort(), ['Anahita', 'Ziyasha']);
  const anahita = candidates.find((c) => c.title.startsWith('Anahita'));
  assert.equal(anahita?.bookOdds, 3.5);
  assert.equal(anahita?.fairOdds, 2.5);
});

test('parseDecimalOdds handles numbers, decimals and fractions', () => {
  assert.equal(parseDecimalOdds(2.5), 2.5);
  assert.equal(parseDecimalOdds('3.00'), 3);
  assert.equal(parseDecimalOdds('5/2'), 3.5);
  assert.equal(parseDecimalOdds('11/4'), 3.75);
  assert.equal(parseDecimalOdds(''), 0);
  assert.equal(parseDecimalOdds(0.5), 0);
});

test('formatMultibetTicketText renders a copy-ready multibet', () => {
  const { tickets } = buildMultiTickets(pool(4), { targetLegs: 4, minLegs: 4, maxLegs: 11 });
  const text = formatMultibetTicketText(tickets[0], 100);
  assert.match(text, /^Multibet \(4\)/);
  assert.match(text, /Wager Amount: R 100\.00/);
  assert.match(text, /Total Odds: 16\.00/);
});
