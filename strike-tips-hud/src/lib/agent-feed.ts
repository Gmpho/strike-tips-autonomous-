// Pure hydration/guards for the AI Football Copy-Agents feed.
// Extracted from CopyTradingFeed.tsx so node:test can cover the logic without
// pulling React/lucide imports into the test runtime.

export type AgentSlipStatus = 'OPEN' | 'LOCKED_LIVE' | 'SETTLED' | 'VOID';

export interface AgentSlipLeg {
  id?: string;
  slip_id?: string;
  fixture_id: string;
  league?: string;
  home_team: string;
  away_team: string;
  market_code?: string;
  market_key: string;
  selection_label: string;
  book_odds: number;
  fair_odds: number;
  edge_pct: number;
  kickoff_iso?: string;
  result?: 'PENDING' | 'WON' | 'LOST' | 'VOID';
}

export interface AgentSlip {
  id: string;
  agent_id?: string;
  status: AgentSlipStatus;
  slip_type: 'SINGLE' | 'ACCUMULATOR' | 'SGP';
  combined_book_odds: number;
  combined_fair_odds: number;
  net_ev_pct: number;
  recommended_kelly_pct: number;
  agent_stake_zar: number;
  reasoning_tags?: string[];
  locks_at: string;
  settled_at?: string | null;
  pnl_zar?: number | null;
  created_at?: string;
  legs: AgentSlipLeg[];
}

export interface CopyAgentPersona {
  id?: string;
  slug: string;
  name: string;
  description?: string;
  risk_profile: string;
  kelly_multiplier?: number;
  max_legs?: number;
  max_stake_pct?: number;
  edge_min_pct?: number;
  edge_max_pct?: number;
  bankroll_balance: number;
  total_roi_pct: number;
  avg_clv_pct: number;
  win_streak: number;
  active?: boolean;
  slips?: AgentSlip[];
  open_slips?: AgentSlip[];
  locked_slips?: AgentSlip[];
  recent_settled_slips?: AgentSlip[];
}

export interface AgentFeedResponse {
  agents?: CopyAgentPersona[];
  personas?: CopyAgentPersona[];
  slips?: AgentSlip[];
  updated_at?: string;
  last_sweep_at?: string | null;
  /** Present on POST /api/football/agents/run responses. */
  ok?: boolean;
  created?: number;
  locked?: number;
  settled?: number;
  detail?: string;
}

export function extractAgentSlips(agent: CopyAgentPersona, topSlips: AgentSlip[]): AgentSlip[] {
  const buckets = [
    ...(Array.isArray(agent.slips) ? agent.slips : []),
    ...(Array.isArray(agent.open_slips) ? agent.open_slips : []),
    ...(Array.isArray(agent.locked_slips) ? agent.locked_slips : []),
    ...(Array.isArray(agent.recent_settled_slips) ? agent.recent_settled_slips : []),
  ];
  const seen = new Set<string>();
  const out: AgentSlip[] = [];
  for (const slip of buckets) {
    if (!slip || typeof slip.id !== 'string' || seen.has(slip.id)) continue;
    seen.add(slip.id);
    out.push(slip);
  }
  if (out.length > 0) return out;
  return topSlips.filter((s) => s.agent_id && (s.agent_id === agent.id || s.agent_id === agent.slug));
}

export function hydrateAgentFeed(data: AgentFeedResponse | null | undefined): CopyAgentPersona[] {
  const rawAgents = Array.isArray(data?.agents)
    ? data.agents
    : Array.isArray(data?.personas)
      ? data.personas
      : [];
  const topSlips = Array.isArray(data?.slips) ? data.slips : [];
  return rawAgents.map((agent) => ({
    ...agent,
    slips: extractAgentSlips(agent, topSlips),
  }));
}

export function countFeedSlips(agents: CopyAgentPersona[]): number {
  return agents.reduce((total, agent) => total + (agent.slips?.length ?? 0), 0);
}

/**
 * Detect an empty/default fallback payload that would blank the UI:
 * - empty agent list, or
 * - we previously displayed slips, but the payload has zero slips and no
 *   `last_sweep_at` stamp (a freshly-seeded/uncommitted volume view).
 *
 * A genuinely swept store always carries `last_sweep_at`, so an empty sweep
 * result is still accepted.
 */
export function isSuspiciousAgentFeed(
  data: AgentFeedResponse | null | undefined,
  hydrated: CopyAgentPersona[],
  previouslyHadSlips: boolean,
): boolean {
  if (hydrated.length === 0) return true;
  const hasSweepStamp =
    typeof data?.last_sweep_at === 'string' && data.last_sweep_at.trim().length > 0;
  return previouslyHadSlips && !hasSweepStamp && countFeedSlips(hydrated) === 0;
}

export function resolveFeedTimestamp(data: AgentFeedResponse | null | undefined): string | null {
  if (typeof data?.updated_at === 'string' && data.updated_at) return data.updated_at;
  if (typeof data?.last_sweep_at === 'string' && data.last_sweep_at) return data.last_sweep_at;
  return null;
}
