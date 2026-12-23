import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronUp, RefreshCw, Search, X } from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import {
  ODDS_HISTORY_EVENT,
  loadOddsHistoryStore,
  normalizeOddsHistoryFromRawFixture,
  recordOddsSnapshots,
  type OddsHistoryStore,
} from '../../lib/football-odds-history';
import {
  fetchTeamFormBatchClient,
  isCachedTeamFormFresh,
  loadCachedTeamFormMap,
  saveCachedTeamFormMap,
  teamFormPairKey,
  type FixtureFormPair,
  type FormMatchEntry,
  type TeamFormSummary,
} from '../../lib/football-team-form';
import { STORAGE_KEYS, loadCachedEntry, saveCachedEntry } from '../../lib/local-prefs';
import { ClubBadge } from './ClubBadge';
import { GoalsOddsTimeline } from './GoalsOddsTimeline';
import {
  LEAGUES,
  type CoreLeague,
  type FootballMarketKey,
  type MatchEvent,
  type OddsQuote,
  type SampleFixture,
} from './sampleData';

type MatchStatusFilter = 'all' | 'live' | 'upcoming';

interface LiveMatchesStatsPanelProps {
  selectedLeague: CoreLeague;
  onOpenMatchCenter: (fixture: SampleFixture) => void;
}

const MAX_VISIBLE_CARDS = 16;

function asQuote(v: any): OddsQuote {
  const n = typeof v?.current === 'number' ? v.current : typeof v === 'number' ? v : null;
  const ok = n !== null && Number.isFinite(n) && n > 1 ? n : null;
  return { current: ok, previous: ok, direction: 'flat', changedAt: 0 };
}

function emptyStats() {
  return {
    possession: [0, 0] as [number, number],
    shots: [0, 0] as [number, number],
    onTarget: [0, 0] as [number, number],
    corners: [0, 0] as [number, number],
    dangerousAttacks: [0, 0] as [number, number],
    yellowCards: [0, 0] as [number, number],
    redCards: [0, 0] as [number, number],
  };
}

function normalizeFixtureForStats(raw: any): SampleFixture | null {
  if (!raw || typeof raw !== 'object') return null;
  const league = String(raw.league || '').toUpperCase() as CoreLeague;
  if (!LEAGUES[league]) return null;
  const markets = raw.markets || {};
  const best = raw.bestEdge || raw.best_edge || null;
  const home = raw.home || {};
  const away = raw.away || {};
  const score = raw.score || {};
  const status = String(raw.status || 'scheduled');
  const isLive = status === 'live' || raw.isLive === true;
  const isFinished = status === 'finished' || raw.isFinished === true;
  const phase = String(raw.phase || '').toLowerCase();
  const isHalftime = phase === 'halftime' || phase === 'half time';
  const liveClock = isHalftime ? 'HT' : `${Number(raw.minute || 0) || 'Live'}'`;

  return {
    id: String(raw.id || raw.fixture_id || ''),
    league,
    leagueLabel: String(raw.leagueLabel || LEAGUES[league].label),
    home: {
      name: String(home.name || 'Home'),
      code: String(home.code || 'HOM'),
      primaryColor: String(home.primaryColor || '#334155'),
      accentColor: String(home.accentColor || '#94a3b8'),
      logoUrl: home.logoUrl || undefined,
    },
    away: {
      name: String(away.name || 'Away'),
      code: String(away.code || 'AWY'),
      primaryColor: String(away.primaryColor || '#334155'),
      accentColor: String(away.accentColor || '#94a3b8'),
      logoUrl: away.logoUrl || undefined,
    },
    kickoff: String(raw.kickoffDisplay || raw.kickoff_iso || raw.kickoff || ''),
    countdown: isLive ? liveClock : isFinished ? 'FT' : String(raw.kickoffDisplay || ''),
    bookmaker: String(raw.bookmaker || 'Market'),
    markets: {
      home: asQuote(markets.home),
      draw: asQuote(markets.draw),
      away: asQuote(markets.away),
      over25: asQuote(markets.over25),
      under25: asQuote(markets.under25),
      bttsYes: asQuote(markets.bttsYes),
      bttsNo: asQuote(markets.bttsNo),
    },
    fairOdds: { home: Number(best?.fair_odds || 0), draw: 0, away: 0 },
    bestMarket: (best?.market_key || '1') as FootballMarketKey,
    bestBookOdds: Number(best?.book_odds || 0),
    bestFairOdds: Number(best?.fair_odds || 0),
    bestFairProb: Number(best?.fair_prob || 0),
    bestEdgePct: Number(best?.edge_pct || 0),
    kellyPct: Number(best?.kelly_fraction || 0) * 100,
    isFreePick: false,
    isLive,
    minute: Number(raw.minute || 0),
    score: {
      home: score.home === null || score.home === undefined ? null : Number(score.home),
      away: score.away === null || score.away === undefined ? null : Number(score.away),
    },
    stats: emptyStats(),
    momentum: [],
    events: [],
    h2h: { homeWins: 0, draws: 0, awayWins: 0, avgGoals: null, bttsPct: null, recent: [] },
    lineups: {
      home: { formation: '-', coach: '-', starters: [], bench: [], substitutions: [] },
      away: { formation: '-', coach: '-', starters: [], bench: [], substitutions: [] },
    },
    modelMeta: raw.modelMeta ?? null,
    modelMarkets: raw.modelMarkets ?? null,
  };
}

function slimFixtureForCache(raw: any): any {
  const markets = raw?.markets || {};
  const q = (v: any) => (typeof v?.current === 'number' ? v.current : typeof v === 'number' ? v : null);
  const team = (t: any) => ({
    name: t?.name,
    code: t?.code,
    primaryColor: t?.primaryColor,
    accentColor: t?.accentColor,
    logoUrl: t?.logoUrl,
  });
  return {
    id: raw?.id ?? raw?.fixture_id,
    league: raw?.league,
    leagueLabel: raw?.leagueLabel,
    kickoff: raw?.kickoff,
    kickoffDisplay: raw?.kickoffDisplay,
    bookmaker: raw?.bookmaker,
    status: raw?.status,
    phase: raw?.phase,
    isLive: raw?.isLive,
    isFinished: raw?.isFinished,
    minute: raw?.minute,
    score: raw?.score,
    home: team(raw?.home),
    away: team(raw?.away),
    markets: {
      home: q(markets.home),
      draw: q(markets.draw),
      away: q(markets.away),
      over25: q(markets.over25),
      under25: q(markets.under25),
      bttsYes: q(markets.bttsYes),
      bttsNo: q(markets.bttsNo),
    },
    modelMeta: raw?.modelMeta ?? null,
    modelMarkets: raw?.modelMarkets ?? null,
  };
}

const formTone = (result: FormMatchEntry['result']): string => {
  if (result === 'W') return 'bg-emerald-500/20 text-emerald-400 border-emerald-500/40';
  if (result === 'L') return 'bg-rose-500/20 text-rose-400 border-rose-500/40';
  return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
};

const streakTone = (type: TeamFormSummary['streak']['type']): string => {
  if (type === 'W') return 'text-emerald-400';
  if (type === 'L') return 'text-rose-400';
  if (type === 'D') return 'text-amber-300';
  return 'text-theme-secondary opacity-65';
};

const FormStrip: React.FC<{
  summary?: TeamFormSummary;
  loading: boolean;
  align?: 'left' | 'right';
}> = ({ summary, loading, align = 'left' }) => {
  if (loading && !summary) {
    return (
      <div className={`flex items-center gap-1 ${align === 'right' ? 'justify-end' : 'justify-start'}`}>
        {[0, 1, 2, 3, 4].map((i) => (
          <span key={i} className="w-5 h-5 rounded bg-theme-secondary opacity-50 animate-pulse" />
        ))}
      </div>
    );
  }
  if (!summary || summary.last5.length === 0) {
    return (
      <span className="text-[11px] text-theme-secondary opacity-65">No form data</span>
    );
  }
  return (
    <div className={`flex items-center gap-1.5 flex-wrap ${align === 'right' ? 'justify-end' : 'justify-start'}`}>
      <div className="flex items-center gap-0.5" aria-label={`Recent form ${summary.last5.map((m) => m.result).join(' ')}`}>
        {summary.last5.map((m, idx) => (
          <span
            key={`${m.date}-${idx}`}
            title={`${m.date} · ${m.competition} · ${m.homeAway === 'H' ? 'Home' : 'Away'} vs ${m.opponent} (${m.score})`}
            className={`w-5 h-5 inline-flex items-center justify-center rounded border text-[10px] font-bold tabular ${formTone(m.result)}`}
          >
            {m.result}
          </span>
        ))}
      </div>
      {summary.streak.label && (
        <span
          className={`text-[11px] font-semibold tabular whitespace-nowrap ${streakTone(summary.streak.type)}`}
          title={
            summary.streak.unbeatenCount >= 2 && summary.streak.type !== 'L'
              ? `Current streak: ${summary.streak.label} · Unbeaten ${summary.streak.unbeatenCount}`
              : `Current streak: ${summary.streak.label}`
          }
        >
          {summary.streak.unbeatenCount >= 3 && summary.streak.type === 'W'
            ? `${summary.streak.label} · U${summary.streak.unbeatenCount}`
            : summary.streak.label}
        </span>
      )}
    </div>
  );
};

export const LiveMatchesStatsPanel: React.FC<LiveMatchesStatsPanelProps> = ({
  selectedLeague,
  onOpenMatchCenter,
}) => {
  const bootFixtures = useMemo(() => {
    const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_FIXTURES_CACHE);
    if (!cached || !Array.isArray(cached.data)) return null;
    const list = cached.data.map(normalizeFixtureForStats).filter(Boolean) as SampleFixture[];
    return list.length > 0 ? { savedAt: cached.savedAt, list } : null;
  }, []);

  const [fixtures, setFixtures] = useState<SampleFixture[]>(() => bootFixtures?.list ?? []);
  const [loading, setLoading] = useState(() => !bootFixtures);
  const [error, setError] = useState<string | null>(null);
  const [usingCache, setUsingCache] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(() => bootFixtures?.savedAt ?? null);

  const [query, setQuery] = useState('');
  const [searchAllLeagues, setSearchAllLeagues] = useState(true);
  const [statusFilter, setStatusFilter] = useState<MatchStatusFilter>('all');

  const [formMap, setFormMap] = useState<Record<string, FixtureFormPair>>(() => loadCachedTeamFormMap());
  const [formLoading, setFormLoading] = useState(false);

  const [oddsStore, setOddsStore] = useState<OddsHistoryStore>(() => loadOddsHistoryStore());
  const [expandedTimelineId, setExpandedTimelineId] = useState<string | null>(null);
  const [timelineEventsMap, setTimelineEventsMap] = useState<Record<string, MatchEvent[]>>({});
  const [timelineLoadingId, setTimelineLoadingId] = useState<string | null>(null);

  const loadFixtures = useCallback(async (signal?: AbortSignal) => {
    try {
      setLoading(true);
      setError(null);
      const res = await apiFetch('/api/football/fixtures?source=live&include_prices=true&limit=300', { signal });
      if (!res.ok) throw new Error(`Fixtures request failed (${res.status})`);
      const data = await res.json();
      const rawList = Array.isArray(data?.fixtures) ? data.fixtures : [];
      const normalized = rawList.map(normalizeFixtureForStats).filter(Boolean) as SampleFixture[];
      setFixtures(normalized);
      if (normalized.length > 0) {
        saveCachedEntry(STORAGE_KEYS.FOOTBALL_FIXTURES_CACHE, rawList.map(slimFixtureForCache));
        const snaps = rawList
          .map(normalizeOddsHistoryFromRawFixture)
          .filter(Boolean) as NonNullable<ReturnType<typeof normalizeOddsHistoryFromRawFixture>>[];
        recordOddsSnapshots(snaps);
      }
      setLastUpdated(typeof data?.fetched_at === 'string' ? data.fetched_at : new Date().toISOString());
      setUsingCache(false);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_FIXTURES_CACHE);
      const cachedList =
        cached && Array.isArray(cached.data)
          ? (cached.data.map(normalizeFixtureForStats).filter(Boolean) as SampleFixture[])
          : [];
      if (cachedList.length > 0) {
        setFixtures(cachedList);
        setLastUpdated(cached?.savedAt ?? null);
        setUsingCache(true);
        setError(null);
      } else {
        setError(e?.message || 'Failed to load live fixtures');
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    void loadFixtures(ctrl.signal);
    const id = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') {
        void loadFixtures();
      }
    }, 90_000);
    return () => {
      ctrl.abort();
      window.clearInterval(id);
    };
  }, [loadFixtures]);

  useEffect(() => {
    const syncOdds = () => setOddsStore(loadOddsHistoryStore());
    window.addEventListener(ODDS_HISTORY_EVENT, syncOdds);
    window.addEventListener('storage', syncOdds);
    return () => {
      window.removeEventListener(ODDS_HISTORY_EVENT, syncOdds);
      window.removeEventListener('storage', syncOdds);
    };
  }, []);

  const normalizedQuery = query.trim().toLowerCase();

  const filteredFixtures = useMemo(() => {
    return fixtures.filter((f) => {
      if (!searchAllLeagues && f.league !== selectedLeague) return false;
      if (statusFilter === 'live' && !f.isLive) return false;
      if (statusFilter === 'upcoming' && f.isLive) return false;
      if (!normalizedQuery) return true;
      const leagueMeta = LEAGUES[f.league];
      return (
        f.home.name.toLowerCase().includes(normalizedQuery) ||
        f.away.name.toLowerCase().includes(normalizedQuery) ||
        f.home.code.toLowerCase().includes(normalizedQuery) ||
        f.away.code.toLowerCase().includes(normalizedQuery) ||
        f.league.toLowerCase().includes(normalizedQuery) ||
        f.leagueLabel.toLowerCase().includes(normalizedQuery) ||
        (leagueMeta?.shortLabel || '').toLowerCase().includes(normalizedQuery)
      );
    });
  }, [fixtures, searchAllLeagues, selectedLeague, statusFilter, normalizedQuery]);

  const visibleFixtures = useMemo(
    () => filteredFixtures.slice(0, MAX_VISIBLE_CARDS),
    [filteredFixtures],
  );

  // Fetch real ESPN team-schedule form, streaks & H2H strictly for visible cards.
  const visibleMissingSignature = useMemo(() => {
    const fresh = isCachedTeamFormFresh();
    const missing = visibleFixtures.filter((f) => {
      const key = teamFormPairKey(f.league, f.home.name, f.away.name);
      return !(key in formMap) || !fresh;
    });
    return missing.map((f) => `${f.league}|${f.home.name}|${f.away.name}`).join(';');
  }, [visibleFixtures, formMap]);

  useEffect(() => {
    if (!visibleMissingSignature || visibleFixtures.length === 0) return;
    let cancelled = false;
    const missingTargets = visibleFixtures
      .filter((f) => {
        const key = teamFormPairKey(f.league, f.home.name, f.away.name);
        return !(key in formMap);
      })
      .map((f) => ({ league: f.league, homeName: f.home.name, awayName: f.away.name }));

    if (missingTargets.length === 0) return;

    const timer = window.setTimeout(async () => {
      try {
        setFormLoading(true);
        const pairs = await fetchTeamFormBatchClient(missingTargets);
        if (cancelled || pairs.length === 0) return;
        setFormMap((prev) => {
          const next = { ...prev };
          for (const pair of pairs) {
            next[teamFormPairKey(pair.league, pair.homeName, pair.awayName)] = pair;
          }
          saveCachedTeamFormMap(next);
          return next;
        });
      } catch {
        // Leave missing form cells as honest dashes without breaking fixture cards.
      } finally {
        if (!cancelled) setFormLoading(false);
      }
    }, 250);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [visibleMissingSignature, visibleFixtures.length]);

  const toggleTimeline = async (fixture: SampleFixture) => {
    if (expandedTimelineId === fixture.id) {
      setExpandedTimelineId(null);
      return;
    }
    setExpandedTimelineId(fixture.id);
    if (timelineEventsMap[fixture.id]) return;

    try {
      setTimelineLoadingId(fixture.id);
      const qs = new URLSearchParams({
        league: fixture.league,
        home: fixture.home.name,
        away: fixture.away.name,
        kickoff: fixture.kickoff || '',
      });
      const res = await apiFetch(`/api/football/match-center?${qs.toString()}`);
      const data = await res.json().catch(() => null);
      if (data && Array.isArray(data.events)) {
        setTimelineEventsMap((prev) => ({ ...prev, [fixture.id]: data.events as MatchEvent[] }));
      } else {
        setTimelineEventsMap((prev) => ({ ...prev, [fixture.id]: [] }));
      }
    } catch {
      setTimelineEventsMap((prev) => ({ ...prev, [fixture.id]: [] }));
    } finally {
      setTimelineLoadingId((prev) => (prev === fixture.id ? null : prev));
    }
  };

  const liveCount = useMemo(
    () => fixtures.filter((f) => f.isLive && (searchAllLeagues || f.league === selectedLeague)).length,
    [fixtures, searchAllLeagues, selectedLeague],
  );

  return (
    <div className="flex flex-col gap-4">
      {/* Search + Filters Bar */}
      <section className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3">
        <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center">
          <div className="relative flex-1 min-w-0">
            <Search className="w-4 h-4 text-theme-secondary opacity-65 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search team or league (e.g. Sundowns, Arsenal, UCL)…"
              aria-label="Filter live football matches by team name or league"
              className="w-full min-h-[42px] pl-9 pr-9 rounded-xl border border-theme bg-theme-secondary text-sm text-theme-primary placeholder:text-theme-secondary/60 focus:outline-none focus:border-emerald-500/60"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label="Clear search"
                className="w-7 h-7 rounded-lg flex items-center justify-center text-theme-secondary hover:text-theme-primary absolute right-1.5 top-1/2 -translate-y-1/2"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          <div className="flex items-center gap-2 flex-wrap shrink-0">
            <div className="flex items-center gap-1 p-1 rounded-xl bg-theme-secondary border border-theme">
              {([
                { id: 'all', label: 'All' },
                { id: 'live', label: `Live (${liveCount})` },
                { id: 'upcoming', label: 'Upcoming' },
              ] as const).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setStatusFilter(item.id)}
                  className={`px-3 py-1.5 min-h-[34px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
                    statusFilter === item.id
                      ? 'bg-emerald-600 text-white'
                      : 'text-theme-secondary hover:text-theme-primary'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => setSearchAllLeagues((prev) => !prev)}
              aria-pressed={searchAllLeagues}
              className={`px-3 py-2 min-h-[40px] rounded-xl border text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
                searchAllLeagues
                  ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                  : 'border-theme bg-theme-secondary text-theme-secondary hover:text-theme-primary'
              }`}
            >
              {searchAllLeagues ? 'All leagues' : `${LEAGUES[selectedLeague].shortLabel} only`}
            </button>

            <button
              type="button"
              onClick={() => void loadFixtures()}
              className="inline-flex items-center gap-1.5 px-3 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
              <span>Sync</span>
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-theme-secondary opacity-75 tabular">
          <span>
            Showing {visibleFixtures.length} of {filteredFixtures.length} matching fixtures
            {filteredFixtures.length > MAX_VISIBLE_CARDS ? ' (refine search to narrow further)' : ''}
          </span>
          <span>
            Form &amp; H2H via team schedules · Odds swings recorded live in browser
            {lastUpdated ? ` · ${usingCache ? 'cached' : 'synced'} ${new Date(lastUpdated).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}` : ''}
          </span>
        </div>
      </section>

      {usingCache && fixtures.length > 0 && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs sm:text-sm text-amber-200">
          Offline — showing last saved fixtures. Reconnect to sync live scores and odds ticks.
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs sm:text-sm text-rose-300 flex items-center justify-between gap-3">
          <span>Live fixtures unavailable: {error}</span>
          <button
            type="button"
            onClick={() => void loadFixtures()}
            className="px-3 py-1.5 rounded-lg border border-rose-400/40 text-xs font-semibold text-rose-200 hover:bg-rose-500/20 whitespace-nowrap shrink-0"
          >
            Retry
          </button>
        </div>
      )}

      {loading && fixtures.length === 0 ? (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-3.5">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="rounded-2xl border border-theme bg-theme-panel p-4 h-44 animate-pulse" />
          ))}
        </div>
      ) : visibleFixtures.length === 0 ? (
        <section className="rounded-2xl border border-theme bg-theme-panel p-6 text-center flex flex-col items-center gap-3">
          <p className="text-sm font-semibold text-theme-primary">
            {query ? `No matches found for "${query}".` : 'No fixtures match the active filters.'}
          </p>
          <p className="text-xs text-theme-secondary opacity-75">
            {statusFilter === 'live'
              ? 'There are no live matches in progress right now.'
              : 'Try clearing the search query or switching to All leagues.'}
          </p>
          {(query || statusFilter !== 'all' || !searchAllLeagues) && (
            <button
              type="button"
              onClick={() => {
                setQuery('');
                setStatusFilter('all');
                setSearchAllLeagues(true);
              }}
              className="px-3.5 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors"
            >
              Reset filters
            </button>
          )}
        </section>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-3.5">
          {visibleFixtures.map((fixture) => {
            const leagueMeta = LEAGUES[fixture.league];
            const formPair = formMap[teamFormPairKey(fixture.league, fixture.home.name, fixture.away.name)];
            const h2h = formPair?.h2h;
            const h2hTotal = h2h ? h2h.homeWins + h2h.draws + h2h.awayWins : 0;
            const history = oddsStore[fixture.id];
            const tickCount = history?.ticks?.length ?? 0;
            const isExpanded = expandedTimelineId === fixture.id;
            const goalEvents = timelineEventsMap[fixture.id] || [];

            return (
              <article
                key={fixture.id}
                className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3"
              >
                {/* Quiet unboxed metadata header */}
                <div className="flex items-center justify-between gap-2 text-xs text-theme-secondary">
                  <div className="flex items-center gap-1.5 min-w-0">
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
                      {fixture.leagueLabel} ·{' '}
                      <span className={fixture.isLive ? 'text-emerald-400 font-semibold' : ''}>
                        {fixture.isLive ? `Live ${fixture.countdown}` : fixture.kickoff}
                      </span>
                    </span>
                  </div>
                  <span className="tabular opacity-70 whitespace-nowrap shrink-0">
                    {tickCount} {tickCount === 1 ? 'tick' : 'ticks'}
                  </span>
                </div>

                {/* Teams + Score row */}
                <button
                  type="button"
                  onClick={() => onOpenMatchCenter(fixture)}
                  className="grid grid-cols-[1fr_auto_1fr] items-center gap-3 text-left group"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <ClubBadge
                      name={fixture.home.name}
                      code={fixture.home.code}
                      primaryColor={fixture.home.primaryColor}
                      accentColor={fixture.home.accentColor}
                      logoUrl={fixture.home.logoUrl}
                      size="sm"
                    />
                    <span className="text-sm font-bold text-theme-primary truncate group-hover:text-emerald-400 transition-colors">
                      {fixture.home.name}
                    </span>
                  </div>

                  <span className="px-2 text-base font-bold tabular text-theme-primary whitespace-nowrap">
                    {fixture.score.home != null && fixture.score.away != null
                      ? `${fixture.score.home} – ${fixture.score.away}`
                      : 'vs'}
                  </span>

                  <div className="flex items-center justify-end gap-2 min-w-0">
                    <span className="text-sm font-bold text-theme-primary truncate text-right group-hover:text-emerald-400 transition-colors">
                      {fixture.away.name}
                    </span>
                    <ClubBadge
                      name={fixture.away.name}
                      code={fixture.away.code}
                      primaryColor={fixture.away.primaryColor}
                      accentColor={fixture.away.accentColor}
                      logoUrl={fixture.away.logoUrl}
                      size="sm"
                    />
                  </div>
                </button>

                {/* Form & Streak row */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-2 border-t border-theme">
                  <div className="flex flex-col gap-1 min-w-0">
                    <span className="text-[11px] text-theme-secondary opacity-70 truncate">
                      {fixture.home.code} form &amp; streak
                    </span>
                    <FormStrip summary={formPair?.home} loading={formLoading} align="left" />
                  </div>
                  <div className="flex flex-col gap-1 sm:items-end min-w-0">
                    <span className="text-[11px] text-theme-secondary opacity-70 truncate">
                      {fixture.away.code} form &amp; streak
                    </span>
                    <FormStrip summary={formPair?.away} loading={formLoading} align="right" />
                  </div>
                </div>

                {/* H2H + Quick 1X2 Prices + Actions */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-theme text-xs">
                  <div className="text-theme-secondary tabular min-w-0">
                    {h2h && h2hTotal > 0 ? (
                      <span>
                        H2H:{' '}
                        <strong className="text-emerald-400">{h2h.homeWins}W</strong>
                        {' · '}
                        <strong className="text-theme-primary">{h2h.draws}D</strong>
                        {' · '}
                        <strong className="text-rose-400">{h2h.awayWins}L</strong>
                        {h2h.recent[0]?.score ? (
                          <span className="opacity-70"> · Last {h2h.recent[0].score}</span>
                        ) : null}
                      </span>
                    ) : (
                      <span className="opacity-65">H2H: —</span>
                    )}
                  </div>

                  <div className="flex items-center gap-3 tabular text-theme-secondary">
                    <span>
                      1 <strong className="text-theme-primary">{fixture.markets.home.current?.toFixed(2) ?? '—'}</strong>
                    </span>
                    <span>
                      X <strong className="text-theme-primary">{fixture.markets.draw.current?.toFixed(2) ?? '—'}</strong>
                    </span>
                    <span>
                      2 <strong className="text-theme-primary">{fixture.markets.away.current?.toFixed(2) ?? '—'}</strong>
                    </span>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => void toggleTimeline(fixture)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 min-h-[36px] rounded-lg border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0"
                  >
                    {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                    <span>Timeline</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => onOpenMatchCenter(fixture)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 min-h-[36px] rounded-lg border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0"
                  >
                    Match Center
                  </button>
                </div>

                {isExpanded && (
                  <div className="pt-1">
                    {timelineLoadingId === fixture.id ? (
                      <div className="py-6 text-center text-xs text-theme-secondary opacity-75">
                        Loading real goal events…
                      </div>
                    ) : (
                      <GoalsOddsTimeline
                        events={goalEvents}
                        ticks={history?.ticks ?? []}
                        homeName={fixture.home.name}
                        awayName={fixture.away.name}
                        homeCode={fixture.home.code}
                        awayCode={fixture.away.code}
                        isLive={fixture.isLive}
                        currentMinute={fixture.minute}
                        compact
                      />
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
};
