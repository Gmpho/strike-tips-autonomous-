import React, { useEffect, useMemo, useState } from 'react';
import { Ticket, Coins, Trophy, Calendar, Activity, Loader2, Star, MapPin } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import { useHUD } from '../hooks/useHUD';
import { apiFetch } from '../lib/api-fetch';
import { betStatus, isRefunded } from '../lib/bet-status';
import { CAMPAIGNS, markSeen } from '../lib/campaigns';
import { PromoCard } from './promos/PromoCard';
import {
  buildTrackOptions,
  exoticTrackLabel,
  filterByTrack,
} from '../lib/exotics-filter';

interface CombinationSelection {
  race: number;
  banker: string | number | { name?: string; number?: number };
  savers: (string | number | { name?: string; number?: number })[];
  distance_m?: number;
}

interface ExoticPlay {
  pool: string;
  legs: number[];
  combinations: CombinationSelection[];
  estimated_combinations: number;
  estimated_dividend: number;
  reasoning?: string;
  _track?: string;
  /** Where the pool structure came from: pdf | pdf+ai | ai | convention. */
  source?: string;
  /** TAB official per-leg cloth numbers, keyed by race: {"5": [1,7,9]}. */
  official?: Record<string, number[]>;
  /** ISO event date (YYYY-MM-DD). Boards persist per day until raceday. */
  event_date?: string;
  /** SA | UK | IRE | INTL — tags the meeting's racing jurisdiction. */
  jurisdiction?: string;
}

function sourceChip(source?: string): { label: string; cls: string } {
  switch (source) {
    case 'pdf':
      return { label: 'PDF official', cls: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30' };
    case 'pdf+ai':
      return { label: 'PDF + AI', cls: 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30' };
    case 'ai':
      return { label: 'AI analysis', cls: 'bg-purple-500/10 text-purple-300 border-purple-500/30' };
    case 'convention':
      return { label: 'Estimate', cls: 'bg-amber-500/10 text-amber-400 border-amber-500/30' };
    default:
      return { label: 'Estimate', cls: 'bg-slate-500/10 text-slate-400 border-slate-500/30' };
  }
}

interface DayGroup {
  key: string;
  label: string;
  countdown: string;
  urgent: boolean;
  plays: ExoticPlay[];
}

function dayInfo(eventDate?: string): { label: string; countdown: string; key: string; urgent: boolean } {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  let d: Date | null = null;
  if (eventDate && /^\d{4}-\d{2}-\d{2}$/.test(eventDate)) {
    const [y, m, dd] = eventDate.split('-').map(Number);
    d = new Date(y, m - 1, dd);
  }
  if (!d || isNaN(d.getTime())) {
    return { label: 'Upcoming', countdown: '', key: 'upcoming', urgent: false };
  }
  const diff = Math.round((d.getTime() - today.getTime()) / 86400000);
  const dayName = d.toLocaleDateString('en-ZA', { weekday: 'short', day: 'numeric', month: 'short' });
  if (diff <= 0) return { label: `Today · ${dayName}`, countdown: 'RACING TODAY', key: eventDate!, urgent: true };
  if (diff === 1) return { label: `Tomorrow · ${dayName}`, countdown: 'IN 1 DAY', key: eventDate!, urgent: false };
  return { label: dayName, countdown: `IN ${diff} DAYS`, key: eventDate!, urgent: false };
}

function groupPlaysByDay(plays: ExoticPlay[]): DayGroup[] {
  const map = new Map<string, DayGroup>();
  for (const play of plays) {
    const info = dayInfo(play.event_date);
    let g = map.get(info.key);
    if (!g) {
      g = { key: info.key, label: info.label, countdown: info.countdown, urgent: info.urgent, plays: [] };
      map.set(info.key, g);
    }
    g.plays.push(play);
  }
  return [...map.values()].sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

// Live board jurisdictions. "INTL" is an international card whose country the
// TAB manifest did not name — shown rather than silently dropped.
const JURISDICTION_FILTER = ["SA", "UK", "IRE", "INTL"];

export const ExoticsView: React.FC = () => {
  const { betHistory } = useHUD();
  const [activePlays, setActivePlays] = useState<ExoticPlay[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState<'active' | 'history'>('active');
  // "" = All tracks. Values are normalised track keys ("fairview", "ascot").
  const [trackFilter, setTrackFilter] = useState('');

  useEffect(() => {
    let active = true;
    const fetchExotics = async () => {
      try {
        const res = await apiFetch('/api/racing/exotics');
        if (res.ok && active) {
          const data = await res.json();
          const filtered = data?.filter((play: ExoticPlay) => JURISDICTION_FILTER.includes(play.jurisdiction ?? "SA")) || [];
          setActivePlays(filtered);
        }
      } catch (err) {
        console.error('Failed to fetch exotics:', err);
      } finally {
        if (active) setLoading(false);
      }
    };
    fetchExotics();
    return () => {
      active = false;
    };
  }, []);

  // Filter historical exotic bets from global ledger
  const exoticHistory = useMemo(
    () => betHistory.filter(b => b.confidence === 'EXOTIC'),
    [betHistory]
  );

  // Reset the track menu when switching tabs: a track with active pools may
  // have no settled tickets yet (and vice versa).
  useEffect(() => {
    setTrackFilter('');
  }, [activeTab]);

  // Track menu options and filtered rows for whichever tab is open.
  const trackOptions = useMemo(
    () => buildTrackOptions(activeTab === 'active' ? activePlays : exoticHistory),
    [activeTab, activePlays, exoticHistory]
  );
  const filteredActivePlays = useMemo(
    () => filterByTrack(activePlays, trackFilter),
    [activePlays, trackFilter]
  );
  const filteredHistory = useMemo(
    () => filterByTrack(exoticHistory, trackFilter),
    [exoticHistory, trackFilter]
  );
  const activeTotal = activePlays.length;
  const historyTotal = exoticHistory.length;

  // First-visit intro: shown until pools render, then marked seen forever.
  const [showIntro, setShowIntro] = useState<boolean>(() => {
    try {
      return !localStorage.getItem('strike_promo_seen')?.includes('pools-viewed');
    } catch {
      return false;
    }
  });
  useEffect(() => {
    if (activePlays.length > 0 && showIntro) {
      markSeen('pools-viewed');
      setShowIntro(false);
    }
  }, [activePlays.length, showIntro]);

  // Calculate Exotic stats
  // Refunded tickets (VOID/EXPIRED) are not staked money: the stake came
  // back. Counting them in both sides inflates turnover and drags ROI toward
  // zero, which read as "the exotics are bleeding" while 110 tickets were
  // simply voids.
  const settledHistory = filteredHistory.filter((b) => !isRefunded(b));
  const totalStaked = settledHistory.reduce((sum, b) => sum + b.stake, 0);
  const totalPayout = settledHistory.reduce((sum, b) => sum + (b.payout || 0), 0);
  const totalPnL = totalPayout - totalStaked;
  const exoticRoi = totalStaked > 0 ? (totalPnL / totalStaked) * 100 : 0;

  return (
    <motion.div
      initial={{ opacity: 0, y: 15 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
      className="p-3.5 sm:p-6 space-y-6 sm:space-y-8 w-full"
    >
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 sm:gap-4">
        <div>
          <h2 className="text-xl sm:text-2xl font-black bg-gradient-to-r from-purple-400 to-pink-400 bg-clip-text text-transparent flex items-center gap-2">
            <Ticket className="w-6 h-6 sm:w-7 sm:h-7 text-purple-400" />
            Exotic Betting Hub
          </h2>
          <p className="text-[10px] sm:text-xs text-theme-secondary mt-1 uppercase tracking-widest font-black">
            Multi-Leg Permutation & Coverage Analysis
          </p>
          <p className="text-[10px] sm:text-[11px] text-theme-secondary mt-2 max-w-3xl leading-relaxed normal-case tracking-normal font-medium">
            <span className="text-amber-300 font-bold">#Banker / #Saver</span> ={' '}
            <span className="text-purple-300 font-bold">your AI ticket</span> — permutations,
            cost &amp; settlement are built from these alone.{' '}
            <span className="text-emerald-300 font-bold">TAB official</span> is TAB&apos;s
            printed pick from the racecard PDF, shown for{' '}
            <span className="text-theme-primary font-bold">comparison only</span>.
          </p>
        </div>

      {/* First-visit intro: dismisses itself once pools render. */}
      {showIntro && (() => {
        const c = CAMPAIGNS.find((x) => x.id === 'exotics-intro');
        return c ? <PromoCard campaign={c} compact onAction={() => { markSeen('pools-viewed'); setShowIntro(false); }} /> : null;
      })()}

        {/* Tab Controls + track menu */}
        <div className="flex flex-col items-stretch sm:items-end gap-2 shrink-0">
          <div className="flex border border-theme p-1 rounded-2xl bg-theme-panel shrink-0">
            <button
              onClick={() => setActiveTab('active')}
              className={`px-4 py-2 rounded-xl text-xs font-black uppercase tracking-wider transition-all cursor-pointer ${
                activeTab === 'active'
                  ? 'bg-purple-500/20 text-purple-300 border border-purple-500/30'
                  : 'text-theme-secondary hover:text-theme-primary'
              }`}
            >
              Active Plays
            </button>
            <button
              onClick={() => setActiveTab('history')}
              className={`px-4 py-2 rounded-xl text-xs font-black uppercase tracking-wider transition-all cursor-pointer ${
                activeTab === 'history'
                  ? 'bg-purple-500/20 text-purple-300 border border-purple-500/30'
                  : 'text-theme-secondary hover:text-theme-primary'
              }`}
            >
              Settle Ledger
            </button>
          </div>
          <div className="flex items-center gap-2">
            <label
              htmlFor="exotics-track-filter"
              className="flex items-center gap-1 text-[10px] font-black uppercase tracking-widest text-theme-secondary"
            >
              <MapPin className="w-3.5 h-3.5 text-purple-400" />
              Track
            </label>
            <select
              id="exotics-track-filter"
              value={trackFilter}
              onChange={(e) => setTrackFilter(e.target.value)}
              disabled={trackOptions.length === 0}
              className="min-w-[150px] bg-theme-panel border border-theme rounded-xl px-3 py-2 text-xs font-bold text-theme-primary focus:outline-none focus:border-purple-500/50 disabled:opacity-50"
            >
              <option value="">
                All tracks ({activeTab === 'active' ? activeTotal : historyTotal})
              </option>
              {trackOptions.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {opt.label} ({opt.count})
                </option>
              ))}
            </select>
            {trackFilter && (
              <button
                onClick={() => setTrackFilter('')}
                className="text-[10px] font-black uppercase tracking-wider text-purple-300 hover:text-purple-200 px-1"
              >
                Clear
              </button>
            )}
          </div>
          {trackFilter && (
            <p className="text-[10px] font-bold text-theme-secondary sm:text-right">
              Showing{' '}
              {activeTab === 'active' ? filteredActivePlays.length : filteredHistory.length} of{' '}
              {activeTab === 'active' ? activeTotal : historyTotal} · {exoticTrackLabel(trackFilter)}
            </p>
          )}
        </div>
      </div>

      <AnimatePresence mode="wait">
        {activeTab === 'active' ? (
          <motion.div
            key="active-plays"
            initial={{ opacity: 0, x: -10 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 10 }}
            className="space-y-6"
          >
            {loading ? (
              <div className="flex flex-col items-center justify-center p-12 bg-theme-panel border border-theme rounded-3xl min-h-[300px]">
                <Loader2 className="w-8 h-8 text-purple-400 animate-spin mb-3" />
                <p className="text-xs text-theme-secondary uppercase tracking-widest font-black">Reading exotics memory...</p>
              </div>
            ) : activePlays.length === 0 ? (
              <div className="flex flex-col items-center justify-center p-12 bg-theme-panel border border-theme rounded-3xl min-h-[300px]">
                <Activity className="w-12 h-12 text-slate-600 mb-3" />
                <p className="text-sm font-bold text-theme-primary mb-1 uppercase tracking-wide">No Active Pools Found</p>
                <p className="text-xs text-theme-secondary text-center max-w-md font-bold">
                  Exotic blueprints are generated by the daily scan and persist per raceday until the event is over — future boards stay pinned with a countdown.
                </p>
              </div>
            ) : filteredActivePlays.length === 0 ? (
              <div className="flex flex-col items-center justify-center p-12 bg-theme-panel border border-theme rounded-3xl min-h-[300px]">
                <MapPin className="w-12 h-12 text-slate-600 mb-3" />
                <p className="text-sm font-bold text-theme-primary mb-1 uppercase tracking-wide">
                  No Pools at {exoticTrackLabel(trackFilter)}
                </p>
                <p className="text-xs text-theme-secondary text-center max-w-md font-bold mb-4">
                  This track has no active exotic boards right now.
                </p>
                <button
                  onClick={() => setTrackFilter('')}
                  className="px-4 py-2 rounded-xl text-xs font-black uppercase tracking-wider bg-purple-500/20 text-purple-300 border border-purple-500/30 hover:bg-purple-500/30 transition-all"
                >
                  Show all tracks
                </button>
              </div>
            ) : (
              <div className="space-y-8">
                {groupPlaysByDay(filteredActivePlays).map((group) => (
                  <section key={group.key}>
                    <div className="flex items-center gap-2.5 mb-4">
                      <Calendar className="w-4 h-4 text-purple-400 shrink-0" />
                      <h3 className="text-sm font-black text-theme-primary uppercase tracking-widest">
                        {group.label}
                      </h3>
                      <span className="text-[9px] font-black text-theme-secondary uppercase">
                        {group.plays.length} pool{group.plays.length === 1 ? '' : 's'}
                      </span>
                      <div className="flex-1 h-px bg-theme" />
                      {group.countdown && (
                        <span className={`px-2.5 py-1 text-[9px] font-black rounded-full border uppercase tracking-wider shrink-0 ${
                          group.urgent
                            ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30 animate-pulse'
                            : 'bg-amber-500/10 text-amber-400 border-amber-500/30'
                        }`}>
                          {group.countdown}
                        </span>
                      )}
                    </div>
                    <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
                      {group.plays.map((play, index) => {
                  // Cost must be derived from the SAME figure it is labelled
                  // with. Backend `estimated_combinations` and the blueprint
                  // product disagreed for some pools (Oct-2026), so the card
                  // showed e.g. "12 permutations / R18.00" — two answers to one
                  // question. The blueprint is the ticket, so it wins; the
                  // backend estimate is only a fallback when legs are absent.
                  const blueprintCombos = (play.combinations || []).reduce(
                    (acc, c) => acc * (1 + (Array.isArray(c.savers) ? c.savers.length : 0)),
                    1
                  );
                  const permutations = (play.combinations || []).length > 0
                    ? blueprintCombos
                    : (play.estimated_combinations || 0);
                  const estCost = permutations * 1.20; // Suggested R1.20 unit cost
                  return (
                    <motion.div
                      key={`${play._track}-${play.pool}-${index}`}
                      initial={{ opacity: 0, y: 10 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ delay: Math.min(index * 0.05, 0.3) }}
                      className="hud-card group p-6 border border-theme bg-theme-secondary rounded-3xl relative overflow-hidden flex flex-col justify-between hover:shadow-[0_0_30px_rgba(168,85,247,0.1)] transition-all"
                    >
                      <div>
                        {/* Pool Header */}
                        <div className="flex justify-between items-start mb-6">
                          <div>
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="text-[9px] font-black text-purple-400 bg-purple-500/10 px-2 py-0.5 border border-purple-500/30 rounded uppercase tracking-wider">
                                {play._track || 'TODAY'}
                              </span>
                              {(() => {
                                const s = sourceChip(play.source);
                                return (
                                  <span
                                    title="Where this pool's leg structure came from"
                                    className={`text-[9px] font-black px-2 py-0.5 border rounded uppercase tracking-wider ${s.cls}`}
                                  >
                                    {s.label}
                                  </span>
                                );
                              })()}
                              {play.event_date && (
                                <span className="text-[9px] font-black text-slate-400 bg-white/5 px-2 py-0.5 border border-theme rounded uppercase tracking-wider">
                                  {dayInfo(play.event_date).label}
                                </span>
                              )}
                            </div>
                            <h3 className="text-2xl font-black text-theme-primary tracking-tighter uppercase mt-1">
                              {play.pool}
                            </h3>
                          </div>
                          <div className="text-right">
                            <div className="text-[9px] text-theme-secondary font-black">EST. DIVIDEND</div>
                            <div
                              className="text-xl font-black text-emerald-400 tabular leading-none mt-1"
                              title="Estimate from field size and market openness — not a pool quote"
                            >
                              {typeof play.estimated_dividend === 'number' && play.estimated_dividend > 0
                                ? `~R${play.estimated_dividend.toLocaleString()}`
                                : '—'}
                            </div>
                          </div>
                        </div>

                        {/* Combinations Blueprint */}
                        <div className="bg-theme-panel rounded-2xl p-4 border border-theme mb-6">
                          <h4 className="text-[10px] text-theme-secondary font-black tracking-widest uppercase mb-3 flex items-center gap-1.5">
                            <Activity className="w-3.5 h-3.5 text-purple-400" />
                            Multi-Leg Structure
                          </h4>
                          <div className="space-y-3">
                            {(play.combinations || []).map((combo, idx) => {
                              const official = play.official?.[String(combo.race)];
                              return (
                              <div key={idx} className="border-b border-white/5 pb-2 last:border-b-0 last:pb-0">
                                <div className="flex items-center gap-3">
                                <div className="text-[10px] font-black text-purple-400 w-12 shrink-0">LEG {idx + 1}</div>
                                <div className="text-[9px] text-slate-500 uppercase shrink-0 font-bold">
                                  RACE {combo.race}{typeof combo.distance_m === 'number' && combo.distance_m > 0 ? ` · ${combo.distance_m}m` : ' · —'}
                                </div>
                                <div className="flex flex-wrap gap-1.5 flex-1 items-center">
                                  {/* Banker */}
                                  <span className="text-[11px] font-black text-amber-300 bg-amber-500/10 px-2 py-0.5 border border-amber-500/30 rounded-lg flex items-center gap-1">
                                    <Star className="w-3 h-3 fill-amber-300" />
                                    #{typeof combo.banker === 'object' ? (combo.banker as any)?.name || (combo.banker as any)?.number : combo.banker} (Banker)
                                  </span>
                                  {/* Savers */}
                                  {(combo.savers || []).map((s, sIdx) => (
                                    <span key={sIdx} className="text-[11px] font-black text-slate-300 bg-white/5 px-2 py-0.5 border border-theme rounded-lg">
                                      #{typeof s === 'object' ? (s as any)?.name || (s as any)?.number : s} (Saver)
                                    </span>
                                  ))}
                                </div>
                                </div>
                                {official && official.length > 0 && (
                                  <div className="flex items-center gap-2 mt-1.5 ml-0 sm:ml-[104px]">
                                    <span className="text-[8px] font-black uppercase tracking-widest text-emerald-400/80">TAB official</span>
                                    <span className="text-[11px] font-black text-emerald-300 tabular">
                                      {official.join(' · ')}
                                    </span>
                                    <span className="text-[8px] font-bold uppercase tracking-wider text-slate-500">reference only — not in ticket</span>
                                  </div>
                                )}
                              </div>
                              );
                            })}
                          </div>
                        </div>
                      </div>

                      {/* Summary Metrics */}
                      <div className="flex justify-between items-center pt-4 border-t border-white/5 mt-auto">
                        <div className="flex gap-4">
                          <div>
                            <div className="text-[9px] text-theme-secondary font-black uppercase">Permutations</div>
                            <div className="text-sm font-black text-theme-primary tabular">{permutations}</div>
                          </div>
                          <div>
                            <div className="text-[9px] text-theme-secondary font-black uppercase">Est. Cost</div>
                            <div className="text-sm font-black text-theme-primary tabular">R{estCost.toFixed(2)}</div>
                          </div>
                        </div>
                        <div className="text-[10px] text-slate-400 italic max-w-[50%] text-right font-bold">
                          {play.reasoning || "AI analyzed combination."}
                        </div>
                      </div>
                    </motion.div>
                  );
                })}
                    </div>
                  </section>
                ))}
              </div>
            )}
          </motion.div>
        ) : (
          <motion.div
            key="history-ledger"
            initial={{ opacity: 0, x: 10 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -10 }}
            className="space-y-6"
          >
            {/* KPI metrics row */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              <div className="p-4 rounded-2xl bg-theme-panel border border-theme">
                <Coins className="w-4 h-4 text-purple-400 mb-3" />
                <div className="text-xl font-black text-theme-primary mb-0.5 tabular">R{totalStaked.toFixed(2)}</div>
                <div className="text-[9px] text-theme-secondary font-black uppercase">Total Exotic Staked</div>
              </div>
              <div className="p-4 rounded-2xl bg-theme-panel border border-theme">
                <Trophy className="w-4 h-4 text-emerald-400 mb-3" />
                <div className="text-xl font-black text-theme-primary mb-0.5 tabular">R{totalPayout.toFixed(2)}</div>
                <div className="text-[9px] text-theme-secondary font-black uppercase">Total Returns</div>
              </div>
              <div className="p-4 rounded-2xl bg-theme-panel border border-theme">
                <Trophy className="w-4 h-4 text-purple-400 mb-3" />
                <div className={`text-xl font-black mb-0.5 tabular ${totalPnL >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                  {totalPnL >= 0 ? '+' : ''}R{totalPnL.toFixed(2)}
                </div>
                <div className="text-[9px] text-theme-secondary font-black uppercase">Net Profit/Loss</div>
              </div>
              <div className="p-4 rounded-2xl bg-theme-panel border border-theme">
                <Activity className="w-4 h-4 text-amber-500 mb-3" />
                <div className={`text-xl font-black mb-0.5 tabular ${totalPnL >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                  {exoticRoi.toFixed(1)}%
                </div>
                <div className="text-[9px] text-theme-secondary font-black uppercase">Exotics ROI</div>
              </div>
            </div>

            {/* Historic Exotics Table */}
            <div className="p-6 rounded-2xl bg-theme-panel border border-theme">
              <div className="flex items-center gap-3 mb-6">
                <Calendar className="w-4 h-4 text-purple-400" />
                <h3 className="text-xs font-black text-theme-primary uppercase tracking-widest">Exotic Bet History</h3>
              </div>
              {filteredHistory.length === 0 ? (
                <p className="text-xs text-theme-secondary font-bold">
                  {exoticHistory.length > 0 && trackFilter
                    ? `No settled exotic tickets at ${exoticTrackLabel(trackFilter)}.`
                    : 'No historic exotic bets recorded.'}
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-theme text-theme-secondary font-black uppercase text-[10px]">
                        <th className="py-3 px-2">Ticket ID</th>
                        <th className="py-3 px-2">Track</th>
                        <th className="py-3 px-2">Pool Description</th>
                        <th className="py-3 px-2 text-right">Stake</th>
                        <th className="py-3 px-2 text-right">Payout</th>
                        <th className="py-3 px-2 text-center">Status</th>
                      </tr>
                    </thead>
                    <tbody className="text-theme-primary font-mono font-bold">
                      {filteredHistory.map(bet => (
                        <tr key={bet.id} className="border-b border-theme/50 hover:bg-white/2 transition-colors">
                          <td className="py-3 px-2 truncate max-w-[120px]">{bet.id}</td>
                          <td className="py-3 px-2 uppercase">{bet.track}</td>
                          <td className="py-3 px-2 text-purple-300">{bet.horse}</td>
                          <td className="py-3 px-2 text-right tabular">R{bet.stake.toFixed(2)}</td>
                          <td className="py-3 px-2 text-right tabular text-emerald-400">
                            {betStatus(bet) === 'WON' ? `R${(bet.payout ?? 0).toFixed(2)}` : '-'}
                          </td>
                          <td className="py-3 px-2 text-center">
                            {(() => {
                              // VOID/EXPIRED are terminal refunds, not open
                              // money — they used to render as "OPEN" forever.
                              const st = betStatus(bet);
                              const label = st === 'PENDING' ? 'OPEN' : st;
                              const cls =
                                st === 'WON'
                                  ? 'border-emerald-500/30 text-emerald-400 bg-emerald-500/10'
                                  : st === 'LOST'
                                    ? 'border-red-500/30 text-red-400 bg-red-500/10'
                                    : st === 'VOID' || st === 'EXPIRED'
                                      ? 'border-slate-500/30 text-slate-400 bg-slate-500/10'
                                      : 'border-amber-500/30 text-amber-400 bg-amber-500/10';
                              return (
                                <span className={`text-[10px] px-2 py-0.5 rounded font-black border uppercase ${cls}`}>
                                  {label}
                                </span>
                              );
                            })()}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
};
