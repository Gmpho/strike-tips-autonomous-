import assert from 'node:assert/strict';
import test from 'node:test';
import {
  countFeedSlips,
  hydrateAgentFeed,
  isSuspiciousAgentFeed,
  resolveFeedTimestamp,
} from '../src/lib/agent-feed.ts';

function slip(id: string, agentId = 'value_sniper') {
  return {
    id,
    agent_id: agentId,
    status: 'OPEN' as const,
    slip_type: 'SINGLE' as const,
    combined_book_odds: 2.0,
    combined_fair_odds: 1.9,
    net_ev_pct: 5.0,
    recommended_kelly_pct: 1.5,
    agent_stake_zar: 150,
    locks_at: '2026-12-29T12:00:00Z',
    legs: [],
  };
}

function persona(slug: string, extra: Record<string, unknown> = {}) {
  return {
    id: `agent-${slug}`,
    slug,
    name: slug,
    risk_profile: 'Balanced',
    bankroll_balance: 10000,
    total_roi_pct: 0,
    avg_clv_pct: 0,
    win_streak: 0,
    ...extra,
  };
}

test('hydrateAgentFeed merges open/locked/settled buckets and dedupes', () => {
  const open = slip('s1');
  const locked = { ...slip('s2'), status: 'LOCKED_LIVE' as const };
  const settled = { ...slip('s3'), status: 'SETTLED' as const };
  const agents = hydrateAgentFeed({
    agents: [
      persona('value_sniper', {
        open_slips: [open],
        locked_slips: [locked],
        recent_settled_slips: [settled, open],
      }) as never,
    ],
  });
  assert.equal(agents.length, 1);
  assert.deepEqual(
    agents[0].slips?.map((s) => s.id),
    ['s1', 's2', 's3'],
  );
});

test('hydrateAgentFeed falls back to top-level slips by agent id/slug', () => {
  const agents = hydrateAgentFeed({
    agents: [persona('value_sniper') as never, persona('ht_sniper') as never],
    slips: [slip('s1', 'value_sniper')],
  });
  assert.deepEqual(
    agents[0].slips?.map((s) => s.id),
    ['s1'],
  );
  assert.equal(agents[1].slips?.length, 0);
});

test('isSuspiciousAgentFeed flags empty agents and re-seeded zero-slip payloads', () => {
  const reSeeded = hydrateAgentFeed({
    agents: [
      persona('value_sniper', {
        open_slips: [],
        locked_slips: [],
        recent_settled_slips: [],
      }) as never,
    ],
    last_sweep_at: null,
  });

  // Empty agent list is always suspicious.
  assert.equal(isSuspiciousAgentFeed({ agents: [] }, [], true), true);

  // Previously showed slips, now zero slips and no sweep stamp -> reject.
  assert.equal(
    isSuspiciousAgentFeed(
      {
        agents: [
          persona('value_sniper', {
            open_slips: [],
            locked_slips: [],
            recent_settled_slips: [],
          }) as never,
        ],
        last_sweep_at: null,
      },
      reSeeded,
      true,
    ),
    true,
  );

  // Same payload with a sweep stamp is a genuine empty sweep -> accept.
  assert.equal(
    isSuspiciousAgentFeed(
      {
        agents: [
          persona('value_sniper', {
            open_slips: [],
            locked_slips: [],
            recent_settled_slips: [],
          }) as never,
        ],
        last_sweep_at: '2026-12-27T06:50:04+00:00',
      },
      reSeeded,
      true,
    ),
    false,
  );

  // No previous slips (fresh load) + default personas -> not suspicious.
  assert.equal(
    isSuspiciousAgentFeed(
      {
        agents: [
          persona('value_sniper', {
            open_slips: [],
            locked_slips: [],
            recent_settled_slips: [],
          }) as never,
        ],
        last_sweep_at: null,
      },
      reSeeded,
      false,
    ),
    false,
  );

  // Populated slips -> never suspicious.
  const populated = hydrateAgentFeed({
    agents: [persona('value_sniper', { open_slips: [slip('s1')] }) as never],
    last_sweep_at: null,
  });
  assert.equal(isSuspiciousAgentFeed({ last_sweep_at: null }, populated, true), false);
  assert.equal(countFeedSlips(populated), 1);
});

test('resolveFeedTimestamp prefers updated_at, then last_sweep_at, never fakes now', () => {
  assert.equal(
    resolveFeedTimestamp({ updated_at: '2026-12-27T08:00:00Z', last_sweep_at: '2026-12-27T06:50:04Z' }),
    '2026-12-27T08:00:00Z',
  );
  assert.equal(
    resolveFeedTimestamp({ last_sweep_at: '2026-12-27T06:50:04Z' }),
    '2026-12-27T06:50:04Z',
  );
  assert.equal(resolveFeedTimestamp({ last_sweep_at: null }), null);
  assert.equal(resolveFeedTimestamp(null), null);
});
