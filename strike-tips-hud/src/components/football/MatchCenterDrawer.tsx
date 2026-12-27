import React, { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { X } from 'lucide-react';
import { ClubBadge } from './ClubBadge';
import { EventMarketsBoard } from './EventMarketsBoard';
import { GoalsOddsTimeline } from './GoalsOddsTimeline';
import { ModelFairMarketsPanel } from './ModelFairMarketsPanel';
import { OddsButton } from './OddsButton';
import { TacticalLineupPitch } from './TacticalLineupPitch';
import { apiFetch } from '../../lib/api-fetch';
import {
  ODDS_HISTORY_EVENT,
  getFixtureOddsHistory,
  mergeH2HMeetings,
  type OddsHistoryTick,
} from '../../lib/football-odds-history';
import {
  fetchTeamFormBatchClient,
  loadCachedTeamFormMap,
  saveCachedTeamFormMap,
  teamFormPairKey,
  type FixtureFormPair,
} from '../../lib/football-team-form';
import { loadCachedEntry, saveCachedEntry } from '../../lib/local-prefs';
import {
  LEAGUES,
  formatEventMarketTitle,
  getGoalTypeLabel,
  getGoalTypeShort,
  getPeriodGoals,
  type GoalType,
  type MatchEvent,
  type OddsFormat,
  type SampleFixture,
  type SlipMarketKey,
} from './sampleData';

export function isH2hEmpty(
  h2h: { homeWins?: number; draws?: number; awayWins?: number; recent?: unknown[] } | null | undefined,
): boolean {
  const totalResults = (h2h?.homeWins ?? 0) + (h2h?.draws ?? 0) + (h2h?.awayWins ?? 0);
  const recentCount = Array.isArray(h2h?.recent) ? h2h.recent.length : 0;
  return totalResults === 0 && recentCount === 0;
}

type DrawerTab = 'tracker' | 'stats' | 'lineups' | 'h2h';

const goalTypeTone = (goalType?: GoalType): string => {
  switch (goalType) {
    case 'penalty':
      return 'text-sky-400';
    case 'own_goal':
      return 'text-rose-400';
    case 'open_play':
    default:
      return 'text-emerald-400';
  }
};

const GoalScorersTimeline: React.FC<{
  events: MatchEvent[];
  homeName: string;
  awayName: string;
  isLive: boolean;
  kickoff: string;
}> = ({ events, homeName, awayName, isLive, kickoff }) => {
  const goals = [...events]
    .filter((ev) => ev.type === 'goal')
    .sort((a, b) => a.minute - b.minute);

  return (
    <div className="rounded-xl border border-theme bg-theme-secondary p-3.5 flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-theme-primary">Goal Scorers Timeline</h3>
        <span className="text-[11px] text-theme-secondary opacity-70 tabular">
          {goals.length} {goals.length === 1 ? 'goal' : 'goals'}
        </span>
      </div>

      {goals.length === 0 ? (
        <p className="text-xs text-theme-secondary opacity-70 py-1">
          {isLive ? 'No goals scored yet.' : `Pre-match · Kickoff ${kickoff}`}
        </p>
      ) : (
        <div className="relative flex flex-col gap-2.5">
          {/* Center axis line */}
          <span
            aria-hidden="true"
            className="absolute left-1/2 top-1 bottom-1 w-0 -translate-x-1/2 border-l border-theme"
          />
          {goals.map((ev) => {
            const isHome = ev.side === 'home';
            const shortTag = getGoalTypeShort(ev.goalType);
            const label = getGoalTypeLabel(ev.goalType);
            const tone = goalTypeTone(ev.goalType);

            return (
              <div
                key={ev.id}
                className="grid grid-cols-[1fr_auto_1fr] items-center gap-2.5 text-xs relative"
              >
                {/* Home scorer slot */}
                <div className={isHome ? 'text-right pr-0.5' : ''}>
                  {isHome && (
                    <div>
                      <p className="font-bold text-theme-primary leading-tight">
                        {ev.player}
                        {shortTag ? (
                          <span className={`ml-1 font-semibold ${tone}`}>({shortTag})</span>
                        ) : null}
                      </p>
                      <p className="text-[11px] leading-tight mt-0.5">
                        <span className={`font-semibold ${tone}`}>{label}</span>
                        {ev.assist ? (
                          <span className="text-theme-secondary opacity-75"> · ast {ev.assist}</span>
                        ) : null}
                      </p>
                    </div>
                  )}
                </div>

                {/* Minute stamp center node */}
                <span
                  className="px-2 py-0.5 rounded-full bg-theme-panel border border-theme tabular text-[11px] font-bold text-theme-primary z-10 min-w-[40px] text-center"
                  title={`${ev.minute}' · ${isHome ? homeName : awayName} · ${label}`}
                >
                  {ev.minute}&apos;
                </span>

                {/* Away scorer slot */}
                <div className={!isHome ? 'text-left pl-0.5' : ''}>
                  {!isHome && (
                    <div>
                      <p className="font-bold text-theme-primary leading-tight">
                        {ev.player}
                        {shortTag ? (
                          <span className={`ml-1 font-semibold ${tone}`}>({shortTag})</span>
                        ) : null}
                      </p>
                      <p className="text-[11px] leading-tight mt-0.5">
                        <span className={`font-semibold ${tone}`}>{label}</span>
                        {ev.assist ? (
                          <span className="text-theme-secondary opacity-75"> · ast {ev.assist}</span>
                        ) : null}
                      </p>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

interface MatchCenterDrawerProps {
  fixture: SampleFixture | null;
  oddsFormat: OddsFormat;
  onClose: () => void;
  onJumpToValue: () => void;
  isSelectionActive?: (fixtureId: string, marketKey: SlipMarketKey) => boolean;
  onToggleSelection?: (
    fixture: SampleFixture,
    marketKey: SlipMarketKey,
    marketLabel: string,
    odds: number,
  ) => void;
}

const MomentumChart: React.FC<{
  series: number[];
  homeName: string;
  awayName: string;
}> = ({ series, homeName, awayName }) => {
  if (series.length === 0) {
    return (
      <div className="py-5 text-center text-xs text-theme-secondary opacity-70 border border-dashed border-theme rounded-xl">
        Live attacking momentum is not provided by the current feed.
      </div>
    );
  }

  const width = 360;
  const height = 104;
  const midY = height / 2;
  const barW = width / Math.max(series.length, 1);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between text-[11px] text-theme-secondary opacity-80">
        <span>{homeName} pressure (above)</span>
        <span>{awayName} pressure (below)</span>
      </div>
      <div className="rounded-xl border border-theme bg-theme-secondary p-2">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="w-full h-28"
          role="img"
          aria-label={`Attacking momentum chart comparing ${homeName} and ${awayName}`}
        >
          <line
            x1="0"
            y1={midY}
            x2={width}
            y2={midY}
            stroke="currentColor"
            strokeOpacity="0.2"
            strokeWidth="1"
          />
          {series.map((val, i) => {
            const clamped = Math.max(-100, Math.min(100, val));
            const h = Math.max(3, (Math.abs(clamped) / 100) * (midY - 6));
            const x = i * barW + 2;
            const y = clamped >= 0 ? midY - h : midY;
            const fill = clamped >= 0 ? '#10b981' : '#f43f5e';
            return (
              <rect
                key={i}
                x={x}
                y={y}
                width={Math.max(4, barW - 4)}
                height={h}
                rx="2"
                fill={fill}
                fillOpacity="0.88"
              />
            );
          })}
        </svg>
      </div>
    </div>
  );
};

type MatchCenterPayload = {
  ok?: boolean;
  source?: string;
  stats?: { rows?: Array<{label:string; home:number|null; away:number|null}>; possession?: [number,number] };
  events?: MatchEvent[];
  lineups?: any;
  h2h?: any;
  matchInfo?: { venue?: string|null; referee?: string|null; attendance?: number|null };
};

export const MatchCenterDrawer: React.FC<MatchCenterDrawerProps> = ({
  fixture,
  oddsFormat,
  onClose,
  onJumpToValue,
  isSelectionActive,
  onToggleSelection,
}) => {
  const [tab, setTab] = useState<DrawerTab>('tracker');
  const [matchCenter, setMatchCenter] = useState<MatchCenterPayload | null>(null);
  const [mcLoading, setMcLoading] = useState(false);
  const [oddsTicks, setOddsTicks] = useState<OddsHistoryTick[]>([]);
  const [scheduleForm, setScheduleForm] = useState<FixtureFormPair | null>(null);

  useEffect(() => {
    if (!fixture) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [fixture, onClose]);

  useEffect(() => {
    if (!fixture) { setMatchCenter(null); return; }
    let cancelled = false;
    const cacheKey = `st_football_mc_v1:${fixture.league}:${fixture.home.name}:${fixture.away.name}:${fixture.kickoff}`;
    const cached = loadCachedEntry<MatchCenterPayload>(cacheKey);
    setMatchCenter(cached?.data ?? null);
    const load = async () => {
      try {
        setMcLoading(true);
        const qs = new URLSearchParams({
          league: fixture.league,
          home: fixture.home.name,
          away: fixture.away.name,
          kickoff: fixture.kickoff || '',
        });
        const res = await apiFetch(`/api/football/match-center?${qs.toString()}`);
        const data = await res.json().catch(() => null);
        if (!cancelled) {
          if (data && data.ok) {
            setMatchCenter(data);
            saveCachedEntry(cacheKey, data);
          } else if (!cached?.data) {
            setMatchCenter(null);
          }
        }
      } catch {
        if (!cancelled) setMatchCenter((prev) => prev ?? cached?.data ?? null);
      } finally {
        if (!cancelled) setMcLoading(false);
      }
    };
    void load();
    const t = window.setInterval(() => { void load(); }, fixture.isLive ? 60000 : 300000);
    return () => { cancelled = true; window.clearInterval(t); };
  }, [fixture?.id, fixture?.league, fixture?.home?.name, fixture?.away?.name, fixture?.kickoff, fixture?.isLive]);

  useEffect(() => {
    if (!fixture) {
      setOddsTicks([]);
      return;
    }
    const syncTicks = () => {
      const entry = getFixtureOddsHistory(fixture.id);
      setOddsTicks(entry?.ticks ?? []);
    };
    syncTicks();
    window.addEventListener(ODDS_HISTORY_EVENT, syncTicks);
    window.addEventListener('storage', syncTicks);
    return () => {
      window.removeEventListener(ODDS_HISTORY_EVENT, syncTicks);
      window.removeEventListener('storage', syncTicks);
    };
  }, [fixture?.id]);

  useEffect(() => {
    if (!fixture) {
      setScheduleForm(null);
      return;
    }
    let cancelled = false;
    const key = teamFormPairKey(fixture.league, fixture.home.name, fixture.away.name);
    const cachedMap = loadCachedTeamFormMap();
    if (cachedMap[key]) {
      setScheduleForm(cachedMap[key]);
      return;
    }
    setScheduleForm(null);
    const loadForm = async () => {
      try {
        const pairs = await fetchTeamFormBatchClient([
          { league: fixture.league, homeName: fixture.home.name, awayName: fixture.away.name },
        ]);
        if (!cancelled && pairs[0]) {
          setScheduleForm(pairs[0]);
          const current = loadCachedTeamFormMap();
          current[key] = pairs[0];
          saveCachedTeamFormMap(current);
        }
      } catch {
        // Keep match-center H2H honest when team schedules are unavailable.
      }
    };
    void loadForm();
    return () => { cancelled = true; };
  }, [fixture?.id, fixture?.league, fixture?.home?.name, fixture?.away?.name]);

  const leagueMeta = fixture ? LEAGUES[fixture.league] : null;
  const displayEvents: MatchEvent[] = (matchCenter?.events && matchCenter.events.length > 0) ? (matchCenter.events as MatchEvent[]) : (fixture?.events || []);
  const displayStats = (() => {
    const rows = matchCenter?.stats?.rows;
    if (rows && rows.length > 0) {
      const find = (label: string) => rows.find(r => r.label.toLowerCase() === label.toLowerCase());
      const pair = (_label: string, keys: string[]) => {
        for (const k of keys) { const r = find(k); if (r && (r.home !== null || r.away !== null)) return [Number(r.home||0), Number(r.away||0)] as [number,number]; }
        return null;
      };
      return {
        possession: pair('Possession (%)', ['Possession (%)']) || fixture?.stats.possession || [0,0],
        shots: pair('Shots', ['Shots', 'Total shots']) || fixture?.stats.shots || [0,0],
        onTarget: pair('Shots on target', ['Shots on target']) || fixture?.stats.onTarget || [0,0],
        corners: pair('Corners', ['Corners']) || fixture?.stats.corners || [0,0],
        dangerousAttacks: pair('Dangerous attacks', ['Dangerous attacks']) || fixture?.stats.dangerousAttacks || [0,0],
        yellowCards: pair('Yellow cards', ['Yellow cards']) || fixture?.stats.yellowCards || [0,0],
        redCards: pair('Red cards', ['Red cards']) || fixture?.stats.redCards || [0,0],
        fouls: pair('Fouls', ['Fouls']),
        saves: pair('Saves', ['Saves']),
        offsides: pair('Offsides', ['Offsides']),
        _rows: rows,
      };
    }
    return fixture ? { ...fixture.stats, fouls: null, saves: null, offsides: null, _rows: [] as any[] } : null;
  })();
  const displayH2h = (() => {
    const mcH2h = matchCenter?.h2h;
    const schedH2h = scheduleForm?.h2h;
    const mergedRecent = mergeH2HMeetings(
      Array.isArray(mcH2h?.recent) ? mcH2h.recent : [],
      Array.isArray(schedH2h?.recent) ? schedH2h.recent : [],
    );
    if (mergedRecent.length > 0 && fixture) {
      let homeWins = 0;
      let draws = 0;
      let awayWins = 0;
      let goals = 0;
      let btts = 0;
      let scored = 0;
      const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '');
      const homeNorm = norm(fixture.home.name);
      for (const m of mergedRecent) {
        const match = /^\s*(\d+)\s*[-–]\s*(\d+)\s*$/.exec(String(m.score || ''));
        if (!match) continue;
        const sh = Number(match[1]);
        const sa = Number(match[2]);
        scored += 1;
        goals += sh + sa;
        if (sh > 0 && sa > 0) btts += 1;
        const mHome = norm(m.home);
        const sameOrder = mHome === homeNorm || mHome.includes(homeNorm) || homeNorm.includes(mHome);
        if (sh === sa) draws += 1;
        else if ((sh > sa && sameOrder) || (sa > sh && !sameOrder)) homeWins += 1;
        else awayWins += 1;
      }
      return {
        homeWins,
        draws,
        awayWins,
        avgGoals: scored > 0 ? goals / scored : null,
        bttsPct: scored > 0 ? Math.round((btts / scored) * 100) : null,
        recent: mergedRecent,
      };
    }
    return mcH2h || schedH2h || fixture?.h2h;
  })();
  const displayLineups = (matchCenter?.lineups && ((matchCenter.lineups.home?.starters || []).length > 0 || (matchCenter.lineups.away?.starters || []).length > 0))
    ? matchCenter.lineups : fixture?.lineups;

  return (
    <AnimatePresence>
      {fixture && leagueMeta && (
        <motion.div
          key="match-center-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-50 bg-black/65 backdrop-blur-sm flex justify-end items-end sm:items-stretch"
        >
          <motion.aside
            role="dialog"
            aria-modal="true"
            aria-label={`${fixture.home.name} vs ${fixture.away.name} match center`}
            initial={{ x: 40, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: 40, opacity: 0 }}
            transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
            onClick={(e) => e.stopPropagation()}
            className="w-full sm:max-w-lg max-h-[88dvh] sm:max-h-screen sm:h-full rounded-t-3xl sm:rounded-none sm:border-l border-t sm:border-t-0 border-theme bg-theme-panel flex flex-col overflow-hidden"
          >
            {/* Header */}
            <div className="p-4 sm:p-5 border-b border-theme flex flex-col gap-4 shrink-0">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-xs text-theme-secondary min-w-0">
                  <ClubBadge
                    name={leagueMeta.label}
                    code={leagueMeta.shortLabel}
                    primaryColor={leagueMeta.primaryColor}
                    accentColor={leagueMeta.accentColor}
                    logoUrl={leagueMeta.logoUrl}
                    size="xs"
                    variant="league"
                  />
                  <span className="truncate font-semibold">
                    {fixture.leagueLabel} · {fixture.bookmaker}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="Close Match Center"
                  className="w-10 h-10 rounded-xl border border-theme bg-theme-secondary flex items-center justify-center text-theme-secondary hover:text-theme-primary transition-colors shrink-0"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-3">
                <div className="flex flex-col items-center gap-1.5 text-center">
                  <ClubBadge
                    name={fixture.home.name}
                    code={fixture.home.code}
                    primaryColor={fixture.home.primaryColor}
                    accentColor={fixture.home.accentColor}
                    logoUrl={fixture.home.logoUrl}
                    size="lg"
                  />
                  <span className="text-sm font-bold text-theme-primary">
                    {fixture.home.name}
                  </span>
                </div>

                <div className="text-center px-2">
                  <p className="text-2xl sm:text-3xl font-bold tabular text-theme-primary">
                    {fixture.score.home != null && fixture.score.away != null
                      ? `${fixture.score.home} – ${fixture.score.away}`
                      : 'vs'}
                  </p>
                  <p
                    className={`text-xs tabular mt-1 font-semibold ${
                      fixture.isLive ? 'text-emerald-400' : 'text-theme-secondary opacity-75'
                    }`}
                  >
                    {fixture.isLive
                      ? `Live · ${fixture.countdown}`
                      : fixture.countdown && fixture.countdown !== fixture.kickoff
                      ? `${fixture.kickoff} · ${fixture.countdown}`
                      : fixture.kickoff}
                  </p>
                  {matchCenter?.matchInfo && (matchCenter.matchInfo.venue || matchCenter.matchInfo.referee || matchCenter.matchInfo.attendance) && (
                    <p className="text-[11px] text-theme-secondary opacity-65 mt-1 truncate max-w-[180px] mx-auto">
                      {[
                        matchCenter.matchInfo.venue,
                        matchCenter.matchInfo.referee ? `Ref: ${matchCenter.matchInfo.referee}` : null,
                        matchCenter.matchInfo.attendance ? `${matchCenter.matchInfo.attendance.toLocaleString()} att.` : null,
                      ].filter(Boolean).join(' · ')}
                    </p>
                  )}
                </div>

                <div className="flex flex-col items-center gap-1.5 text-center">
                  <ClubBadge
                    name={fixture.away.name}
                    code={fixture.away.code}
                    primaryColor={fixture.away.primaryColor}
                    accentColor={fixture.away.accentColor}
                    logoUrl={fixture.away.logoUrl}
                    size="lg"
                  />
                  <span className="text-sm font-bold text-theme-primary">
                    {fixture.away.name}
                  </span>
                </div>
              </div>

              {/* Quick 1X2 market strip with animated arrows */}
              <div className="grid grid-cols-3 gap-2">
                <OddsButton
                  label="Home (1)"
                  quote={fixture.markets.home}
                  format={oddsFormat}
                  compact
                  selected={isSelectionActive?.(fixture.id, '1')}
                  onClick={() =>
                    onToggleSelection
                      ? onToggleSelection(fixture, '1', `Home (${fixture.home.name})`, fixture.markets.home.current ?? 0)
                      : onJumpToValue()
                  }
                />
                <OddsButton
                  label="Draw (X)"
                  quote={fixture.markets.draw}
                  format={oddsFormat}
                  compact
                  selected={isSelectionActive?.(fixture.id, 'X')}
                  onClick={() =>
                    onToggleSelection
                      ? onToggleSelection(fixture, 'X', 'Draw (X)', fixture.markets.draw.current ?? 0)
                      : onJumpToValue()
                  }
                />
                <OddsButton
                  label="Away (2)"
                  quote={fixture.markets.away}
                  format={oddsFormat}
                  compact
                  selected={isSelectionActive?.(fixture.id, '2')}
                  onClick={() =>
                    onToggleSelection
                      ? onToggleSelection(fixture, '2', `Away (${fixture.away.name})`, fixture.markets.away.current ?? 0)
                      : onJumpToValue()
                  }
                />
              </div>
            </div>

            {/* Inner Tabs */}
            <div className="flex items-center border-b border-theme px-4 gap-1 shrink-0 overflow-x-auto custom-scrollbar">
              {([
                { id: 'tracker', label: 'Tracker' },
                { id: 'stats', label: 'Stats' },
                { id: 'lineups', label: 'Lineups' },
                { id: 'h2h', label: 'Head-to-Head' },
              ] as const).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className={`px-3 py-3 text-xs sm:text-sm font-semibold border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                    tab === item.id
                      ? 'border-emerald-500 text-theme-primary'
                      : 'border-transparent text-theme-secondary opacity-70 hover:opacity-100'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            {/* Scrollable Body */}
            <div className="flex-1 overflow-y-auto custom-scrollbar p-4 sm:p-5 flex flex-col gap-5">
              {tab === 'tracker' && (
                <>
                  {/* Possession */}
                  {(() => {
                    const homePoss = displayStats?.possession?.[0] ?? 0;
                    const awayPoss = displayStats?.possession?.[1] ?? 0;
                    const hasPoss = homePoss > 0 || awayPoss > 0;
                    return (
                      <div>
                        <div className="flex justify-between text-xs tabular font-semibold text-theme-primary mb-1.5">
                          <span>{hasPoss ? `${homePoss}%` : '—'}</span>
                          <span className="font-normal text-theme-secondary opacity-75">
                            Possession {mcLoading ? <span className="opacity-60">· updating…</span> : null}
                          </span>
                          <span>{hasPoss ? `${awayPoss}%` : '—'}</span>
                        </div>
                        <div className="h-2.5 rounded-full bg-theme-secondary overflow-hidden flex">
                          {hasPoss && (
                            <>
                              <div
                                className="h-full bg-emerald-500 transition-all duration-300"
                                style={{ width: `${homePoss}%` }}
                              />
                              <div
                                className="h-full bg-rose-500/80 transition-all duration-300"
                                style={{ width: `${awayPoss}%` }}
                              />
                            </>
                          )}
                        </div>
                      </div>
                    );
                  })()}

                  {/* Chronological Goals & Odds Swings Timeline */}
                  <GoalsOddsTimeline
                    events={displayEvents}
                    ticks={oddsTicks}
                    homeName={fixture.home.name}
                    awayName={fixture.away.name}
                    homeCode={fixture.home.code}
                    awayCode={fixture.away.code}
                    isLive={fixture.isLive}
                    currentMinute={fixture.minute}
                  />

                  {/* Goal Scorers Timeline */}
                  <GoalScorersTimeline
                    events={displayEvents}
                    homeName={fixture.home.name}
                    awayName={fixture.away.name}
                    isLive={fixture.isLive}
                    kickoff={fixture.kickoff}
                  />

                  {/* Momentum SVG meter */}
                  <MomentumChart
                    series={fixture.momentum}
                    homeName={fixture.home.name}
                    awayName={fixture.away.name}
                  />

                  {/* Minute-by-minute timeline */}
                  <div className="flex flex-col gap-2">
                    <h3 className="text-xs font-semibold text-theme-secondary">
                      Minute-by-Minute Timeline
                    </h3>
                    <div className="flex flex-col">
                      {displayEvents.length === 0 ? (
                        <p className="text-xs text-theme-secondary opacity-70 py-2">No timeline events available yet.</p>
                      ) : displayEvents.map((ev) => (
                        <div
                          key={ev.id}
                          className="py-3 border-b border-theme last:border-b-0 flex items-start gap-3 text-xs"
                        >
                          <span className="tabular font-bold text-theme-secondary w-9 shrink-0">
                            {ev.minute > 0 ? `${ev.minute}'` : 'PRE'}
                          </span>
                          <div className="min-w-0 flex-1">
                            <p className="font-semibold text-theme-primary">
                              {ev.type === 'goal' && (
                                <span className={`mr-1.5 ${goalTypeTone(ev.goalType)}`}>
                                  Goal · {getGoalTypeLabel(ev.goalType)}
                                </span>
                              )}
                              {ev.type === 'yellow' && (
                                <span className="text-amber-400 mr-1.5">Yellow card</span>
                              )}
                              {ev.type === 'red' && (
                                <span className="text-rose-400 mr-1.5">Red card</span>
                              )}
                              {ev.player} ·{' '}
                              <span className="font-normal text-theme-secondary opacity-75">
                                {ev.side === 'home' ? fixture.home.name : fixture.away.name}
                              </span>
                            </p>
                            <p className="text-theme-secondary opacity-75 mt-0.5">
                              {ev.detail}
                              {ev.assist ? ` (Assist: ${ev.assist})` : ''}
                            </p>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </>
              )}

              {tab === 'stats' && (
                <div className="flex flex-col gap-4">
                  {(() => {
                    const rows = (displayStats as any)?._rows?.length
                      ? (displayStats as any)._rows
                          .filter((r: any) => r.home !== null || r.away !== null)
                          .map((r: any) => ({ label: String(r.label), left: Number(r.home ?? 0), right: Number(r.away ?? 0) }))
                      : [
                          { label: 'Possession (%)', left: displayStats?.possession?.[0] ?? 0, right: displayStats?.possession?.[1] ?? 0 },
                          { label: 'Total shots', left: displayStats?.shots?.[0] ?? 0, right: displayStats?.shots?.[1] ?? 0 },
                          { label: 'Shots on target', left: displayStats?.onTarget?.[0] ?? 0, right: displayStats?.onTarget?.[1] ?? 0 },
                          { label: 'Dangerous attacks', left: displayStats?.dangerousAttacks?.[0] ?? 0, right: displayStats?.dangerousAttacks?.[1] ?? 0 },
                          { label: 'Corners', left: displayStats?.corners?.[0] ?? 0, right: displayStats?.corners?.[1] ?? 0 },
                          { label: 'Yellow cards', left: displayStats?.yellowCards?.[0] ?? 0, right: displayStats?.yellowCards?.[1] ?? 0 },
                          { label: 'Red cards', left: displayStats?.redCards?.[0] ?? 0, right: displayStats?.redCards?.[1] ?? 0 },
                        ];
                    const hasData = rows.some((r: any) => (r.left || 0) !== 0 || (r.right || 0) !== 0);
                    if (!hasData) return <p className="text-xs text-theme-secondary opacity-70">No match stats available yet for this fixture.</p>;
                    return rows.map((row: any) => {
                      const total = row.left + row.right;
                      const leftPct = total > 0 ? Math.round((row.left / total) * 100) : 50;
                      return (
                        <div key={row.label} className="flex flex-col gap-1.5">
                          <div className="flex items-center justify-between text-xs tabular">
                            <span className="font-bold text-theme-primary w-10">{row.left}</span>
                            <span className="text-theme-secondary opacity-75">{row.label}</span>
                            <span className="font-bold text-theme-primary w-10 text-right">{row.right}</span>
                          </div>
                          <div className="h-1.5 rounded-full bg-theme-secondary overflow-hidden flex">
                            <div className="h-full bg-emerald-500 transition-all duration-300" style={{ width: `${leftPct}%` }} />
                            <div className="h-full bg-rose-500/75 transition-all duration-300" style={{ width: `${100 - leftPct}%` }} />
                          </div>
                        </div>
                      );
                    });
                  })()}

                  <div className="pt-2 border-t border-theme flex flex-col gap-2">
                    <h3 className="text-xs font-semibold text-theme-secondary">
                      Full Markets Snapshot
                    </h3>
                    <div className="grid grid-cols-2 gap-2">
                      <OddsButton
                        label="Over 2.5"
                        quote={fixture.markets.over25}
                        format={oddsFormat}
                        compact
                        selected={isSelectionActive?.(fixture.id, 'O2.5')}
                        onClick={() =>
                          onToggleSelection
                            ? onToggleSelection(fixture, 'O2.5', 'Over 2.5 Goals', fixture.markets.over25.current ?? 0)
                            : onJumpToValue()
                        }
                      />
                      <OddsButton
                        label="Under 2.5"
                        quote={fixture.markets.under25}
                        format={oddsFormat}
                        compact
                        selected={isSelectionActive?.(fixture.id, 'U2.5')}
                        onClick={() =>
                          onToggleSelection
                            ? onToggleSelection(fixture, 'U2.5', 'Under 2.5 Goals', fixture.markets.under25.current ?? 0)
                            : onJumpToValue()
                        }
                      />
                      <OddsButton
                        label="BTTS Yes"
                        quote={fixture.markets.bttsYes}
                        format={oddsFormat}
                        compact
                        selected={isSelectionActive?.(fixture.id, 'BTTS Y')}
                        onClick={() =>
                          onToggleSelection
                            ? onToggleSelection(fixture, 'BTTS Y', 'BTTS Yes', fixture.markets.bttsYes.current ?? 0)
                            : onJumpToValue()
                        }
                      />
                      <OddsButton
                        label="BTTS No"
                        quote={fixture.markets.bttsNo}
                        format={oddsFormat}
                        compact
                        selected={isSelectionActive?.(fixture.id, 'BTTS N')}
                        onClick={() =>
                          onToggleSelection
                            ? onToggleSelection(fixture, 'BTTS N', 'BTTS No', fixture.markets.bttsNo.current ?? 0)
                            : onJumpToValue()
                        }
                      />
                    </div>
                  </div>

                  {/* Goals by 15' period from real match events */}
                  {(() => {
                    const goalEvents = displayEvents.filter((ev) => ev.type === 'goal');
                    const periodGoals = getPeriodGoals(goalEvents);
                    const maxVal = Math.max(
                      1,
                      ...periodGoals.map((p) => Math.max(p.home, p.away)),
                    );
                    return (
                      <div className="pt-2 border-t border-theme flex flex-col gap-2.5">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <h3 className="font-semibold text-theme-secondary">
                            Goals by Period
                          </h3>
                          <span className="text-[11px] text-theme-secondary opacity-80">
                            <span className="text-emerald-400 font-semibold">{fixture.home.code}</span>
                            {' · '}
                            <span className="text-rose-400 font-semibold">{fixture.away.code}</span>
                          </span>
                        </div>
                        {goalEvents.length === 0 ? (
                          <p className="text-xs text-theme-secondary opacity-70">
                            No goal-timing events reported for this fixture yet.
                          </p>
                        ) : (
                          <div className="grid grid-cols-6 gap-2 rounded-xl border border-theme bg-theme-secondary p-3 items-end">
                            {periodGoals.map((bucket) => {
                              const homeH = bucket.home > 0 ? Math.max(8, Math.round((bucket.home / maxVal) * 56)) : 0;
                              const awayH = bucket.away > 0 ? Math.max(8, Math.round((bucket.away / maxVal) * 56)) : 0;
                              return (
                                <div key={bucket.period} className="flex flex-col items-center gap-1.5">
                                  <div className="flex items-end gap-1 h-16">
                                    <div
                                      className="w-2.5 rounded-t bg-emerald-500 transition-all"
                                      style={{ height: `${homeH}px` }}
                                      title={`${fixture.home.name} ${bucket.period}: ${bucket.home}`}
                                    />
                                    <div
                                      className="w-2.5 rounded-t bg-rose-500/80 transition-all"
                                      style={{ height: `${awayH}px` }}
                                      title={`${fixture.away.name} ${bucket.period}: ${bucket.away}`}
                                    />
                                  </div>
                                  <span className="text-[11px] tabular font-semibold text-theme-secondary">
                                    {bucket.period}
                                  </span>
                                  <span className="text-[10px] tabular text-theme-secondary opacity-70">
                                    {bucket.home}/{bucket.away}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    );
                  })()}

                  <div className="pt-3 border-t border-theme flex flex-col gap-3">
                    <div className="flex items-baseline justify-between gap-2">
                      <h3 className="text-xs font-semibold text-theme-primary">
                        Calculated Model Fair Markets
                      </h3>
                      <span className="text-[11px] text-theme-secondary opacity-70">
                        Dixon-Coles (not bookie odds)
                      </span>
                    </div>
                    <ModelFairMarketsPanel
                      homeName={fixture.home.name}
                      awayName={fixture.away.name}
                      homeCode={fixture.home.code}
                      awayCode={fixture.away.code}
                      oddsFormat={oddsFormat}
                      modelMeta={fixture.modelMeta}
                      modelMarkets={fixture.modelMarkets}
                      compact
                    />
                    <div className="pt-3 border-t border-theme">
                      <EventMarketsBoard
                        league={fixture.league}
                        fixtureId={fixture.id}
                        homeName={fixture.home.name}
                        awayName={fixture.away.name}
                        oddsFormat={oddsFormat}
                        compact
                        isOutcomeSelected={(marketId, outcomeLabel) =>
                          Boolean(isSelectionActive?.(fixture.id, `ext:${marketId}:${outcomeLabel}`))
                        }
                        onSelectOutcome={(market, outcome) => {
                          if (onToggleSelection) {
                            onToggleSelection(
                              fixture,
                              `ext:${market.id}:${outcome.label}`,
                              `${formatEventMarketTitle(market)} · ${outcome.label}`,
                              outcome.odds,
                            );
                          }
                        }}
                      />
                    </div>
                  </div>
                </div>
              )}

              {tab === 'lineups' && (
                <TacticalLineupPitch fixture={{ ...fixture, lineups: (displayLineups || fixture.lineups) } as any} />
              )}

              {tab === 'h2h' && (
                isH2hEmpty(displayH2h) ? (
                  <div className="rounded-xl border border-theme bg-theme-secondary/60 p-6 text-center">
                    <p className="text-sm font-semibold text-theme-primary">
                      No recent head-to-head meetings returned by feed
                    </p>
                    <p className="text-xs text-theme-secondary opacity-70 mt-1">
                      Win/draw counters are hidden when the upstream feed has no recorded H2H meetings.
                    </p>
                  </div>
                ) : (
                <div className="flex flex-col gap-5">
                  <div className="grid grid-cols-3 gap-2.5 text-center">
                    <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                      <p className="text-xl font-bold tabular text-emerald-400">
                        {(displayH2h?.homeWins ?? 0)}
                      </p>
                      <p className="text-[11px] text-theme-secondary opacity-75 mt-0.5 truncate">
                        {fixture.home.name} wins
                      </p>
                    </div>
                    <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                      <p className="text-xl font-bold tabular text-theme-primary">
                        {(displayH2h?.draws ?? 0)}
                      </p>
                      <p className="text-[11px] text-theme-secondary opacity-75 mt-0.5">Draws</p>
                    </div>
                    <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                      <p className="text-xl font-bold tabular text-rose-400">
                        {(displayH2h?.awayWins ?? 0)}
                      </p>
                      <p className="text-[11px] text-theme-secondary opacity-75 mt-0.5 truncate">
                        {fixture.away.name} wins
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center justify-between text-xs text-theme-secondary border-y border-theme py-3">
                    <span>
                      Avg goals:{' '}
                      <strong className="tabular text-theme-primary">
                        {typeof displayH2h?.avgGoals === 'number' ? displayH2h.avgGoals.toFixed(1) : '—'}
                      </strong>
                    </span>
                    <span>
                      BTTS hit rate:{' '}
                      <strong className="tabular text-emerald-400">
                        {typeof displayH2h?.bttsPct === 'number' ? `${displayH2h.bttsPct}%` : '—'}
                      </strong>
                    </span>
                  </div>

                  <div className="flex flex-col">
                    <h3 className="text-xs font-semibold text-theme-secondary mb-1">
                      Recent Meetings
                    </h3>
                    {((displayH2h?.recent || []) as any[]).length === 0 ? (<p className="text-xs text-theme-secondary opacity-70">No recent meeting data available.</p>) : ((displayH2h?.recent || []) as any[]).map((m: any, idx: number) => (
                      <div
                        key={`${m.date}-${idx}`}
                        className="py-3 border-b border-theme last:border-b-0 flex items-center justify-between gap-3 text-xs sm:text-sm"
                      >
                        <div className="min-w-0">
                          <p className="font-semibold text-theme-primary truncate">
                            {m.home} vs {m.away}
                          </p>
                          <p className="text-xs text-theme-secondary opacity-70">
                            {m.competition} · {m.date}
                          </p>
                        </div>
                        <span className="tabular font-bold text-theme-primary shrink-0">
                          {m.score}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
                )
              )}
            </div>
          </motion.aside>
        </motion.div>
      )}
    </AnimatePresence>
  );
};
