import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import {
  Activity,
  ArrowUpRight,
  Bot,
  Clock,
  Copy,
  Flame,
  Lock,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  Wallet,
} from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from '../../lib/local-prefs';
import { useHUD } from '../../hooks/useHUD';
import type { BetSlipLeg } from '../football/BetSlipWidget';
import { ClubBadge } from '../football/ClubBadge';
import {
  buildFixtureBadgeLookup,
  formatLeagueLabel,
  formatSelectionLabel,
  resolveFixtureBadges,
  type FixtureBadgeLookup,
} from '../../lib/football-display';
import {
  countFeedSlips,
  hydrateAgentFeed,
  isSuspiciousAgentFeed,
  resolveFeedTimestamp,
  type AgentFeedResponse,
  type AgentSlip,
  type AgentSlipLeg,
  type AgentSlipStatus,
  type CopyAgentPersona,
} from '../../lib/agent-feed';

export type {
  AgentFeedResponse,
  AgentSlip,
  AgentSlipLeg,
  AgentSlipStatus,
  CopyAgentPersona,
} from '../../lib/agent-feed';

export const DEFAULT_BANKROLL_ZAR = 177464;
const USER_BANKROLL_STORAGE_KEY = 'st_copy_agent_bankroll_v1';
export const COPY_SLIP_PENDING_KEY = 'st_copy_slip_pending';

export interface CopyTradingFeedProps {
  onCopied?: () => void;
}

export function computeScaledStake(bankrollZar: number, recommendedKellyPct: number): number {
  const safeBankroll = Number.isFinite(bankrollZar) && bankrollZar > 0 ? bankrollZar : DEFAULT_BANKROLL_ZAR;
  const safeKelly = Number.isFinite(recommendedKellyPct) && recommendedKellyPct > 0 ? recommendedKellyPct : 0;
  return Math.max(10, Math.round(safeBankroll * (safeKelly / 100)));
}

export function buildBetSlipLegsFromAgentSlip(legs: AgentSlipLeg[]): BetSlipLeg[] {
  if (!Array.isArray(legs)) return [];
  return legs
    .filter((leg) => leg && typeof leg.fixture_id === 'string' && leg.fixture_id.trim().length > 0)
    .map((leg) => ({
      fixtureId: leg.fixture_id,
      marketKey: leg.market_key || leg.market_code || 'home',
      marketLabel: formatSelectionLabel(
        leg.market_key,
        leg.home_team,
        leg.away_team,
        leg.selection_label,
        leg.market_code,
      ),
      oddsAtAdd: typeof leg.book_odds === 'number' && leg.book_odds > 1 ? leg.book_odds : 1.01,
    }));
}

export function formatCountdownToLock(
  locksAtIso: string | null | undefined,
  nowMs: number = Date.now(),
): { label: string; isExpired: boolean } {
  if (!locksAtIso) return { label: 'Locked', isExpired: true };
  const targetMs = Date.parse(locksAtIso);
  if (!Number.isFinite(targetMs)) return { label: 'Locked', isExpired: true };
  const diffSec = Math.floor((targetMs - nowMs) / 1000);
  if (diffSec <= 0) return { label: 'Locked', isExpired: true };
  const hours = Math.floor(diffSec / 3600);
  const mins = Math.floor((diffSec % 3600) / 60);
  const secs = diffSec % 60;
  if (hours > 0) {
    return { label: `${hours}h ${String(mins).padStart(2, '0')}m`, isExpired: false };
  }
  return { label: `${mins}m ${String(secs).padStart(2, '0')}s`, isExpired: false };
}

function navigateToFootballDefault(): void {
  if (typeof window === 'undefined') return;
  window.history.pushState(null, '', '/football');
  try {
    window.localStorage.setItem('strike_active_view', 'football');
  } catch {
    // Ignore storage errors
  }
  window.dispatchEvent(new PopStateEvent('popstate'));
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function riskBadgeStyle(riskProfile: string): string {
  const norm = riskProfile.toLowerCase();
  if (norm.includes('low') || norm.includes('conservative')) {
    return 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30';
  }
  if (norm.includes('high') || norm.includes('aggressive')) {
    return 'bg-rose-500/15 text-rose-400 border-rose-500/30';
  }
  return 'bg-amber-500/15 text-amber-400 border-amber-500/30';
}

function statusBadgeStyle(status: AgentSlipStatus): string {
  switch (status) {
    case 'OPEN':
      return 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30';
    case 'LOCKED_LIVE':
      return 'bg-amber-500/15 text-amber-400 border-amber-500/30';
    case 'SETTLED':
      return 'bg-sky-500/15 text-sky-400 border-sky-500/30';
    default:
      return 'bg-slate-500/15 text-slate-400 border-slate-500/30';
  }
}

export const CopyTradingFeed: React.FC<CopyTradingFeedProps> = ({ onCopied }) => {
  const { bankroll: hudBankroll } = useHUD();
  const [agents, setAgents] = useState<CopyAgentPersona[]>([]);
  const [badgeLookup, setBadgeLookup] = useState<FixtureBadgeLookup>(() => new Map());
  const [loading, setLoading] = useState<boolean>(true);
  const [sweeping, setSweeping] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [copiedSlipId, setCopiedSlipId] = useState<string | null>(null);
  const lastGoodSlipCountRef = useRef<number>(0);

  const [userBankroll, setUserBankroll] = useState<number>(() => {
    const saved = loadLocalJson<number | null>(USER_BANKROLL_STORAGE_KEY, null);
    if (typeof saved === 'number' && Number.isFinite(saved) && saved > 0) return saved;
    if (typeof hudBankroll?.balance === 'number' && hudBankroll.balance > 0) return hudBankroll.balance;
    return DEFAULT_BANKROLL_ZAR;
  });

  useEffect(() => {
    if (typeof userBankroll === 'number' && Number.isFinite(userBankroll) && userBankroll > 0) {
      saveLocalJson<number>(USER_BANKROLL_STORAGE_KEY, userBankroll);
    }
  }, [userBankroll]);

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const applyFeed = useCallback((data: AgentFeedResponse): boolean => {
    const hydrated = hydrateAgentFeed(data);
    if (isSuspiciousAgentFeed(data, hydrated, lastGoodSlipCountRef.current > 0)) {
      // A re-seeded / uncommitted Modal volume view returns default personas
      // with 0 slips and no last_sweep_at. Keep the last good cards instead of
      // blanking the UI to "0 open · 0 locked · 0 settled".
      return false;
    }
    const slipCount = countFeedSlips(hydrated);
    if (slipCount > 0) lastGoodSlipCountRef.current = slipCount;
    setAgents(hydrated);
    const stamp = resolveFeedTimestamp(data);
    if (stamp) setLastUpdated(stamp);
    return true;
  }, []);

  const loadFeed = useCallback(async (signal?: AbortSignal) => {
    try {
      setError(null);
      const res = await apiFetch('/api/football/agents/feed', { signal });
      if (!res.ok) {
        throw new Error(`Agent feed request failed (${res.status})`);
      }
      const data = (await res.json()) as AgentFeedResponse;
      if (!applyFeed(data)) {
        setError('Agent store is syncing — showing last known slips.');
        return;
      }
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') return;
      setError(err instanceof Error ? err.message : 'Unable to load copy-trading agent feed.');
    } finally {
      setLoading(false);
    }
  }, [applyFeed]);

  useEffect(() => {
    const controller = new AbortController();
    void loadFeed(controller.signal);
    return () => controller.abort();
  }, [loadFeed]);

  const handleRunSweep = async () => {
    if (sweeping) return;
    setSweeping(true);
    setError(null);
    try {
      // Deliberately same-origin (not apiFetch): apiFetch sends /api/football/*
      // direct to Modal without the API key, but /agents/run is keyed. The
      // Pages Function proxy (prod) / Vite proxy (dev) injects X-API-KEY.
      const res = await fetch('/api/football/agents/run', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => null);
        throw new Error(
          (detail as { detail?: string } | null)?.detail || `Agent sweep failed (${res.status})`,
        );
      }
      // Hydrate straight from the sweep response so the cards reflect the
      // sweep even if the follow-up feed read briefly hits a stale volume view.
      const runData = (await res.json().catch(() => null)) as AgentFeedResponse | null;
      if (runData && Array.isArray(runData.agents)) {
        applyFeed(runData);
      }
      await loadFeed();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Agent sweep failed.');
    } finally {
      setSweeping(false);
    }
  };

  const handleCopyToSlip = (slip: AgentSlip) => {
    const legs = buildBetSlipLegsFromAgentSlip(slip.legs);
    if (legs.length === 0) return;

    const scaledStake = computeScaledStake(userBankroll, slip.recommended_kelly_pct);
    saveLocalJson(STORAGE_KEYS.BET_SLIP, { legs, stake: scaledStake });

    try {
      window.sessionStorage.setItem(COPY_SLIP_PENDING_KEY, '1');
    } catch {
      // Ignore sessionStorage errors
    }

    window.dispatchEvent(
      new CustomEvent('strike:copy-slip', {
        detail: { legs, stake: scaledStake, slipId: slip.id },
      }),
    );

    setCopiedSlipId(slip.id);

    // Fire-and-forget audit log to backend
    void apiFetch('/api/football/agents/copy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agent_slip_id: slip.id,
        user_bankroll_zar: userBankroll,
        scaled_stake_zar: scaledStake,
      }),
    }).catch(() => {});

    if (onCopied) {
      onCopied();
    } else {
      navigateToFootballDefault();
    }
  };

  useEffect(() => {
    let active = true;
    void apiFetch('/api/football/fixtures?source=live&include_prices=false&limit=300')
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { fixtures?: unknown[] } | null) => {
        if (!active || !data || !Array.isArray(data.fixtures)) return;
        setBadgeLookup(buildFixtureBadgeLookup(data.fixtures));
      })
      .catch(() => {
        // Non-fatal: ClubBadge falls back to monogram crest.
      });
    return () => {
      active = false;
    };
  }, []);

  const summary = useMemo(() => {
    let openCount = 0;
    let lockedCount = 0;
    let settledCount = 0;
    for (const agent of agents) {
      for (const slip of agent.slips ?? []) {
        if (slip.status === 'OPEN') openCount += 1;
        else if (slip.status === 'LOCKED_LIVE') lockedCount += 1;
        else if (slip.status === 'SETTLED') settledCount += 1;
      }
    }
    return { openCount, lockedCount, settledCount };
  }, [agents]);

  return (
    <div className="flex flex-col gap-5 pb-16">
      {/* Header & Controls */}
      <div className="relative overflow-hidden rounded-3xl bg-theme-panel backdrop-blur-xl ring-1 ring-emerald-500/15 shadow-[0_16px_45px_-24px_rgba(15,23,42,0.28)] p-5 flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -top-20 right-16 w-64 h-64 rounded-full bg-emerald-500/10 blur-3xl"
        />
        <div className="relative min-w-0">
          <div className="flex items-center gap-2.5 flex-wrap">
            <div className="w-8 h-8 rounded-xl bg-emerald-500/15 ring-1 ring-emerald-400/30 flex items-center justify-center shrink-0">
              <Bot className="w-4 h-4 text-emerald-400" />
            </div>
            <h2 className="text-lg sm:text-xl font-extrabold tracking-tight text-theme-primary">
              Copy-Agent Personas
            </h2>
            <span className="text-[11px] font-bold px-2.5 py-0.5 rounded-full bg-emerald-500/15 text-emerald-500 ring-1 ring-emerald-500/30 tabular">
              {agents.length || 5} Personas
            </span>
          </div>
          <p className="text-xs text-theme-secondary opacity-75 mt-1.5">
            Strict Dixon-Coles gatekeeper · Simultaneous Kelly scaling ·{' '}
            <span className="tabular text-emerald-500 font-bold">{summary.openCount} open</span> ·{' '}
            <span className="tabular">{summary.lockedCount} locked</span> ·{' '}
            <span className="tabular">{summary.settledCount} settled</span>
            {lastUpdated ? (
              <span className="tabular opacity-75"> · {new Date(lastUpdated).toLocaleTimeString()}</span>
            ) : null}
          </p>
        </div>

        <div className="relative flex flex-wrap items-center gap-2.5 shrink-0">
          <label className="inline-flex items-center gap-2 rounded-2xl bg-theme-secondary ring-1 ring-slate-500/20 px-3.5 py-2 text-xs">
            <Wallet className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
            <span className="text-theme-secondary font-medium whitespace-nowrap">My Bankroll (R)</span>
            <input
              type="number"
              min={100}
              step={100}
              value={userBankroll}
              onChange={(e) => {
                const val = Number(e.target.value);
                if (Number.isFinite(val) && val >= 0) setUserBankroll(val);
              }}
              aria-label="User bankroll in ZAR"
              className="w-24 bg-transparent text-right font-extrabold tabular text-theme-primary focus:outline-none"
            />
          </label>

          <motion.button
            type="button"
            whileTap={{ scale: 0.96 }}
            onClick={() => void handleRunSweep()}
            disabled={sweeping}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-2xl text-xs font-bold bg-emerald-500/15 ring-1 ring-emerald-500/35 text-emerald-500 hover:bg-emerald-500/25 disabled:opacity-50 shadow-[0_0_20px_-8px_rgba(16,185,129,0.45)] transition-colors cursor-pointer whitespace-nowrap"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${sweeping ? 'animate-spin' : ''}`} />
            <span>{sweeping ? 'Sweeping...' : 'Run Agent Sweep'}</span>
          </motion.button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300 flex items-center justify-between gap-3">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadFeed()}
            className="underline font-semibold hover:text-white shrink-0"
          >
            Retry
          </button>
        </div>
      )}

      {loading && agents.length === 0 ? (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          {[1, 2, 3, 4, 5].map((i) => (
            <div key={i} className="rounded-2xl border border-theme bg-theme-secondary/50 p-5 h-56 animate-pulse" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
          {agents.map((agent) => {
            const slips = Array.isArray(agent.slips) ? agent.slips : [];
            const roiPositive = (agent.total_roi_pct ?? 0) >= 0;
            const clvPositive = (agent.avg_clv_pct ?? 0) >= 0;
            const hasOpen = slips.some((s) => s.status === 'OPEN');
            const isHt = agent.slug === 'ht_sniper';
            const cardGlow = hasOpen
              ? 'ring-emerald-500/30 shadow-[0_0_32px_-16px_rgba(16,185,129,0.45)]'
              : isHt && slips.length > 0
                ? 'ring-amber-500/30 shadow-[0_0_30px_-16px_rgba(245,158,11,0.4)]'
                : 'ring-slate-500/15 shadow-[0_14px_34px_-22px_rgba(15,23,42,0.25)]';

            return (
              <section
                key={agent.slug || agent.name}
                className={`relative overflow-hidden rounded-3xl bg-theme-panel backdrop-blur-xl ring-1 ${cardGlow} p-5 flex flex-col gap-4 transition-shadow`}
              >
                {hasOpen && (
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute -top-20 -right-12 w-56 h-56 rounded-full bg-emerald-500/10 blur-3xl"
                  />
                )}
                {!hasOpen && isHt && slips.length > 0 && (
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute -top-20 -right-12 w-56 h-56 rounded-full bg-amber-500/10 blur-3xl"
                  />
                )}

                {/* Persona Header */}
                <div className="relative flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <h3 className="text-base font-bold text-theme-primary truncate">
                        {agent.name}
                      </h3>
                      <span
                        className={`text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full border ${riskBadgeStyle(
                          agent.risk_profile || 'Balanced',
                        )}`}
                      >
                        {agent.risk_profile || 'Balanced'}
                      </span>
                    </div>
                    {agent.description ? (
                      <p className="text-xs text-theme-secondary opacity-75 mt-1 line-clamp-2">
                        {agent.description}
                      </p>
                    ) : null}
                  </div>
                  <div className="text-right shrink-0">
                    <p className="text-[10px] uppercase tracking-wider text-theme-secondary opacity-70">
                      Bot Bankroll
                    </p>
                    <p className="text-sm font-bold tabular text-theme-primary">
                      R {Number(agent.bankroll_balance ?? 0).toLocaleString()}
                    </p>
                  </div>
                </div>

                {/* Telemetry Strip */}
                <div className="relative grid grid-cols-3 gap-2.5">
                  <div className="rounded-2xl bg-theme-secondary ring-1 ring-slate-500/15 px-3.5 py-2.5">
                    <div className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-theme-secondary opacity-70">
                      <TrendingUp className="w-3 h-3" />
                      <span>ROI</span>
                    </div>
                    <p
                      className={`text-sm font-extrabold tabular mt-0.5 ${
                        roiPositive ? 'text-emerald-500' : 'text-rose-500'
                      }`}
                    >
                      {roiPositive ? '+' : ''}
                      {Number(agent.total_roi_pct ?? 0).toFixed(1)}%
                    </p>
                  </div>

                  <div className="rounded-2xl bg-theme-secondary ring-1 ring-slate-500/15 px-3.5 py-2.5">
                    <div className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-theme-secondary opacity-70">
                      <Activity className="w-3 h-3" />
                      <span>Avg CLV</span>
                    </div>
                    <p
                      className={`text-sm font-extrabold tabular mt-0.5 ${
                        clvPositive ? 'text-cyan-500' : 'text-amber-500'
                      }`}
                    >
                      {clvPositive ? '+' : ''}
                      {Number(agent.avg_clv_pct ?? 0).toFixed(1)}%
                    </p>
                  </div>

                  <div className="rounded-2xl bg-theme-secondary ring-1 ring-slate-500/15 px-3.5 py-2.5">
                    <div className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-theme-secondary opacity-70">
                      <Flame className="w-3 h-3" />
                      <span>Win Streak</span>
                    </div>
                    <p className="text-sm font-extrabold tabular text-theme-primary mt-0.5">
                      {agent.win_streak ?? 0}W
                    </p>
                  </div>
                </div>

                {/* Slips */}
                {slips.length === 0 ? (
                  <div className="relative rounded-2xl bg-theme-secondary ring-1 ring-dashed ring-slate-500/20 p-5 text-center">
                    <p className="text-xs text-theme-secondary opacity-70">
                      No active or recent slips pass gatekeeper thresholds right now.
                    </p>
                  </div>
                ) : (
                  <div className="relative flex flex-col gap-3">
                    {slips.map((slip) => {
                      const countdown = formatCountdownToLock(slip.locks_at, nowMs);
                      const isOpen = slip.status === 'OPEN' && !countdown.isExpired;
                      const scaledStake = computeScaledStake(userBankroll, slip.recommended_kelly_pct);
                      const tags = Array.isArray(slip.reasoning_tags) ? slip.reasoning_tags : [];

                      return (
                        <div
                          key={slip.id}
                          className="rounded-2xl bg-theme-secondary ring-1 ring-slate-500/15 hover:ring-emerald-500/35 p-3.5 sm:p-4 flex flex-col gap-2.5 transition-all"
                        >
                          {/* Slip top row */}
                          <div className="flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span
                                className={`text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full border ${statusBadgeStyle(
                                  slip.status,
                                )}`}
                              >
                                {slip.status === 'LOCKED_LIVE' ? 'LOCKED' : slip.status}
                              </span>
                              <span className="text-[11px] font-semibold text-theme-secondary">
                                {slip.slip_type}
                              </span>
                              <span className="text-[11px] font-bold tabular text-emerald-400">
                                +{(slip.net_ev_pct ?? 0).toFixed(1)}% EV
                              </span>
                            </div>

                            <div className="flex items-center gap-1.5 text-[11px] tabular text-theme-secondary">
                              {isOpen ? (
                                <>
                                  <Clock className="w-3 h-3 text-amber-400" />
                                  <span>Locks in {countdown.label}</span>
                                </>
                              ) : (
                                <>
                                  <Lock className="w-3 h-3 opacity-70" />
                                  <span>
                                    {slip.status === 'SETTLED' && typeof slip.pnl_zar === 'number'
                                      ? `${slip.pnl_zar >= 0 ? '+' : ''}R ${slip.pnl_zar.toFixed(0)}`
                                      : 'Locked'}
                                  </span>
                                </>
                              )}
                            </div>
                          </div>

                          {/* Legs */}
                          <div className="flex flex-col gap-2">
                            {(slip.legs ?? []).map((leg, idx) => {
                              const badges = resolveFixtureBadges(
                                badgeLookup,
                                leg.fixture_id,
                                leg.home_team,
                                leg.away_team,
                              );
                              const readablePick = formatSelectionLabel(
                                leg.market_key,
                                leg.home_team,
                                leg.away_team,
                                leg.selection_label,
                                leg.market_code,
                              );
                              const prettyLeague = formatLeagueLabel(leg.league);

                              return (
                                <div
                                  key={`${slip.id}-${leg.fixture_id}-${idx}`}
                                  className="rounded-xl bg-theme-panel ring-1 ring-slate-500/15 px-2.5 py-2 flex items-center justify-between gap-2.5"
                                >
                                  <div className="flex items-center gap-2.5 min-w-0">
                                    <div className="flex items-center -space-x-1.5 shrink-0">
                                      <ClubBadge
                                        name={badges.home.name}
                                        code={badges.home.code}
                                        primaryColor={badges.home.primaryColor}
                                        accentColor={badges.home.accentColor}
                                        logoUrl={badges.home.logoUrl}
                                        size="sm"
                                      />
                                      <ClubBadge
                                        name={badges.away.name}
                                        code={badges.away.code}
                                        primaryColor={badges.away.primaryColor}
                                        accentColor={badges.away.accentColor}
                                        logoUrl={badges.away.logoUrl}
                                        size="sm"
                                      />
                                    </div>
                                    <div className="min-w-0">
                                      <div className="flex items-center gap-1.5 flex-wrap">
                                        <span className="text-xs font-bold text-theme-primary truncate">
                                          {leg.home_team} vs {leg.away_team}
                                        </span>
                                        <span className="inline-flex items-center rounded-md bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-500 ring-1 ring-emerald-500/25 whitespace-nowrap">
                                          {readablePick}
                                        </span>
                                      </div>
                                      <p className="text-[10px] text-theme-secondary opacity-75 tabular mt-0.5">
                                        {prettyLeague ? `${prettyLeague} · ` : ''}
                                        Fair {Number(leg.fair_odds).toFixed(2)} · +{Number(leg.edge_pct).toFixed(1)}%
                                      </p>
                                    </div>
                                  </div>

                                  <div className="flex items-center gap-2 shrink-0">
                                    <span className="inline-flex items-center rounded-lg bg-emerald-500/15 px-2 py-0.5 text-xs font-extrabold tabular text-emerald-500">
                                      @{Number(leg.book_odds).toFixed(2)}
                                    </span>
                                    {leg.result && leg.result !== 'PENDING' ? (
                                      <span
                                        className={`text-[10px] font-bold px-1.5 py-0.5 rounded-md shrink-0 ${
                                          leg.result === 'WON'
                                            ? 'bg-emerald-500/15 text-emerald-500'
                                            : leg.result === 'LOST'
                                              ? 'bg-rose-500/15 text-rose-500'
                                              : 'bg-slate-500/15 text-slate-400'
                                        }`}
                                      >
                                        {leg.result}
                                      </span>
                                    ) : null}
                                  </div>
                                </div>
                              );
                            })}
                          </div>

                          {/* Reasoning tags */}
                          {tags.length > 0 && (
                            <div className="flex flex-wrap gap-1.5">
                              {tags.map((tag) => (
                                <span
                                  key={tag}
                                  className="inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded-md bg-purple-500/10 text-purple-300 border border-purple-500/20"
                                >
                                  <Sparkles className="w-2.5 h-2.5" />
                                  {tag}
                                </span>
                              ))}
                            </div>
                          )}

                          {/* Action footer */}
                          <div className="flex items-center justify-between gap-2 pt-1 flex-wrap">
                            <div className="text-[11px] text-theme-secondary tabular flex items-center gap-2">
                              <ShieldCheck className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                              <span>
                                Combined{' '}
                                <strong className="text-theme-primary">
                                  {Number(slip.combined_book_odds).toFixed(2)}
                                </strong>{' '}
                                · Kelly{' '}
                                <strong className="text-theme-primary">
                                  {Number(slip.recommended_kelly_pct).toFixed(2)}%
                                </strong>{' '}
                                · Suggested{' '}
                                <strong className="text-emerald-400">R {scaledStake.toLocaleString()}</strong>
                              </span>
                            </div>

                            {slip.status === 'OPEN' && (
                              <button
                                type="button"
                                onClick={() => handleCopyToSlip(slip)}
                                disabled={!isOpen || (slip.legs ?? []).length === 0}
                                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-500 hover:bg-emerald-400 text-slate-950 disabled:opacity-40 transition-colors cursor-pointer whitespace-nowrap"
                              >
                                <Copy className="w-3.5 h-3.5" />
                                <span>{copiedSlipId === slip.id ? 'Copied!' : 'Copy to Slip'}</span>
                                <ArrowUpRight className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
};
