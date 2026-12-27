import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  formatLeagueLabel,
  formatSelectionLabel,
  stripMatchPrefix,
  teamMonogram,
} from '../src/lib/football-display.ts';
import { soccerCandidatesFromAgents } from '../src/lib/autonomous-multis.ts';

describe('football-display helpers', () => {
  it('formats 1X2 and common markets with actual team names', () => {
    assert.equal(
      formatSelectionLabel('2', 'Tottenham', 'Brighton', 'Tottenham vs Brighton — 2', 'AWAY_WIN'),
      'Brighton Win',
    );
    assert.equal(
      formatSelectionLabel('1', 'Torino', 'Venezia', 'Torino vs Venezia — 1', 'HOME_WIN'),
      'Torino Win',
    );
    assert.equal(formatSelectionLabel('X', 'Arsenal', 'Chelsea'), 'Draw');
    assert.equal(formatSelectionLabel('1X', 'Arsenal', 'Chelsea'), 'Arsenal or Draw');
    assert.equal(formatSelectionLabel('X2', 'Arsenal', 'Chelsea'), 'Chelsea or Draw');
    assert.equal(formatSelectionLabel('DNB 1', 'Brentford', 'Crystal Palace'), 'Brentford (DNB)');
    assert.equal(formatSelectionLabel('BTTS Y', 'Coventry', 'Chelsea'), 'Both Teams to Score');
    assert.equal(formatSelectionLabel('O2.5', 'Liverpool', 'Everton'), 'Over 2.5 Goals');
    assert.equal(formatSelectionLabel('U3.5', 'Liverpool', 'Everton'), 'Under 3.5 Goals');
  });

  it('strips duplicated fixture prefixes from raw selection_label', () => {
    assert.equal(
      stripMatchPrefix('Tottenham vs Brighton — 2', 'Tottenham', 'Brighton'),
      '2',
    );
  });

  it('formats league codes cleanly', () => {
    assert.equal(formatLeagueLabel('SERIE_A'), 'Serie A');
    assert.equal(formatLeagueLabel('LA_LIGA'), 'La Liga');
    assert.equal(formatLeagueLabel('EPL'), 'EPL');
    assert.equal(formatLeagueLabel('PSL'), 'PSL');
  });

  it('builds clean team monograms', () => {
    assert.equal(teamMonogram('Crystal Palace'), 'CPA');
    assert.equal(teamMonogram('Brighton'), 'BRI');
    assert.equal(teamMonogram('Aston Villa'), 'AVI');
  });

  it('soccerCandidatesFromAgents produces clean non-duplicated readable legs', () => {
    const future = new Date(Date.now() + 3600_000 * 24).toISOString();
    const candidates = soccerCandidatesFromAgents([
      {
        id: 'a1',
        slug: 'value_sniper',
        name: 'The Value Sniper',
        description: '',
        risk_profile: 'Conservative',
        kelly_multiplier: 0.25,
        max_legs: 1,
        max_stake_pct: 2.5,
        edge_min_pct: 4,
        edge_max_pct: 10,
        bankroll_balance: 10000,
        total_roi_pct: 0,
        avg_clv_pct: 0,
        win_streak: 0,
        active: true,
        slips: [
          {
            id: 's1',
            agent_id: 'a1',
            status: 'OPEN',
            slip_type: 'SINGLE',
            combined_book_odds: 2.34,
            combined_fair_odds: 1.93,
            net_ev_pct: 21.5,
            recommended_kelly_pct: 1.67,
            agent_stake_zar: 167,
            reasoning_tags: [],
            locks_at: future,
            legs: [
              {
                fixture_id: 'fix-1',
                league: 'SERIE_A',
                home_team: 'Torino',
                away_team: 'Venezia',
                market_code: 'HOME_WIN',
                market_key: '1',
                selection_label: 'Torino vs Venezia — 1',
                book_odds: 2.2,
                fair_odds: 1.82,
                edge_pct: 9.5,
                kickoff_iso: future,
                result: 'PENDING',
              },
            ],
          },
        ],
      },
    ]);

    assert.equal(candidates.length, 1);
    assert.equal(candidates[0].title, 'Torino vs Venezia');
    assert.equal(candidates[0].selection, 'Torino Win');
    assert.ok(candidates[0].subtitle.startsWith('Serie A'));
  });
});
