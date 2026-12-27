import React, { startTransition, useCallback, useEffect, useMemo, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { Check, Copy, Flag, RefreshCw, ShieldCheck, Ticket, Trophy } from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from '../../lib/local-prefs';
import { useHUD } from '../../hooks/useHUD';
import type { BetSlipLeg } from '../football/BetSlipWidget';
import { ClubBadge } from '../football/ClubBadge';
import {
  buildFixtureBadgeLookup,
  resolveFixtureBadges,
  type FixtureBadgeLookup,
} from '../../lib/football-display';
import { hydrateAgentFeed, type AgentFeedResponse, type CopyAgentPersona } from '../../lib/agent-feed';
import {
  RACING_MULTI_MAX_LEGS,
  RACING_MULTI_MIN_EDGE_PCT,
  RACING_MULTI_MIN_LEGS,
  SOCCER_MULTI_MAX_LEGS,
  SOCCER_MULTI_MIN_LEGS,
  buildMultiTickets,
  formatBetwayTicketText,
  racingCandidatesFromEvents,
  soccerCandidatesFromAgents,
  type MultiSport,
  type MultiTicket,
} from '../../lib/autonomous-multis';
import { COPY_SLIP_PENDING_KEY, computeScaledStake } from './CopyTradingFeed';

const USER_BANKROLL_STORAGE_KEY = 'st_copy_agent_bankroll_v1';
const DEFAULT_BANKROLL_ZAR = 177464;

export interface AutonomousMultisProps {
  onCopied?: () => void;
}

export const AutonomousMultis: React.FC<AutonomousMultisProps> = ({ onCopied }) => {
  const { bankroll: hudBankroll, events } = useHUD();
  const [sport, setSport] = useState<MultiSport>('soccer');
  const [soccerTarget, setSoccerTarget] = useState(8);
  const [racingTarget, setRacingTarget] = useState(6);
  const [agents, setAgents] = useState<CopyAgentPersona[]>([]);
  const [badgeLookup, setBadgeLookup] = useState<FixtureBadgeLookup>(() => new Map());
  const [feedError, setFeedError] = useState<string | null>(null);
  const [feedLoading, setFeedLoading] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [userBankroll, setUserBankroll] = useState<number>(() => {
    const saved = loadLocalJson<number | null>(USER_BANKROLL_STORAGE_KEY, null);
    if (typeof saved === 'number' && Number.isFinite(saved) && saved > 0) return saved;
    if (typeof hudBankroll?.balance === 'number' && hudBankroll.balance > 0) return hudBankroll.balance;
    return DEFAULT_BANKROLL_ZAR;
  });

  useEffect(() => {
    if (Number.isFinite(userBankroll) && userBankroll > 0) {
      saveLocalJson<number>(USER_BANKROLL_STORAGE_KEY, userBankroll);
    }
  }, [userBankroll]);

  const loadSoccerFeed = useCallback(async () => {
    setFeedLoading(true);
    setFeedError(null);
    try {
      const [feedRes, fixturesRes] = await Promise.all([
        apiFetch('/api/football/agents/feed'),
        apiFetch('/api/football/fixtures?source=live&include_prices=false&limit=300').catch(() => null),
      ]);
      if (!feedRes.ok) throw new Error(`Agent feed request failed (${feedRes.status})`);
      const data = (await feedRes.json()) as AgentFeedResponse;
      setAgents(hydrateAgentFeed(data));

      if (fixturesRes && fixturesRes.ok) {
        try {
          const fixData = (await fixturesRes.json()) as { fixtures?: unknown[] };
          if (Array.isArray(fixData?.fixtures)) {
            setBadgeLookup(buildFixtureBadgeLookup(fixData.fixtures));
          }
        } catch {
          // Non-fatal: monogram crest fallback handles missing logos.
        }
      }
    } catch (err) {
      setFeedError(err instanceof Error ? err.message : 'Unable to load soccer agent feed.');
    } finally {
      setFeedLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSoccerFeed();
  }, [loadSoccerFeed]);

  const soccerCandidates = useMemo(() => soccerCandidatesFromAgents(agents), [agents]);
  const racingCandidates = useMemo(
    () => racingCandidatesFromEvents(Object.values(events ?? {})),
    [events],
  );

  const active = useMemo(() => {
    if (sport === 'soccer') {
      return {
        candidates: soccerCandidates,
        built: buildMultiTickets(soccerCandidates, {
          targetLegs: soccerTarget,
          minLegs: SOCCER_MULTI_MIN_LEGS,
          maxLegs: SOCCER_MULTI_MAX_LEGS,
        }),
        minLegs: SOCCER_MULTI_MIN_LEGS,
        maxLegs: SOCCER_MULTI_MAX_LEGS,
      };
    }
    return {
      candidates: racingCandidates,
      built: buildMultiTickets(racingCandidates, {
        targetLegs: racingTarget,
        minLegs: RACING_MULTI_MIN_LEGS,
        maxLegs: RACING_MULTI_MAX_LEGS,
      }),
      minLegs: RACING_MULTI_MIN_LEGS,
      maxLegs: RACING_MULTI_MAX_LEGS,
    };
  }, [sport, soccerCandidates, racingCandidates, soccerTarget, racingTarget]);

  const ticketKey = (ticket: MultiTicket, idx: number) =>
    `${ticket.sport}-${idx}-${ticket.legs.map((l) => l.key).join('|')}`;

  const handleCopyBetwayText = async (ticket: MultiTicket, idx: number) => {
    const stake = computeScaledStake(userBankroll, ticket.kellyPct);
    try {
      await navigator.clipboard.writeText(formatBetwayTicketText(ticket, stake));
      setCopiedKey(ticketKey(ticket, idx));
      window.setTimeout(() => setCopiedKey((prev) => (prev === ticketKey(ticket, idx) ? null : prev)), 2200);
    } catch {
      setFeedError('Clipboard blocked by the browser — copy the ticket legs manually.');
    }
  };

  const handleCopyToHudSlip = (ticket: MultiTicket, idx: number) => {
    const legs: BetSlipLeg[] = ticket.legs
      .filter((leg) => leg.fixtureId)
      .map((leg) => ({
        fixtureId: leg.fixtureId as string,
        marketKey: leg.marketKey || 'home',
        marketLabel: leg.selection,
        oddsAtAdd: leg.bookOdds > 1 ? leg.bookOdds : 1.01,
      }));
    if (legs.length === 0) return;
    const stake = computeScaledStake(userBankroll, ticket.kellyPct);
    saveLocalJson(STORAGE_KEYS.BET_SLIP, { legs, stake });
    try {
      window.sessionStorage.setItem(COPY_SLIP_PENDING_KEY, '1');
    } catch {
      // Ignore sessionStorage errors
    }
    window.dispatchEvent(new CustomEvent('strike:copy-slip', { detail: { legs, stake } }));
    setCopiedKey(ticketKey(ticket, idx));
    onCopied?.();
  };

  const targetValue = sport === 'soccer' ? soccerTarget : racingTarget;
  const setTarget = sport === 'soccer' ? setSoccerTarget : setRacingTarget;
  const targetOptions = Array.from(
    { length: active.maxLegs - active.minLegs + 1 },
    (_, i) => active.minLegs + i,
  );

  return (
    <section className="relative overflow-hidden rounded-3xl bg-theme-panel backdrop-blur-xl ring-1 ring-emerald-500/15 shadow-[0_18px_50px_-24px_rgba(15,23,42,0.28)] p-5 sm:p-6 flex flex-col gap-5">
      {/* Ambient glow orbs */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-24 -left-16 w-72 h-72 rounded-full bg-emerald-500/10 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-20 right-0 w-72 h-72 rounded-full bg-sky-500/10 blur-3xl"
      />

      {/* Header */}
      <div className="relative flex items-start justify-between gap-4 flex-wrap">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-sky-500/15 ring-1 ring-sky-400/30 flex items-center justify-center shrink-0">
              <Ticket className="w-4 h-4 text-sky-400" />
            </div>
            <h3 className="text-base sm:text-lg font-extrabold tracking-tight text-theme-primary">
              Autonomous Multis — Betway Ready
            </h3>
          </div>
          <p className="text-xs text-theme-secondary opacity-75 mt-1.5 max-w-2xl leading-relaxed">
            Gatekeeper legs packed into balanced multibet tickets. Soccer {SOCCER_MULTI_MIN_LEGS}–
            {SOCCER_MULTI_MAX_LEGS} legs · Racing {RACING_MULTI_MIN_LEGS}–{RACING_MULTI_MAX_LEGS} legs
            (10 splits 5+5, 12 splits 6+6). Manual Betway placement — confirm odds before staking.
          </p>
        </div>

        <motion.button
          type="button"
          whileTap={{ scale: 0.96 }}
          onClick={() => void loadSoccerFeed()}
          disabled={feedLoading}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-theme-secondary ring-1 ring-slate-500/20 text-theme-primary hover:opacity-90 disabled:opacity-50 transition-all cursor-pointer whitespace-nowrap"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${feedLoading ? 'animate-spin' : ''}`} />
          <span>Refresh legs</span>
        </motion.button>
      </div>

      {/* Controls */}
      <div className="relative flex flex-wrap items-center gap-3">
        <div
          className="relative inline-flex items-center p-1 rounded-2xl bg-theme-secondary ring-1 ring-slate-500/20"
          role="tablist"
          aria-label="Multi sport"
        >
          {(['soccer', 'racing'] as MultiSport[]).map((s) => {
            const isActive = sport === s;
            return (
              <button
                key={s}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => startTransition(() => setSport(s))}
                className={`relative px-4 py-1.5 rounded-xl text-xs font-bold transition-colors cursor-pointer whitespace-nowrap ${
                  isActive ? 'text-sky-500' : 'text-theme-secondary hover:text-theme-primary'
                }`}
              >
                {isActive && (
                  <motion.span
                    layoutId="multi-sport-pill"
                    transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                    className="absolute inset-0 rounded-xl bg-sky-500/15 ring-1 ring-sky-500/35 shadow-[0_0_16px_-4px_rgba(14,165,233,0.4)]"
                  />
                )}
                <span className="relative z-10">{s === 'soccer' ? 'Soccer' : 'Horse Racing'}</span>
              </button>
            );
          })}
        </div>

        <label className="inline-flex items-center gap-2 rounded-2xl bg-theme-secondary ring-1 ring-slate-500/20 px-3.5 py-2 text-xs">
          <span className="text-theme-secondary font-medium whitespace-nowrap">Legs per ticket</span>
          <select
            value={targetValue}
            onChange={(e) => setTarget(Number(e.target.value))}
            aria-label="Legs per ticket"
            className="bg-transparent font-extrabold tabular text-theme-primary focus:outline-none cursor-pointer"
          >
            {targetOptions.map((n) => (
              <option key={n} value={n} className="bg-theme-panel text-theme-primary">
                {n}
              </option>
            ))}
          </select>
        </label>

        <label className="inline-flex items-center gap-2 rounded-2xl bg-theme-secondary ring-1 ring-slate-500/20 px-3.5 py-2 text-xs">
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
      </div>

      <p className="relative text-[11px] font-medium text-theme-secondary opacity-75 tabular">
        {active.candidates.length} candidate leg{active.candidates.length === 1 ? '' : 's'}
        {sport === 'racing' ? ` with model edge ≥ ${RACING_MULTI_MIN_EDGE_PCT}%` : ' from open gatekeeper slips'}
        {' · '}
        {active.built.tickets.length} ticket{active.built.tickets.length === 1 ? '' : 's'} of ~{targetValue} legs
        {active.built.excludedLegs.length > 0
          ? ` · ${active.built.excludedLegs.length} weakest leg(s) dropped to keep every ticket ≥ ${active.minLegs} legs`
          : ''}
      </p>

      {feedError && sport === 'soccer' && (
        <div className="relative rounded-2xl bg-rose-500/10 ring-1 ring-rose-500/30 px-4 py-3 text-xs text-rose-400">
          {feedError}
        </div>
      )}

      <AnimatePresence mode="wait">
        <motion.div
          key={sport}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.2, ease: 'easeOut' }}
          className="relative"
        >
          {active.built.tickets.length === 0 ? (
            <div className="rounded-2xl bg-theme-secondary ring-1 ring-dashed ring-slate-500/25 p-8 text-center">
              <p className="text-xs text-theme-secondary opacity-80">
                {sport === 'soccer'
                  ? `No multi yet — need at least ${active.minLegs} open gatekeeper legs on different fixtures. Run an agent sweep or wait for the next fixtures.`
                  : `No racing multi yet — need at least ${active.minLegs} upcoming races whose best runner carries a model edge ≥ ${RACING_MULTI_MIN_EDGE_PCT}%.`}
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
              {active.built.tickets.map((ticket, idx) => {
                const stake = computeScaledStake(userBankroll, ticket.kellyPct);
                const potential = Math.round(stake * ticket.combinedBookOdds * 100) / 100;
                const key = ticketKey(ticket, idx);
                const isCopied = copiedKey === key;

                return (
                  <motion.article
                    key={key}
                    whileHover={{ y: -2 }}
                    transition={{ type: 'spring', stiffness: 360, damping: 28 }}
                    className="relative overflow-hidden rounded-2xl bg-theme-secondary ring-1 ring-emerald-500/30 shadow-[0_0_30px_-14px_rgba(16,185,129,0.45)] p-4 sm:p-5 flex flex-col gap-3.5"
                  >
                    {/* Top accent bar */}
                    <div
                      aria-hidden="true"
                      className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-sky-400 via-emerald-400 to-cyan-400 opacity-85"
                    />

                    {/* Ticket Header */}
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] font-extrabold uppercase tracking-wider text-sky-500">
                          Ticket {idx + 1} · Multibet ({ticket.legs.length})
                        </span>
                      </div>
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-extrabold tabular text-emerald-500 ring-1 ring-emerald-500/30 shadow-[0_0_14px_-4px_rgba(16,185,129,0.4)]">
                        +{ticket.netEvPct.toFixed(1)}% EV
                      </span>
                    </div>

                    {/* Ticket Legs */}
                    <div className="flex flex-col gap-2">
                      {ticket.legs.map((leg) => {
                        const badges =
                          leg.sport === 'soccer' && leg.homeTeam && leg.awayTeam
                            ? resolveFixtureBadges(badgeLookup, leg.fixtureId, leg.homeTeam, leg.awayTeam)
                            : null;

                        return (
                          <div
                            key={leg.key}
                            className="group rounded-xl bg-theme-panel ring-1 ring-slate-500/15 hover:ring-emerald-500/35 px-3 py-2.5 flex items-center justify-between gap-3 transition-all"
                          >
                            <div className="flex items-center gap-2.5 min-w-0">
                              {badges ? (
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
                              ) : (
                                <div className="w-7 h-7 rounded-lg bg-violet-500/15 ring-1 ring-violet-400/25 flex items-center justify-center shrink-0">
                                  <Trophy className="w-3.5 h-3.5 text-violet-400" />
                                </div>
                              )}

                              <div className="min-w-0">
                                <div className="flex items-center gap-2 flex-wrap">
                                  <span className="text-[13px] font-bold text-theme-primary truncate">
                                    {leg.title}
                                  </span>
                                  <span className="inline-flex items-center rounded-md bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-500 ring-1 ring-emerald-500/25 whitespace-nowrap">
                                    {leg.selection}
                                  </span>
                                </div>
                                {leg.subtitle ? (
                                  <p className="text-[10.5px] text-theme-secondary opacity-75 truncate mt-0.5">
                                    {leg.subtitle}
                                  </p>
                                ) : null}
                              </div>
                            </div>

                            <div className="text-right shrink-0">
                              <span className="inline-flex items-center rounded-lg bg-emerald-500/15 px-2 py-0.5 text-xs font-extrabold tabular text-emerald-500">
                                @{leg.bookOdds.toFixed(2)}
                              </span>
                              <span className="block text-[10px] text-theme-secondary opacity-75 tabular mt-0.5">
                                Fair {leg.fairOdds.toFixed(2)} · +{leg.edgePct.toFixed(1)}%
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {/* Ticket KPI Summary */}
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1">
                      <div className="rounded-xl bg-theme-panel ring-1 ring-slate-500/15 px-2.5 py-1.5">
                        <span className="block text-[9.5px] uppercase tracking-wider text-theme-secondary opacity-70">
                          Combined
                        </span>
                        <span className="text-xs font-extrabold tabular text-theme-primary">
                          {ticket.combinedBookOdds.toFixed(2)}x
                        </span>
                      </div>
                      <div className="rounded-xl bg-theme-panel ring-1 ring-slate-500/15 px-2.5 py-1.5">
                        <span className="block text-[9.5px] uppercase tracking-wider text-theme-secondary opacity-70">
                          Kelly
                        </span>
                        <span className="text-xs font-extrabold tabular text-theme-primary">
                          {ticket.kellyPct.toFixed(2)}%
                        </span>
                      </div>
                      <div className="rounded-xl bg-emerald-500/12 ring-1 ring-emerald-500/25 px-2.5 py-1.5">
                        <span className="block text-[9.5px] uppercase tracking-wider text-emerald-500 font-semibold">
                          Suggested
                        </span>
                        <span className="text-xs font-extrabold tabular text-emerald-500">
                          R {stake.toLocaleString()}
                        </span>
                      </div>
                      <div className="rounded-xl bg-sky-500/12 ring-1 ring-sky-500/25 px-2.5 py-1.5">
                        <span className="block text-[9.5px] uppercase tracking-wider text-sky-500 font-semibold">
                          Est. Return
                        </span>
                        <span className="text-xs font-extrabold tabular text-sky-500">
                          R {potential.toLocaleString()}
                        </span>
                      </div>
                    </div>

                    {/* Action Bar */}
                    <div className="flex items-center justify-between gap-2 pt-1 flex-wrap">
                      <span className="inline-flex items-center gap-1.5 text-[10.5px] text-theme-secondary opacity-75">
                        <ShieldCheck className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                        Gatekeeper verified
                      </span>
                      <div className="flex items-center gap-2 flex-wrap">
                        <motion.button
                          type="button"
                          whileTap={{ scale: 0.96 }}
                          onClick={() => void handleCopyBetwayText(ticket, idx)}
                          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-gradient-to-r from-sky-500 to-cyan-400 hover:from-sky-400 hover:to-cyan-300 text-slate-950 shadow-[0_6px_20px_-6px_rgba(56,189,248,0.65)] transition-all cursor-pointer whitespace-nowrap"
                        >
                          {isCopied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                          <span>{isCopied ? 'Copied!' : 'Copy Betway Ticket'}</span>
                        </motion.button>
                        {sport === 'soccer' && (
                          <motion.button
                            type="button"
                            whileTap={{ scale: 0.96 }}
                            onClick={() => handleCopyToHudSlip(ticket, idx)}
                            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-emerald-500/15 ring-1 ring-emerald-500/35 text-emerald-500 hover:bg-emerald-500/25 transition-colors cursor-pointer whitespace-nowrap"
                          >
                            <Flag className="w-3.5 h-3.5" />
                            <span>HUD Slip</span>
                          </motion.button>
                        )}
                      </div>
                    </div>
                  </motion.article>
                );
              })}
            </div>
          )}
        </motion.div>
      </AnimatePresence>

      <p className="relative text-[11px] text-theme-secondary opacity-65">
        Tickets share legs — place one ticket per pool at the suggested stake, or split your stake
        across tickets so total exposure stays inside your plan. All legs must win for a multibet
        to pay.
      </p>
    </section>
  );
};
