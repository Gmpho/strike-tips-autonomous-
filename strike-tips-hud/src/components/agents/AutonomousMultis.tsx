import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Copy, Flag, RefreshCw, ShieldCheck, Ticket } from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from '../../lib/local-prefs';
import { useHUD } from '../../hooks/useHUD';
import type { BetSlipLeg } from '../football/BetSlipWidget';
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
      const res = await apiFetch('/api/football/agents/feed');
      if (!res.ok) throw new Error(`Agent feed request failed (${res.status})`);
      const data = (await res.json()) as AgentFeedResponse;
      setAgents(hydrateAgentFeed(data));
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
    <section className="rounded-2xl border border-theme bg-theme-secondary/80 p-4 sm:p-5 flex flex-col gap-4">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <Ticket className="w-5 h-5 text-sky-400 shrink-0" />
            <h3 className="text-base sm:text-lg font-bold tracking-tight text-theme-primary">
              Autonomous Multis — Betway Ready
            </h3>
            <span className="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300 border border-sky-500/30">
              Paid Features
            </span>
          </div>
          <p className="text-xs text-theme-secondary opacity-75 mt-1">
            Gatekeeper legs packed into balanced multibet tickets. Soccer {SOCCER_MULTI_MIN_LEGS}–
            {SOCCER_MULTI_MAX_LEGS} legs · Racing {RACING_MULTI_MIN_LEGS}–{RACING_MULTI_MAX_LEGS} legs
            (10 legs split 5+5, 12 split 6+6). Manual Betway placement — odds can drift before you
            place them.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadSoccerFeed()}
          disabled={feedLoading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border border-theme bg-theme-primary/40 text-theme-primary hover:bg-theme-secondary disabled:opacity-50 transition-colors cursor-pointer whitespace-nowrap"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${feedLoading ? 'animate-spin' : ''}`} />
          <span>Refresh legs</span>
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-2.5">
        <div className="inline-flex items-center p-1 rounded-xl bg-theme-primary/40 border border-theme" role="tablist" aria-label="Multi sport">
          {(['soccer', 'racing'] as MultiSport[]).map((s) => (
            <button
              key={s}
              type="button"
              role="tab"
              aria-selected={sport === s}
              onClick={() => setSport(s)}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold transition-colors cursor-pointer capitalize ${
                sport === s
                  ? 'bg-sky-500/20 text-sky-300 border border-sky-500/30'
                  : 'text-theme-secondary hover:text-theme-primary border border-transparent'
              }`}
            >
              {s === 'soccer' ? 'Soccer' : 'Horse Racing'}
            </button>
          ))}
        </div>

        <label className="inline-flex items-center gap-2 rounded-xl border border-theme bg-theme-primary/40 px-3 py-1.5 text-xs">
          <span className="text-theme-secondary font-medium whitespace-nowrap">Legs per ticket</span>
          <select
            value={targetValue}
            onChange={(e) => setTarget(Number(e.target.value))}
            aria-label="Legs per ticket"
            className="bg-transparent font-bold tabular text-theme-primary focus:outline-none cursor-pointer"
          >
            {targetOptions.map((n) => (
              <option key={n} value={n} className="bg-theme-panel">
                {n}
              </option>
            ))}
          </select>
        </label>

        <label className="inline-flex items-center gap-2 rounded-xl border border-theme bg-theme-primary/40 px-3 py-1.5 text-xs">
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
            className="w-24 bg-transparent text-right font-bold tabular text-theme-primary focus:outline-none"
          />
        </label>
      </div>

      <p className="text-[11px] text-theme-secondary opacity-75 tabular">
        {active.candidates.length} candidate leg{active.candidates.length === 1 ? '' : 's'}
        {sport === 'racing' ? ` with model edge ≥ ${RACING_MULTI_MIN_EDGE_PCT}%` : ' from open gatekeeper slips'}
        {' · '}
        {active.built.tickets.length} ticket{active.built.tickets.length === 1 ? '' : 's'} of ~{targetValue} legs
        {active.built.excludedLegs.length > 0
          ? ` · ${active.built.excludedLegs.length} weakest leg(s) dropped to keep every ticket ≥ ${active.minLegs} legs`
          : ''}
      </p>

      {feedError && sport === 'soccer' && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
          {feedError}
        </div>
      )}

      {active.built.tickets.length === 0 ? (
        <div className="rounded-xl border border-dashed border-theme bg-theme-primary/20 p-4 text-center">
          <p className="text-xs text-theme-secondary opacity-75">
            {sport === 'soccer'
              ? `No multi yet — need at least ${active.minLegs} open gatekeeper legs on different fixtures. Run an agent sweep or wait for the next fixtures.`
              : `No racing multi yet — need at least ${active.minLegs} upcoming races whose best runner carries a model edge ≥ ${RACING_MULTI_MIN_EDGE_PCT}%.`}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          {active.built.tickets.map((ticket, idx) => {
            const stake = computeScaledStake(userBankroll, ticket.kellyPct);
            const potential = Math.round(stake * ticket.combinedBookOdds * 100) / 100;
            const key = ticketKey(ticket, idx);
            return (
              <article
                key={key}
                className="rounded-xl border border-theme bg-theme-primary/40 p-3.5 flex flex-col gap-2.5"
              >
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-[11px] font-bold uppercase tracking-wider text-sky-300">
                    Ticket {idx + 1} · Multibet ({ticket.legs.length})
                  </span>
                  <span className="text-[11px] font-bold tabular text-emerald-400">
                    +{ticket.netEvPct.toFixed(1)}% EV
                  </span>
                </div>

                <div className="flex flex-col gap-1.5">
                  {ticket.legs.map((leg) => (
                    <div
                      key={leg.key}
                      className="text-xs text-theme-primary flex items-center justify-between gap-2 py-1 border-b border-theme/50 last:border-b-0"
                    >
                      <span className="min-w-0">
                        <strong className="font-semibold">{leg.selection}</strong>
                        <span className="text-theme-secondary"> · {leg.title}</span>
                        {leg.subtitle ? (
                          <span className="block text-[10px] text-theme-secondary opacity-70 truncate">{leg.subtitle}</span>
                        ) : null}
                      </span>
                      <span className="text-right shrink-0">
                        <span className="tabular font-bold text-emerald-400">@{leg.bookOdds.toFixed(2)}</span>
                        <span className="block text-[10px] text-theme-secondary opacity-75 tabular">
                          fair {leg.fairOdds.toFixed(2)} · +{leg.edgePct.toFixed(1)}%
                        </span>
                      </span>
                    </div>
                  ))}
                </div>

                <div className="flex items-center justify-between gap-2 pt-1 flex-wrap">
                  <div className="text-[11px] text-theme-secondary tabular flex items-center gap-2">
                    <ShieldCheck className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                    <span>
                      Combined{' '}
                      <strong className="text-theme-primary">{ticket.combinedBookOdds.toFixed(2)}</strong>
                      {' · '}Kelly <strong className="text-theme-primary">{ticket.kellyPct.toFixed(2)}%</strong>
                      {' · '}Suggested{' '}
                      <strong className="text-emerald-400">R {stake.toLocaleString()}</strong>
                      {' · '}Returns <strong className="text-theme-primary">R {potential.toLocaleString()}</strong>
                    </span>
                  </div>
                  <div className="flex items-center gap-2 flex-wrap">
                    <button
                      type="button"
                      onClick={() => void handleCopyBetwayText(ticket, idx)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-sky-500 hover:bg-sky-400 text-slate-950 transition-colors cursor-pointer whitespace-nowrap"
                    >
                      <Copy className="w-3.5 h-3.5" />
                      <span>{copiedKey === key ? 'Copied!' : 'Copy Betway Ticket'}</span>
                    </button>
                    {sport === 'soccer' && (
                      <button
                        type="button"
                        onClick={() => handleCopyToHudSlip(ticket, idx)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold border border-emerald-500/40 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25 transition-colors cursor-pointer whitespace-nowrap"
                      >
                        <Flag className="w-3.5 h-3.5" />
                        <span>HUD Slip</span>
                      </button>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <p className="text-[11px] text-theme-secondary opacity-70">
        Tickets share legs — place one ticket per pool at the suggested stake, or split your stake
        across tickets so total exposure stays inside your plan. All legs must win for a multibet
        to pay.
      </p>
    </section>
  );
};
