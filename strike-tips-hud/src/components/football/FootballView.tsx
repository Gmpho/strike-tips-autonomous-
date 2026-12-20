import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  BarChart2,
  Bell,
  Bookmark,
  ChevronDown,
  ChevronUp,
  Lock,
  RotateCcw,
  Search,
  Trash2,
  Unlock,
} from 'lucide-react';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from '../../lib/local-prefs';
import {
  BetSlipWidget,
  type BetSlipLeg,
  type ResolvedBetSlipLeg,
} from './BetSlipWidget';
import { ClubBadge } from './ClubBadge';
import { LiveScoreTicker } from './LiveScoreTicker';
import { MatchCenterDrawer } from './MatchCenterDrawer';
import { OddsButton } from './OddsButton';
import {
  DEFAULT_ALERT_RULES,
  INITIAL_FIXTURES,
  LEAGUES,
  SAMPLE_RESULTS,
  advanceLiveFixtures,
  formatOdds,
  type AlertRuleConfig,
  type CoreLeague,
  type FootballMarketKey,
  type GoalAlert,
  type LeagueCode,
  type OddsFormat,
  type OddsQuote,
  type SampleFixture,
} from './sampleData';

function getQuoteByMarket(fixture: SampleFixture, key: FootballMarketKey): OddsQuote {
  switch (key) {
    case '1':
      return fixture.markets.home;
    case 'X':
      return fixture.markets.draw;
    case '2':
      return fixture.markets.away;
    case 'O2.5':
      return fixture.markets.over25;
    case 'U2.5':
      return fixture.markets.under25;
    case 'BTTS Y':
      return fixture.markets.bttsYes;
    case 'BTTS N':
      return fixture.markets.bttsNo;
  }
}

type FootballTab = 'today' | 'value' | 'alerts';

const LEAGUE_OPTIONS: Array<{ code: LeagueCode; label: string }> = [
  { code: 'ALL', label: 'All' },
  { code: 'PSL', label: 'PSL' },
  { code: 'EPL', label: 'EPL' },
  { code: 'UCL', label: 'UCL' },
  { code: 'LA_LIGA', label: 'La Liga' },
];

const TAB_OPTIONS: Array<{ id: FootballTab; label: string }> = [
  { id: 'today', label: 'Today' },
  { id: 'value', label: 'Value' },
  { id: 'alerts', label: 'Alerts' },
];

const LIVE_TICK_MS = 3500;
const GOAL_ALERT_TTL_MS = 8000;

type ResultOutcomeFilter = 'ALL' | 'H' | 'D' | 'A';

interface FootballSystemFilters {
  btts: boolean;
  over25: boolean;
  over35: boolean;
  cleanSheet: boolean;
  outcome: ResultOutcomeFilter;
}

interface FootballSystemPreset {
  id: string;
  name: string;
  filters: FootballSystemFilters;
  builtIn?: boolean;
}

interface StoredSlipState {
  legs: BetSlipLeg[];
  stake: number;
}

const DEFAULT_SYSTEM_FILTERS: FootballSystemFilters = {
  btts: false,
  over25: false,
  over35: false,
  cleanSheet: false,
  outcome: 'ALL',
};

const BUILT_IN_PRESETS: FootballSystemPreset[] = [
  {
    id: 'builtin-btts-o25',
    name: 'BTTS + O2.5',
    filters: { btts: true, over25: true, over35: false, cleanSheet: false, outcome: 'ALL' },
    builtIn: true,
  },
  {
    id: 'builtin-home-wins',
    name: 'Home Wins',
    filters: { btts: false, over25: false, over35: false, cleanSheet: false, outcome: 'H' },
    builtIn: true,
  },
  {
    id: 'builtin-clean-sheets',
    name: 'Clean Sheets',
    filters: { btts: false, over25: false, over35: false, cleanSheet: true, outcome: 'ALL' },
    builtIn: true,
  },
];

function parseResultScore(score: string): [number, number] | null {
  const m = /(\d+)\s*[–-]\s*(\d+)/.exec(score);
  if (!m) return null;
  return [Number(m[1]), Number(m[2])];
}

function sameSystemFilters(a: FootballSystemFilters, b: FootballSystemFilters): boolean {
  return (
    a.btts === b.btts &&
    a.over25 === b.over25 &&
    a.over35 === b.over35 &&
    a.cleanSheet === b.cleanSheet &&
    a.outcome === b.outcome
  );
}

interface FootballViewProps {
  onOpenStats?: () => void;
}

export const FootballView: React.FC<FootballViewProps> = ({ onOpenStats }) => {
  const [fixtures, setFixtures] = useState<SampleFixture[]>(INITIAL_FIXTURES);
  const [isLivePlaying, setIsLivePlaying] = useState(true);
  const [goalAlert, setGoalAlert] = useState<GoalAlert | null>(null);
  const [selectedFixtureId, setSelectedFixtureId] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<FootballTab>('today');
  const [leagueFilter, setLeagueFilter] = useState<LeagueCode>('ALL');
  const [query, setQuery] = useState('');
  const [oddsFormat, setOddsFormat] = useState<OddsFormat>('decimal');
  const [previewPro, setPreviewPro] = useState(false);
  const [expandedResultId, setExpandedResultId] = useState<string | null>(SAMPLE_RESULTS[0].id);
  const [rules, setRules] = useState<AlertRuleConfig[]>(DEFAULT_ALERT_RULES);

  // Floating accumulator bet slip state (persisted locally via localStorage)
  const [slipLegs, setSlipLegs] = useState<BetSlipLeg[]>(() => {
    const saved = loadLocalJson<StoredSlipState | null>(STORAGE_KEYS.BET_SLIP, null);
    return Array.isArray(saved?.legs) ? saved.legs : [];
  });
  const [slipStake, setSlipStake] = useState<number>(() => {
    const saved = loadLocalJson<StoredSlipState | null>(STORAGE_KEYS.BET_SLIP, null);
    return typeof saved?.stake === 'number' && saved.stake > 0 ? saved.stake : 100;
  });
  const [isSlipOpen, setIsSlipOpen] = useState<boolean>(false);

  // Saveable Football System Filters & Presets (persisted locally via localStorage)
  const [systemFilters, setSystemFilters] = useState<FootballSystemFilters>(DEFAULT_SYSTEM_FILTERS);
  const [customPresets, setCustomPresets] = useState<FootballSystemPreset[]>(() => {
    const saved = loadLocalJson<FootballSystemPreset[]>(STORAGE_KEYS.FOOTBALL_PRESETS, []);
    return Array.isArray(saved) ? saved.filter((p) => p && typeof p.name === 'string') : [];
  });
  const [newPresetName, setNewPresetName] = useState('');
  const [showPresetForm, setShowPresetForm] = useState(false);

  useEffect(() => {
    saveLocalJson<StoredSlipState>(STORAGE_KEYS.BET_SLIP, { legs: slipLegs, stake: slipStake });
  }, [slipLegs, slipStake]);

  useEffect(() => {
    saveLocalJson(STORAGE_KEYS.FOOTBALL_PRESETS, customPresets);
  }, [customPresets]);

  const tickRef = useRef(0);
  const fixturesRef = useRef<SampleFixture[]>(fixtures);
  fixturesRef.current = fixtures;

  // Auto-simulate live match minutes, momentum swings, odds arrows, and goal alerts
  useEffect(() => {
    if (!isLivePlaying) return;
    const timer = window.setInterval(() => {
      tickRef.current += 1;
      const { nextFixtures, goalAlert: nextAlert } = advanceLiveFixtures(
        fixturesRef.current,
        tickRef.current,
        Date.now(),
      );
      setFixtures(nextFixtures);
      if (nextAlert) {
        setGoalAlert(nextAlert);
      }
    }, LIVE_TICK_MS);
    return () => window.clearInterval(timer);
  }, [isLivePlaying]);

  // Auto-dismiss goal alert banner after a short window
  useEffect(() => {
    if (!goalAlert) return;
    const timer = window.setTimeout(() => {
      setGoalAlert((current) => (current?.id === goalAlert.id ? null : current));
    }, GOAL_ALERT_TTL_MS);
    return () => window.clearTimeout(timer);
  }, [goalAlert]);

  const normalizedQuery = query.trim().toLowerCase();

  const filteredFixtures = useMemo(() => {
    return fixtures.filter((f) => {
      if (leagueFilter !== 'ALL' && f.league !== leagueFilter) return false;
      if (!normalizedQuery) return true;
      return (
        f.home.name.toLowerCase().includes(normalizedQuery) ||
        f.away.name.toLowerCase().includes(normalizedQuery) ||
        f.leagueLabel.toLowerCase().includes(normalizedQuery)
      );
    });
  }, [fixtures, leagueFilter, normalizedQuery]);

  const leagueSearchResults = useMemo(() => {
    return SAMPLE_RESULTS.filter((r) => {
      if (leagueFilter !== 'ALL' && r.league !== leagueFilter) return false;
      if (!normalizedQuery) return true;
      return (
        r.home.name.toLowerCase().includes(normalizedQuery) ||
        r.away.name.toLowerCase().includes(normalizedQuery) ||
        r.leagueLabel.toLowerCase().includes(normalizedQuery)
      );
    });
  }, [leagueFilter, normalizedQuery]);

  const filteredResults = useMemo(() => {
    return leagueSearchResults.filter((r) => {
      const parsed = parseResultScore(r.score);
      if (!parsed) return true;
      const [h, a] = parsed;
      const total = h + a;
      if (systemFilters.btts && !(h > 0 && a > 0)) return false;
      if (systemFilters.over25 && total <= 2) return false;
      if (systemFilters.over35 && total <= 3) return false;
      if (systemFilters.cleanSheet && !(h === 0 || a === 0)) return false;
      if (systemFilters.outcome === 'H' && h <= a) return false;
      if (systemFilters.outcome === 'D' && h !== a) return false;
      if (systemFilters.outcome === 'A' && a <= h) return false;
      return true;
    });
  }, [leagueSearchResults, systemFilters]);

  const resultRollup = useMemo(() => {
    const count = filteredResults.length;
    if (count === 0) {
      return {
        count: 0,
        bttsPct: 0,
        over25Pct: 0,
        avgGoals: 0,
        homePct: 0,
        drawPct: 0,
        awayPct: 0,
      };
    }
    let btts = 0;
    let over25 = 0;
    let goals = 0;
    let home = 0;
    let draw = 0;
    let away = 0;
    for (const r of filteredResults) {
      const parsed = parseResultScore(r.score);
      if (!parsed) continue;
      const [h, a] = parsed;
      goals += h + a;
      if (h > 0 && a > 0) btts += 1;
      if (h + a > 2) over25 += 1;
      if (h > a) home += 1;
      else if (h === a) draw += 1;
      else away += 1;
    }
    return {
      count,
      bttsPct: Math.round((btts / count) * 100),
      over25Pct: Math.round((over25 / count) * 100),
      avgGoals: goals / count,
      homePct: Math.round((home / count) * 100),
      drawPct: Math.round((draw / count) * 100),
      awayPct: Math.round((away / count) * 100),
    };
  }, [filteredResults]);

  const hasActiveSystemFilter = !sameSystemFilters(systemFilters, DEFAULT_SYSTEM_FILTERS);
  const allPresets = useMemo(() => [...BUILT_IN_PRESETS, ...customPresets], [customPresets]);

  const saveCurrentPreset = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newPresetName.trim();
    if (!trimmed) return;
    setCustomPresets((prev) => [
      ...prev,
      {
        id: `custom-${Date.now()}`,
        name: trimmed.slice(0, 28),
        filters: { ...systemFilters },
      },
    ]);
    setNewPresetName('');
    setShowPresetForm(false);
  };

  const deleteCustomPreset = (id: string) => {
    setCustomPresets((prev) => prev.filter((p) => p.id !== id));
  };

  const topEdge = useMemo(() => {
    const pool = filteredFixtures.length ? filteredFixtures : fixtures;
    return [...pool].sort((a, b) => b.bestEdgePct - a.bestEdgePct)[0];
  }, [filteredFixtures, fixtures]);

  const topEdgeLeague = LEAGUES[topEdge.league];

  const selectedFixture = useMemo(() => {
    if (!selectedFixtureId) return null;
    return fixtures.find((f) => f.id === selectedFixtureId) ?? null;
  }, [fixtures, selectedFixtureId]);

  const triggeredAlerts = useMemo(() => {
    const hits: Array<{ rule: AlertRuleConfig; fixture: SampleFixture; reason: string }> = [];
    for (const rule of rules) {
      if (!rule.enabled) continue;
      for (const fixture of fixtures) {
        if (rule.league !== 'ALL' && fixture.league !== rule.league) continue;
        const totalSot = fixture.stats.onTarget[0] + fixture.stats.onTarget[1];
        if (rule.requireTiedLate) {
          const tied = fixture.score.home === fixture.score.away;
          if (!fixture.isLive || !tied || fixture.minute < 70) continue;
          if (totalSot < (rule.minSot ?? 0)) continue;
          hits.push({
            rule,
            fixture,
            reason: `${fixture.minute}' tied ${fixture.score.home}–${fixture.score.away} · ${totalSot} SOT`,
          });
          continue;
        }
        if (fixture.bestEdgePct >= rule.minEdgePct) {
          hits.push({
            rule,
            fixture,
            reason: `${fixture.bestMarket} edge +${fixture.bestEdgePct.toFixed(1)}% · Fair ${formatOdds(fixture.bestFairOdds, oddsFormat)} vs ${formatOdds(fixture.bestBookOdds, oddsFormat)}`,
          });
        }
      }
    }
    return hits;
  }, [fixtures, rules, oddsFormat]);

  const toggleRule = (id: string) => {
    setRules((prev) => prev.map((r) => (r.id === id ? { ...r, enabled: !r.enabled } : r)));
  };

  const resetFilters = () => {
    setQuery('');
    setLeagueFilter('ALL');
    setSystemFilters(DEFAULT_SYSTEM_FILTERS);
  };

  const isSelectionActive = (fixtureId: string, marketKey: FootballMarketKey) =>
    slipLegs.some((leg) => leg.fixtureId === fixtureId && leg.marketKey === marketKey);

  const toggleSlipSelection = (
    fixture: SampleFixture,
    marketKey: FootballMarketKey,
    marketLabel: string,
    odds: number,
  ) => {
    setSlipLegs((prev) => {
      const existsSame = prev.some(
        (leg) => leg.fixtureId === fixture.id && leg.marketKey === marketKey,
      );
      if (existsSame) {
        return prev.filter((leg) => leg.fixtureId !== fixture.id);
      }
      const next = prev.filter((leg) => leg.fixtureId !== fixture.id);
      // Pop slip open once when adding the very first leg on desktop
      if (prev.length === 0 && typeof window !== 'undefined' && window.innerWidth >= 1024) {
        setIsSlipOpen(true);
      }
      return [...next, { fixtureId: fixture.id, marketKey, marketLabel, oddsAtAdd: odds }];
    });
  };

  const resolvedSlipLegs = useMemo<ResolvedBetSlipLeg[]>(() => {
    return slipLegs.map((leg) => {
      const fixture = fixtures.find((f) => f.id === leg.fixtureId) ?? null;
      if (!fixture) {
        return { ...leg, fixture: null, liveOdds: leg.oddsAtAdd, direction: 'flat' };
      }
      const liveQuote = getQuoteByMarket(fixture, leg.marketKey);
      return {
        ...leg,
        fixture,
        liveOdds: liveQuote.current,
        direction: liveQuote.direction,
      };
    });
  }, [slipLegs, fixtures]);

  return (
    <div className="flex flex-col gap-5 w-full pb-24">
      {/* Compact Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-theme-primary text-balance">
            Football
          </h1>
          <p className="text-xs sm:text-sm text-theme-secondary opacity-75 mt-1">
            Paid beta preview · Sample data until API mounts · Dixon-Coles edge model
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0 flex-wrap">
          {onOpenStats && (
            <button
              type="button"
              onClick={onOpenStats}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg border border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap shrink-0"
            >
              <BarChart2 className="w-3.5 h-3.5 text-emerald-400" />
              <span>Enhanced Stats</span>
            </button>
          )}

          <div
            className="flex items-center p-1 rounded-lg bg-theme-secondary border border-theme"
            role="group"
            aria-label="Odds format"
          >
            <button
              type="button"
              onClick={() => setOddsFormat('decimal')}
              className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                oddsFormat === 'decimal'
                  ? 'bg-emerald-600 text-white'
                  : 'text-theme-secondary hover:text-theme-primary'
              }`}
            >
              Decimal
            </button>
            <button
              type="button"
              onClick={() => setOddsFormat('fractional')}
              className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                oddsFormat === 'fractional'
                  ? 'bg-emerald-600 text-white'
                  : 'text-theme-secondary hover:text-theme-primary'
              }`}
            >
              Fractional
            </button>
          </div>

          <button
            type="button"
            onClick={() => setPreviewPro((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg border transition-colors whitespace-nowrap shrink-0 ${
              previewPro
                ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-400'
                : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'
            }`}
          >
            {previewPro ? <Unlock className="w-3.5 h-3.5" /> : <Lock className="w-3.5 h-3.5" />}
            {previewPro ? 'Pro view' : 'Free view'}
          </button>
        </div>
      </div>

      {/* Live Score Ticker + Goal Alerts + Play/Pause */}
      <LiveScoreTicker
        fixtures={fixtures}
        isPlaying={isLivePlaying}
        onTogglePlay={() => setIsLivePlaying((p) => !p)}
        onSelectFixture={(id) => setSelectedFixtureId(id)}
        goalAlert={goalAlert}
        onDismissAlert={() => setGoalAlert(null)}
      />

      {/* Unified Search & League Filters with Real Badges */}
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-theme-secondary opacity-60 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search league or club..."
            aria-label="Search football leagues or clubs"
            className="w-full h-11 pl-10 pr-4 rounded-xl bg-theme-panel border border-theme text-sm text-theme-primary placeholder:text-theme-secondary placeholder:opacity-50 focus:outline-none focus:border-emerald-500/60"
          />
        </div>

        <div className="flex items-center gap-1 p-1 rounded-xl bg-theme-panel border border-theme overflow-x-auto custom-scrollbar">
          {LEAGUE_OPTIONS.map((opt) => {
            const leagueMeta = opt.code === 'ALL' ? null : LEAGUES[opt.code as CoreLeague];
            return (
              <button
                key={opt.code}
                type="button"
                onClick={() => setLeagueFilter(opt.code)}
                className={`inline-flex items-center gap-1.5 px-3 py-2 min-h-[38px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
                  leagueFilter === opt.code
                    ? 'bg-theme-secondary text-theme-primary border border-emerald-500/40'
                    : 'text-theme-secondary opacity-75 hover:opacity-100 border border-transparent'
                }`}
              >
                {leagueMeta && (
                  <ClubBadge
                    name={leagueMeta.label}
                    code={leagueMeta.shortLabel}
                    primaryColor={leagueMeta.primaryColor}
                    accentColor={leagueMeta.accentColor}
                    logoUrl={leagueMeta.logoUrl}
                    size="xs"
                    variant="league"
                  />
                )}
                <span>{opt.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Focal Anchor: Best Edge Today */}
      <section className="rounded-2xl border border-theme bg-theme-panel p-4 sm:p-6">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-xs text-emerald-400 font-semibold">
              <ClubBadge
                name={topEdgeLeague.label}
                code={topEdgeLeague.shortLabel}
                primaryColor={topEdgeLeague.primaryColor}
                accentColor={topEdgeLeague.accentColor}
                logoUrl={topEdgeLeague.logoUrl}
                size="xs"
                variant="league"
              />
              <span className="truncate">
                Best Edge Today · {topEdge.leagueLabel} ·{' '}
                {topEdge.isLive ? `Live ${topEdge.countdown}` : topEdge.kickoff}
              </span>
            </div>
            <div className="flex items-center gap-2.5 mt-2 flex-wrap">
              <span className="inline-flex items-center gap-2 text-lg sm:text-2xl font-bold text-theme-primary">
                <ClubBadge
                  name={topEdge.home.name}
                  code={topEdge.home.code}
                  primaryColor={topEdge.home.primaryColor}
                  accentColor={topEdge.home.accentColor}
                  logoUrl={topEdge.home.logoUrl}
                  size="md"
                />
                <span>{topEdge.home.name}</span>
              </span>
              <span className="text-sm sm:text-base tabular font-bold text-theme-secondary opacity-70">
                {topEdge.isLive ? `${topEdge.score.home}–${topEdge.score.away}` : 'vs'}
              </span>
              <span className="inline-flex items-center gap-2 text-lg sm:text-2xl font-bold text-theme-primary">
                <span>{topEdge.away.name}</span>
                <ClubBadge
                  name={topEdge.away.name}
                  code={topEdge.away.code}
                  primaryColor={topEdge.away.primaryColor}
                  accentColor={topEdge.away.accentColor}
                  logoUrl={topEdge.away.logoUrl}
                  size="md"
                />
              </span>
            </div>
            <p className="text-xs sm:text-sm text-theme-secondary opacity-80 mt-2">
              Market {topEdge.bestMarket} · {topEdge.bookmaker} price{' '}
              <span className="tabular font-semibold text-theme-primary">
                {formatOdds(topEdge.bestBookOdds, oddsFormat)}
              </span>{' '}
              vs fair{' '}
              <span className="tabular font-semibold text-theme-primary">
                {formatOdds(topEdge.bestFairOdds, oddsFormat)}
              </span>
            </p>
          </div>

          <div className="flex items-center gap-4 shrink-0 flex-wrap">
            <div>
              <p className="text-xs text-theme-secondary opacity-65">Edge</p>
              <p className="text-xl font-bold tabular text-emerald-400">
                +{topEdge.bestEdgePct.toFixed(1)}%
              </p>
            </div>
            <div>
              <p className="text-xs text-theme-secondary opacity-65">Half-Kelly</p>
              <p className="text-xl font-bold tabular text-theme-primary">
                {topEdge.kellyPct.toFixed(1)}%
              </p>
            </div>
            <button
              type="button"
              onClick={() => setSelectedFixtureId(topEdge.id)}
              className="px-3.5 py-2.5 min-h-[44px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 text-theme-primary text-xs font-semibold transition-colors whitespace-nowrap shrink-0 inline-flex items-center gap-1.5"
            >
              <Activity className="w-3.5 h-3.5 text-emerald-400" />
              Match Center
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('value')}
              className="px-4 py-2.5 min-h-[44px] rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition-colors whitespace-nowrap shrink-0"
            >
              Open Value Board
            </button>
          </div>
        </div>
      </section>

      {/* 3 Focused Tabs */}
      <nav
        aria-label="Football sections"
        className="flex items-center gap-1 border-b border-theme overflow-x-auto custom-scrollbar"
      >
        {TAB_OPTIONS.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`px-4 py-3 text-sm font-semibold border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                active
                  ? 'border-emerald-500 text-theme-primary'
                  : 'border-transparent text-theme-secondary opacity-70 hover:opacity-100'
              }`}
            >
              {tab.label}
              {tab.id === 'value' && !previewPro ? ' (Pro)' : ''}
            </button>
          );
        })}
      </nav>

      {/* TAB 1: Today (Live & Upcoming EPL / UCL / PSL / La Liga + System Presets + KPI Rollups) */}
      {activeTab === 'today' && (
        <div className="flex flex-col gap-5">
          {/* Saveable Football System Filter Bar & Dynamic KPI Rollups */}
          <section className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3">
            <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-theme-secondary mr-1">
                  <Bookmark className="w-3.5 h-3.5 text-emerald-400" />
                  Systems:
                </span>
                {allPresets.map((preset) => {
                  const active = sameSystemFilters(systemFilters, preset.filters);
                  return (
                    <span key={preset.id} className="inline-flex items-center">
                      <button
                        type="button"
                        onClick={() =>
                          setSystemFilters(
                            active ? DEFAULT_SYSTEM_FILTERS : { ...preset.filters },
                          )
                        }
                        className={`px-2.5 py-1.5 text-xs font-semibold border transition-colors whitespace-nowrap ${
                          preset.builtIn ? 'rounded-lg' : 'rounded-l-lg'
                        } ${
                          active
                            ? 'bg-emerald-600 border-emerald-500 text-white'
                            : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'
                        }`}
                      >
                        {preset.name}
                      </button>
                      {!preset.builtIn && (
                        <button
                          type="button"
                          onClick={() => deleteCustomPreset(preset.id)}
                          aria-label={`Delete preset ${preset.name}`}
                          className="px-1.5 py-1.5 text-xs border border-l-0 border-theme rounded-r-lg bg-theme-secondary text-theme-secondary hover:text-rose-400 transition-colors"
                        >
                          <Trash2 className="w-3 h-3" />
                        </button>
                      )}
                    </span>
                  );
                })}
                <button
                  type="button"
                  onClick={() => setShowPresetForm((v) => !v)}
                  className="px-2.5 py-1.5 rounded-lg border border-dashed border-theme text-xs font-semibold text-emerald-400 hover:bg-theme-secondary transition-colors whitespace-nowrap"
                >
                  {showPresetForm ? 'Cancel' : '+ Save Preset'}
                </button>
                {hasActiveSystemFilter && (
                  <button
                    type="button"
                    onClick={() => setSystemFilters(DEFAULT_SYSTEM_FILTERS)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-theme-secondary hover:text-theme-primary transition-colors"
                  >
                    <RotateCcw className="w-3 h-3" />
                    Reset
                  </button>
                )}
              </div>

              {showPresetForm && (
                <form onSubmit={saveCurrentPreset} className="flex items-center gap-2">
                  <input
                    type="text"
                    value={newPresetName}
                    onChange={(e) => setNewPresetName(e.target.value)}
                    placeholder="Preset name (e.g. High Goals)"
                    maxLength={28}
                    className="h-8 px-2.5 rounded-lg bg-theme-secondary border border-theme text-xs text-theme-primary placeholder:text-theme-secondary placeholder:opacity-50 focus:outline-none focus:border-emerald-500/60"
                  />
                  <button
                    type="submit"
                    disabled={!newPresetName.trim()}
                    className="h-8 px-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-semibold transition-colors whitespace-nowrap"
                  >
                    Save
                  </button>
                </form>
              )}
            </div>

            {/* Toggleable Market & Outcome Filter Chips */}
            <div className="flex items-center gap-1.5 flex-wrap">
              {(
                [
                  { key: 'btts', label: 'BTTS' },
                  { key: 'over25', label: 'Over 2.5' },
                  { key: 'over35', label: 'Over 3.5' },
                  { key: 'cleanSheet', label: 'Clean Sheet' },
                ] as const
              ).map((chip) => {
                const active = systemFilters[chip.key];
                return (
                  <button
                    key={chip.key}
                    type="button"
                    onClick={() =>
                      setSystemFilters((prev) => ({ ...prev, [chip.key]: !prev[chip.key] }))
                    }
                    aria-pressed={active}
                    className={`px-2.5 py-1 rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap ${
                      active
                        ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-400'
                        : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'
                    }`}
                  >
                    {chip.label}
                  </button>
                );
              })}

              <div className="inline-flex items-center p-0.5 rounded-lg bg-theme-secondary border border-theme ml-1">
                {(
                  [
                    { id: 'ALL', label: 'All' },
                    { id: 'H', label: 'H' },
                    { id: 'D', label: 'D' },
                    { id: 'A', label: 'A' },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setSystemFilters((prev) => ({ ...prev, outcome: opt.id }))}
                    className={`px-2 py-0.5 text-xs font-semibold rounded-md transition-colors ${
                      systemFilters.outcome === opt.id
                        ? 'bg-emerald-600 text-white'
                        : 'text-theme-secondary hover:text-theme-primary'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Dynamic KPI Rollups reconciling live against filteredResults */}
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 pt-2 border-t border-theme">
              <div className="rounded-xl bg-theme-secondary border border-theme px-3 py-2">
                <p className="text-[11px] text-theme-secondary opacity-75">Results sample</p>
                <p className="text-base font-bold tabular text-theme-primary">
                  {resultRollup.count}/{leagueSearchResults.length}
                </p>
              </div>
              <div className="rounded-xl bg-theme-secondary border border-theme px-3 py-2">
                <p className="text-[11px] text-theme-secondary opacity-75">BTTS %</p>
                <p className="text-base font-bold tabular text-emerald-400">
                  {resultRollup.count > 0 ? `${resultRollup.bttsPct}%` : '—'}
                </p>
              </div>
              <div className="rounded-xl bg-theme-secondary border border-theme px-3 py-2">
                <p className="text-[11px] text-theme-secondary opacity-75">Over 2.5 %</p>
                <p className="text-base font-bold tabular text-emerald-400">
                  {resultRollup.count > 0 ? `${resultRollup.over25Pct}%` : '—'}
                </p>
              </div>
              <div className="rounded-xl bg-theme-secondary border border-theme px-3 py-2">
                <p className="text-[11px] text-theme-secondary opacity-75">Avg Goals</p>
                <p className="text-base font-bold tabular text-theme-primary">
                  {resultRollup.count > 0 ? resultRollup.avgGoals.toFixed(2) : '—'}
                </p>
              </div>
              <div className="col-span-2 sm:col-span-1 rounded-xl bg-theme-secondary border border-theme px-3 py-2">
                <p className="text-[11px] text-theme-secondary opacity-75">H / D / A</p>
                <p className="text-sm font-bold tabular text-theme-primary">
                  {resultRollup.count > 0
                    ? `${resultRollup.homePct}/${resultRollup.drawPct}/${resultRollup.awayPct}%`
                    : '—'}
                </p>
              </div>
            </div>
          </section>

          <div className="grid grid-cols-1 xl:grid-cols-5 gap-5">
            <section className="xl:col-span-3 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-theme-secondary">
                  Upcoming & Live Fixtures · {filteredFixtures.length} matches
              </h2>
              <span className="text-xs text-theme-secondary opacity-65">
                1X2 · O/U 2.5 · BTTS
              </span>
            </div>

            {filteredFixtures.length === 0 ? (
              <div className="rounded-2xl border border-theme bg-theme-panel p-8 flex flex-col items-center gap-3 text-center">
                <p className="text-sm text-theme-secondary opacity-80">
                  No fixtures match your filter.
                </p>
                <button
                  type="button"
                  onClick={resetFilters}
                  className="px-4 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary hover:border-emerald-500/40 transition-colors"
                >
                  Reset filters
                </button>
              </div>
            ) : (
              filteredFixtures.map((fixture) => {
                const locked = !previewPro && !fixture.isFreePick;
                const leagueMeta = LEAGUES[fixture.league];
                const homeIsValue = fixture.fairOdds.home < fixture.markets.home.current;
                const totalSot = fixture.stats.onTarget[0] + fixture.stats.onTarget[1];

                return (
                  <article
                    key={fixture.id}
                    className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3"
                  >
                    {/* League & Time Header */}
                    <div className="flex items-center justify-between gap-2 text-xs text-theme-secondary opacity-85">
                      <span className="inline-flex items-center gap-2 min-w-0">
                        <ClubBadge
                          name={leagueMeta.label}
                          code={leagueMeta.shortLabel}
                          primaryColor={leagueMeta.primaryColor}
                          accentColor={leagueMeta.accentColor}
                          logoUrl={leagueMeta.logoUrl}
                          size="xs"
                          variant="league"
                        />
                        <span className="truncate">
                          {fixture.leagueLabel} · {fixture.bookmaker}
                        </span>
                      </span>
                      <span
                        className={`tabular shrink-0 font-semibold ${
                          fixture.isLive ? 'text-emerald-400' : 'text-theme-primary'
                        }`}
                      >
                        {fixture.isLive
                          ? `Live ${fixture.countdown} · ${fixture.score.home}–${fixture.score.away}`
                          : `${fixture.kickoff} · ${fixture.countdown}`}
                      </span>
                    </div>

                    {/* Teams Row with Club Badges */}
                    <div className="flex items-center justify-between gap-3">
                      <button
                        type="button"
                        onClick={() => setSelectedFixtureId(fixture.id)}
                        className="flex items-center gap-2 min-w-0 text-left group flex-wrap"
                      >
                        <span className="inline-flex items-center gap-1.5 text-base font-bold text-theme-primary group-hover:text-emerald-400 transition-colors">
                          <ClubBadge
                            name={fixture.home.name}
                            code={fixture.home.code}
                            primaryColor={fixture.home.primaryColor}
                            accentColor={fixture.home.accentColor}
                            logoUrl={fixture.home.logoUrl}
                            size="sm"
                          />
                          <span>{fixture.home.name}</span>
                        </span>
                        <span className="text-xs opacity-50 font-normal text-theme-secondary">
                          {fixture.isLive ? `${fixture.score.home}–${fixture.score.away}` : 'vs'}
                        </span>
                        <span className="inline-flex items-center gap-1.5 text-base font-bold text-theme-primary group-hover:text-emerald-400 transition-colors">
                          <ClubBadge
                            name={fixture.away.name}
                            code={fixture.away.code}
                            primaryColor={fixture.away.primaryColor}
                            accentColor={fixture.away.accentColor}
                            logoUrl={fixture.away.logoUrl}
                            size="sm"
                          />
                          <span>{fixture.away.name}</span>
                        </span>
                      </button>

                      {fixture.bestEdgePct >= 5 && (
                        <span
                          className={`text-xs font-semibold tabular shrink-0 ${
                            locked ? 'text-theme-secondary opacity-65' : 'text-emerald-400'
                          }`}
                        >
                          {locked
                            ? 'Pro edge'
                            : `${fixture.bestMarket} +${fixture.bestEdgePct.toFixed(1)}%`}
                        </span>
                      )}
                    </div>

                    {/* 1X2 Market Row with Animated Arrows & Bet Slip Selection */}
                    <div className="grid grid-cols-3 gap-2">
                      <OddsButton
                        label="1"
                        quote={fixture.markets.home}
                        format={oddsFormat}
                        highlightEdge={homeIsValue && !locked}
                        selected={isSelectionActive(fixture.id, '1')}
                        onClick={() =>
                          toggleSlipSelection(
                            fixture,
                            '1',
                            `Home (${fixture.home.name})`,
                            fixture.markets.home.current,
                          )
                        }
                      />
                      <OddsButton
                        label="X"
                        quote={fixture.markets.draw}
                        format={oddsFormat}
                        selected={isSelectionActive(fixture.id, 'X')}
                        onClick={() =>
                          toggleSlipSelection(fixture, 'X', 'Draw (X)', fixture.markets.draw.current)
                        }
                      />
                      <OddsButton
                        label="2"
                        quote={fixture.markets.away}
                        format={oddsFormat}
                        selected={isSelectionActive(fixture.id, '2')}
                        onClick={() =>
                          toggleSlipSelection(
                            fixture,
                            '2',
                            `Away (${fixture.away.name})`,
                            fixture.markets.away.current,
                          )
                        }
                      />
                    </div>

                    {/* Full Secondary Markets: Over/Under 2.5 & BTTS */}
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                      <OddsButton
                        label="O2.5"
                        quote={fixture.markets.over25}
                        format={oddsFormat}
                        highlightEdge={!locked && fixture.bestMarket === 'O2.5'}
                        compact
                        selected={isSelectionActive(fixture.id, 'O2.5')}
                        onClick={() =>
                          toggleSlipSelection(
                            fixture,
                            'O2.5',
                            'Over 2.5 Goals',
                            fixture.markets.over25.current,
                          )
                        }
                      />
                      <OddsButton
                        label="U2.5"
                        quote={fixture.markets.under25}
                        format={oddsFormat}
                        highlightEdge={!locked && fixture.bestMarket === 'U2.5'}
                        compact
                        selected={isSelectionActive(fixture.id, 'U2.5')}
                        onClick={() =>
                          toggleSlipSelection(
                            fixture,
                            'U2.5',
                            'Under 2.5 Goals',
                            fixture.markets.under25.current,
                          )
                        }
                      />
                      <OddsButton
                        label="BTTS Y"
                        quote={fixture.markets.bttsYes}
                        format={oddsFormat}
                        highlightEdge={!locked && fixture.bestMarket === 'BTTS Y'}
                        compact
                        selected={isSelectionActive(fixture.id, 'BTTS Y')}
                        onClick={() =>
                          toggleSlipSelection(
                            fixture,
                            'BTTS Y',
                            'BTTS Yes',
                            fixture.markets.bttsYes.current,
                          )
                        }
                      />
                      <OddsButton
                        label="BTTS N"
                        quote={fixture.markets.bttsNo}
                        format={oddsFormat}
                        highlightEdge={!locked && fixture.bestMarket === 'BTTS N'}
                        compact
                        selected={isSelectionActive(fixture.id, 'BTTS N')}
                        onClick={() =>
                          toggleSlipSelection(
                            fixture,
                            'BTTS N',
                            'BTTS No',
                            fixture.markets.bttsNo.current,
                          )
                        }
                      />
                    </div>

                    {/* Compact Live Summary & Match Center Trigger */}
                    <div className="pt-2 border-t border-theme flex items-center justify-between gap-2 text-xs">
                      <span className="text-theme-secondary opacity-75 tabular truncate">
                        {fixture.isLive
                          ? `Poss ${fixture.stats.possession[0]}/${fixture.stats.possession[1]}% · Shots ${fixture.stats.shots[0]}–${fixture.stats.shots[1]} · ${totalSot} SOT`
                          : `H2H avg ${fixture.h2h.avgGoals.toFixed(1)} goals · BTTS ${fixture.h2h.bttsPct}%`}
                      </span>
                      <button
                        type="button"
                        onClick={() => setSelectedFixtureId(fixture.id)}
                        className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-400 hover:underline whitespace-nowrap shrink-0 py-1"
                      >
                        <Activity className="w-3.5 h-3.5" />
                        Match Center
                      </button>
                    </div>
                  </article>
                );
              })
            )}
          </section>

          <section className="xl:col-span-2 flex flex-col gap-3">
            <h2 className="text-sm font-semibold text-theme-secondary">
              Recent Results · Tap to expand
            </h2>
            {filteredResults.length === 0 ? (
              <div className="rounded-2xl border border-theme bg-theme-panel p-6 text-center text-xs text-theme-secondary opacity-75">
                No recent results for this filter.
              </div>
            ) : (
              filteredResults.map((res) => {
                const isOpen = expandedResultId === res.id;
                const leagueMeta = LEAGUES[res.league];
                const [homePoss, awayPoss] = res.possession;
                return (
                  <article
                    key={res.id}
                    className="rounded-2xl border border-theme bg-theme-panel overflow-hidden"
                  >
                    <button
                      type="button"
                      onClick={() => setExpandedResultId(isOpen ? null : res.id)}
                      aria-expanded={isOpen}
                      className="w-full p-4 flex items-center justify-between gap-3 text-left hover:bg-theme-secondary transition-colors"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 text-xs text-theme-secondary opacity-70">
                          <ClubBadge
                            name={leagueMeta.label}
                            code={leagueMeta.shortLabel}
                            primaryColor={leagueMeta.primaryColor}
                            accentColor={leagueMeta.accentColor}
                            logoUrl={leagueMeta.logoUrl}
                            size="xs"
                            variant="league"
                          />
                          <span className="truncate">
                            {res.leagueLabel} · {res.dateLabel}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 mt-1.5 text-sm font-bold text-theme-primary flex-wrap">
                          <span className="inline-flex items-center gap-1.5">
                            <ClubBadge
                              name={res.home.name}
                              code={res.home.code}
                              primaryColor={res.home.primaryColor}
                              accentColor={res.home.accentColor}
                              logoUrl={res.home.logoUrl}
                              size="xs"
                            />
                            <span>{res.home.name}</span>
                          </span>
                          <span className="opacity-45 font-normal text-xs">vs</span>
                          <span className="inline-flex items-center gap-1.5">
                            <ClubBadge
                              name={res.away.name}
                              code={res.away.code}
                              primaryColor={res.away.primaryColor}
                              accentColor={res.away.accentColor}
                              logoUrl={res.away.logoUrl}
                              size="xs"
                            />
                            <span>{res.away.name}</span>
                          </span>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <div className="text-right">
                          <p className="text-base font-bold tabular text-theme-primary">{res.score}</p>
                          <p className="text-[11px] text-theme-secondary opacity-65">{res.htScore}</p>
                        </div>
                        {isOpen ? (
                          <ChevronUp className="w-4 h-4 text-theme-secondary" />
                        ) : (
                          <ChevronDown className="w-4 h-4 text-theme-secondary" />
                        )}
                      </div>
                    </button>

                    {isOpen && (
                      <div className="px-4 pb-4 pt-2 border-t border-theme flex flex-col gap-3 text-xs">
                        <div>
                          <div className="flex justify-between tabular text-theme-primary font-semibold mb-1.5">
                            <span>{homePoss}%</span>
                            <span className="font-normal text-theme-secondary opacity-75">
                              Possession
                            </span>
                            <span>{awayPoss}%</span>
                          </div>
                          <div className="w-full h-2 rounded-full bg-theme-secondary overflow-hidden flex">
                            <div
                              className="h-full bg-emerald-500"
                              style={{ width: `${homePoss}%` }}
                            />
                            <div
                              className="h-full bg-sky-500/70"
                              style={{ width: `${awayPoss}%` }}
                            />
                          </div>
                        </div>

                        {[
                          { label: 'Shots', left: res.shots[0], right: res.shots[1] },
                          { label: 'On target', left: res.onTarget[0], right: res.onTarget[1] },
                          { label: 'Corners', left: res.corners[0], right: res.corners[1] },
                          {
                            label: 'Yellow cards',
                            left: res.yellowCards[0],
                            right: res.yellowCards[1],
                          },
                        ].map((row) => (
                          <div
                            key={row.label}
                            className="flex items-center justify-between text-theme-primary tabular"
                          >
                            <span className="font-semibold w-8">{row.left}</span>
                            <span className="text-theme-secondary opacity-75">{row.label}</span>
                            <span className="font-semibold w-8 text-right">{row.right}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </article>
                );
              })
            )}
            </section>
          </div>
        </div>
      )}

      {/* TAB 2: Value Board */}
      {activeTab === 'value' && (
        <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
          <div className="p-4 sm:p-5 border-b border-theme flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-bold text-theme-primary">Dixon-Coles Value Board</h2>
              <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
                Half-Kelly stakes capped at 5% · Free users see 1 pick per day · Tap any row for Match Center
              </p>
            </div>
            <button
              type="button"
              onClick={() => setPreviewPro((v) => !v)}
              className="px-4 py-2 min-h-[40px] rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition-colors whitespace-nowrap shrink-0 self-start sm:self-auto"
            >
              {previewPro ? 'Switch to Free preview' : 'Preview Pro unlocked'}
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                  <th className="py-3 px-4 font-semibold">Match</th>
                  <th className="py-3 px-3 font-semibold">Market</th>
                  <th className="py-3 px-3 font-semibold text-right">Book</th>
                  <th className="py-3 px-3 font-semibold text-right">Fair</th>
                  <th className="py-3 px-3 font-semibold text-right">Edge</th>
                  <th className="py-3 px-4 font-semibold text-right">Kelly</th>
                </tr>
              </thead>
              <tbody>
                {filteredFixtures.map((f) => {
                  const locked = !previewPro && !f.isFreePick;
                  const leagueMeta = LEAGUES[f.league];
                  return (
                    <tr
                      key={f.id}
                      onClick={() => setSelectedFixtureId(f.id)}
                      className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors cursor-pointer"
                    >
                      <td className="py-3.5 px-4">
                        <div className="flex items-center gap-2 font-semibold text-theme-primary whitespace-nowrap">
                          <ClubBadge
                            name={f.home.name}
                            code={f.home.code}
                            primaryColor={f.home.primaryColor}
                            accentColor={f.home.accentColor}
                            logoUrl={f.home.logoUrl}
                            size="xs"
                          />
                          <span>{f.home.name}</span>
                          <span className="opacity-45 font-normal text-xs">
                            {f.isLive ? `${f.score.home}–${f.score.away}` : 'vs'}
                          </span>
                          <span>{f.away.name}</span>
                          <ClubBadge
                            name={f.away.name}
                            code={f.away.code}
                            primaryColor={f.away.primaryColor}
                            accentColor={f.away.accentColor}
                            logoUrl={f.away.logoUrl}
                            size="xs"
                          />
                        </div>
                        <div className="flex items-center gap-1.5 text-xs text-theme-secondary opacity-70 mt-1">
                          <ClubBadge
                            name={leagueMeta.label}
                            code={leagueMeta.shortLabel}
                            primaryColor={leagueMeta.primaryColor}
                            accentColor={leagueMeta.accentColor}
                            logoUrl={leagueMeta.logoUrl}
                            size="xs"
                            variant="league"
                          />
                          <span className={f.isLive ? 'text-emerald-400 font-semibold' : ''}>
                            {f.league} · {f.isLive ? `Live ${f.countdown}` : f.kickoff}
                          </span>
                        </div>
                      </td>
                      <td
                        className={`py-3.5 px-3 whitespace-nowrap ${
                          locked ? 'blur-[5px] select-none' : 'font-semibold text-theme-primary'
                        }`}
                      >
                        {locked ? 'O2.5' : f.bestMarket}
                      </td>
                      <td className="py-3.5 px-3 text-right tabular text-theme-primary">
                        {formatOdds(f.bestBookOdds, oddsFormat)}
                      </td>
                      <td
                        className={`py-3.5 px-3 text-right tabular ${
                          locked ? 'blur-[5px] select-none' : 'text-theme-secondary'
                        }`}
                      >
                        {formatOdds(f.bestFairOdds, oddsFormat)}
                      </td>
                      <td
                        className={`py-3.5 px-3 text-right tabular font-semibold ${
                          locked
                            ? 'blur-[5px] select-none'
                            : f.bestEdgePct >= 5
                            ? 'text-emerald-400'
                            : 'text-theme-secondary'
                        }`}
                      >
                        +{f.bestEdgePct.toFixed(1)}%
                      </td>
                      <td
                        className={`py-3.5 px-4 text-right tabular ${
                          locked ? 'text-theme-secondary' : 'text-theme-primary'
                        }`}
                      >
                        {locked ? (
                          <Lock className="w-3.5 h-3.5 inline-block opacity-70" aria-label="Locked" />
                        ) : (
                          `${f.kellyPct.toFixed(1)}%`
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TAB 3: Smart Alert Rules */}
      {activeTab === 'alerts' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <section className="rounded-2xl border border-theme bg-theme-panel p-4 sm:p-5 flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-base font-bold text-theme-primary">Smart Alert Rules</h2>
              <span className="text-xs text-theme-secondary opacity-70">
                Telegram delivery (Pro)
              </span>
            </div>
            <div className="flex flex-col">
              {rules.map((rule) => (
                <div
                  key={rule.id}
                  className="py-3.5 flex items-start justify-between gap-4 border-b border-theme last:border-b-0"
                >
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-theme-primary">{rule.name}</p>
                    <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
                      {rule.description}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => toggleRule(rule.id)}
                    aria-pressed={rule.enabled}
                    className={`px-3 py-1.5 min-h-[38px] rounded-lg text-xs font-semibold border transition-colors whitespace-nowrap shrink-0 ${
                      rule.enabled
                        ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-400'
                        : 'bg-theme-secondary border-theme text-theme-secondary opacity-75'
                    }`}
                  >
                    {rule.enabled ? 'On' : 'Off'}
                  </button>
                </div>
              ))}
            </div>
          </section>

          <section className="rounded-2xl border border-theme bg-theme-panel p-4 sm:p-5 flex flex-col gap-3">
            <div className="flex items-center gap-2">
              <Bell className="w-4 h-4 text-emerald-400" />
              <h2 className="text-base font-bold text-theme-primary">
                Matched Sample Alerts ({triggeredAlerts.length})
              </h2>
            </div>

            {triggeredAlerts.length === 0 ? (
              <p className="text-sm text-theme-secondary opacity-75 py-6 text-center">
                No active rules match the live slate. Toggle a rule on to preview triggers.
              </p>
            ) : (
              <div className="flex flex-col">
                {triggeredAlerts.map((hit, idx) => (
                  <button
                    key={`${hit.rule.id}-${hit.fixture.id}-${idx}`}
                    type="button"
                    onClick={() => setSelectedFixtureId(hit.fixture.id)}
                    className="py-3 text-left border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors rounded-lg px-2 -mx-2"
                  >
                    <p className="text-xs text-emerald-400 font-semibold">
                      {hit.rule.name} · {hit.fixture.league}
                    </p>
                    <p className="text-sm font-bold text-theme-primary mt-0.5 flex items-center gap-2 flex-wrap">
                      <ClubBadge
                        name={hit.fixture.home.name}
                        code={hit.fixture.home.code}
                        primaryColor={hit.fixture.home.primaryColor}
                        accentColor={hit.fixture.home.accentColor}
                        logoUrl={hit.fixture.home.logoUrl}
                        size="xs"
                      />
                      <span>
                        {hit.fixture.home.name} vs {hit.fixture.away.name}
                      </span>
                      <ClubBadge
                        name={hit.fixture.away.name}
                        code={hit.fixture.away.code}
                        primaryColor={hit.fixture.away.primaryColor}
                        accentColor={hit.fixture.away.accentColor}
                        logoUrl={hit.fixture.away.logoUrl}
                        size="xs"
                      />
                    </p>
                    <p className="text-xs text-theme-secondary opacity-80 mt-0.5 tabular">
                      {hit.reason}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {/* Slide-over Match Center Drawer (Tracker / Stats / Lineups / Head-to-Head) */}
      <MatchCenterDrawer
        fixture={selectedFixture}
        oddsFormat={oddsFormat}
        onClose={() => setSelectedFixtureId(null)}
        onJumpToValue={() => {
          setSelectedFixtureId(null);
          setActiveTab('value');
        }}
        isSelectionActive={isSelectionActive}
        onToggleSelection={toggleSlipSelection}
      />

      {/* Floating Accumulator Bet Slip Widget */}
      <BetSlipWidget
        legs={resolvedSlipLegs}
        stake={slipStake}
        oddsFormat={oddsFormat}
        isOpen={isSlipOpen}
        onToggleOpen={() => setIsSlipOpen((open) => !open)}
        onStakeChange={setSlipStake}
        onRemoveLeg={(fixtureId) =>
          setSlipLegs((prev) => prev.filter((leg) => leg.fixtureId !== fixtureId))
        }
        onClearAll={() => setSlipLegs([])}
        onSelectFixture={(fixtureId) => {
          setIsSlipOpen(false);
          setSelectedFixtureId(fixtureId);
        }}
      />
    </div>
  );
};
