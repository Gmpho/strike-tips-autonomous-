import assert from 'node:assert/strict';
import test from 'node:test';
import {
  appendOddsSnapshots,
  mergeH2HMeetings,
  type OddsHistoryStore,
} from '../src/lib/football-odds-history.ts';

test('appendOddsSnapshots seeds, deduplicates, and records price/score/time changes', () => {
  const baseSnap = {
    id: 'fix-1',
    league: 'EPL',
    homeName: 'Arsenal',
    awayName: 'Chelsea',
    isLive: true,
    minute: 12,
    homeScore: 0,
    awayScore: 0,
    home: 1.95,
    draw: 3.4,
    away: 4.1,
    over25: 1.85,
  };

  let store: OddsHistoryStore = {};
  const t0 = 1_700_000_000_000;

  const first = appendOddsSnapshots(store, [baseSnap], t0);
  assert.equal(first.changed, true);
  assert.equal(first.store['fix-1'].ticks.length, 1);

  // Identical odds/score inside 60s should not add noise ticks.
  const dup = appendOddsSnapshots(first.store, [baseSnap], t0 + 10_000);
  assert.equal(dup.changed, false);

  // Odds shift >= 0.01 appends a new tick.
  const shifted = appendOddsSnapshots(
    first.store,
    [{ ...baseSnap, minute: 14, home: 1.82 }],
    t0 + 20_000,
  );
  assert.equal(shifted.changed, true);
  assert.equal(shifted.store['fix-1'].ticks.length, 2);

  // Score change appends immediately.
  const goal = appendOddsSnapshots(
    shifted.store,
    [{ ...baseSnap, minute: 15, home: 1.82, homeScore: 1 }],
    t0 + 25_000,
  );
  assert.equal(goal.changed, true);
  assert.equal(goal.store['fix-1'].ticks.length, 3);
  assert.equal(goal.store['fix-1'].ticks[2].homeScore, 1);
});

test('appendOddsSnapshots skips fixtures with no real prices', () => {
  const result = appendOddsSnapshots(
    {},
    [
      {
        id: 'espn-only',
        league: 'PSL',
        homeName: 'Kaizer Chiefs',
        awayName: 'Orlando Pirates',
        isLive: false,
        minute: 0,
        homeScore: null,
        awayScore: null,
        home: null,
        draw: null,
        away: null,
        over25: null,
      },
    ],
    1_700_000_000_000,
  );
  assert.equal(result.changed, false);
  assert.equal(Object.keys(result.store).length, 0);
});

test('mergeH2HMeetings deduplicates identical meetings and sorts newest first', () => {
  const merged = mergeH2HMeetings(
    [
      { date: '2026-09-01', competition: 'EPL', home: 'Arsenal', away: 'Chelsea', score: '2-1' },
    ],
    [
      { date: '2026-09-01', competition: 'EPL', home: 'Arsenal', away: 'Chelsea', score: '2-1' },
      { date: '2026-11-12', competition: 'EPL', home: 'Chelsea', away: 'Arsenal', score: '1-1' },
    ],
  );
  assert.equal(merged.length, 2);
  assert.equal(merged[0].date, '2026-11-12');
  assert.equal(merged[1].date, '2026-09-01');
});
