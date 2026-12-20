import React, { useMemo, useState } from 'react';
import { ArrowDown, ArrowRight, ArrowUp, ArrowUpDown } from 'lucide-react';
import { ClubBadge } from './ClubBadge';
import {
  HALF_TIME_SPLITS,
  LEAGUES,
  LEAGUE_PULSES,
  REFEREE_DISCIPLINE,
  SAMPLE_STANDINGS,
  type CoreLeague,
  type DisciplineRefereeRow,
  type HalfTimeSplitRow,
  type SplitVenue,
  type StandingRow,
  type TableZone,
} from './sampleData';

type StatsTab = 'overview' | 'table' | 'halftime' | 'discipline';
type SplitTab = 'home' | 'away' | 'defence';
type StandingsSortKey = 'pos' | 'played' | 'sotFor' | 'sotAgainst' | 'cornersFor' | 'under25Pct' | 'gd' | 'pts';
type RefSortKey = 'name' | 'matches' | 'avgFouls' | 'avgYellow' | 'avgRed' | 'totalYellow' | 'totalRed';

interface FootballStatsViewProps {
  onOpenLiveMatches?: () => void;
}

const CORE_LEAGUES: CoreLeague[] = ['PSL', 'EPL', 'UCL', 'LA_LIGA'];

const TAB_ITEMS: Array<{ id: StatsTab; label: string }> = [
  { id: 'overview', label: 'League Pulse' },
  { id: 'table', label: 'Extended Table' },
  { id: 'halftime', label: 'Half-Time Split' },
  { id: 'discipline', label: 'Discipline & Referees' },
];

const ZONE_BAR_CLASS: Record<TableZone, string> = {
  ucl: 'bg-emerald-500',
  europa: 'bg-sky-500',
  conference: 'bg-amber-400',
  relegation: 'bg-rose-500',
  none: 'bg-transparent',
};

function SortIndicator({ active, dir }: { active: boolean; dir: 'asc' | 'desc' }) {
  if (!active) return <ArrowUpDown className="w-3 h-3 opacity-35 inline ml-1" />;
  return dir === 'asc' ? (
    <ArrowUp className="w-3 h-3 text-emerald-400 inline ml-1" />
  ) : (
    <ArrowDown className="w-3 h-3 text-emerald-400 inline ml-1" />
  );
}

const HalfTimeTable: React.FC<{
  title: string;
  subtitle: string;
  rows: HalfTimeSplitRow[];
}> = ({ title, subtitle, rows }) => (
  <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
    <div className="px-4 py-3.5 border-b border-theme flex items-baseline justify-between gap-2">
      <h3 className="text-sm font-bold text-theme-primary">{title}</h3>
      <span className="text-xs text-theme-secondary opacity-70">{subtitle}</span>
    </div>
    <div className="overflow-x-auto">
      <table className="w-full text-xs sm:text-sm">
        <thead>
          <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
            <th className="py-2.5 pl-4 pr-2 font-semibold w-8">#</th>
            <th className="py-2.5 px-2 font-semibold">Club</th>
            <th className="py-2.5 px-2 font-semibold text-right">P</th>
            <th className="py-2.5 px-2 font-semibold text-right">W</th>
            <th className="py-2.5 px-2 font-semibold text-right">D</th>
            <th className="py-2.5 px-2 font-semibold text-right">L</th>
            <th className="py-2.5 px-2 font-semibold text-right">GF:GA</th>
            <th className="py-2.5 pl-2 pr-4 font-semibold text-right">Pts</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.team.code}
              className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors"
            >
              <td className="py-2.5 pl-4 pr-2 tabular text-theme-secondary">{row.pos}</td>
              <td className="py-2.5 px-2 font-semibold text-theme-primary">
                <span className="inline-flex items-center gap-2 min-w-0">
                  <ClubBadge
                    name={row.team.name}
                    code={row.team.code}
                    primaryColor={row.team.primaryColor}
                    accentColor={row.team.accentColor}
                    logoUrl={row.team.logoUrl}
                    size="xs"
                  />
                  <span className="truncate">{row.team.name}</span>
                </span>
              </td>
              <td className="py-2.5 px-2 text-right tabular text-theme-secondary">{row.played}</td>
              <td className="py-2.5 px-2 text-right tabular text-emerald-400 font-semibold">{row.won}</td>
              <td className="py-2.5 px-2 text-right tabular text-theme-secondary">{row.drawn}</td>
              <td className="py-2.5 px-2 text-right tabular text-rose-400">{row.lost}</td>
              <td className="py-2.5 px-2 text-right tabular text-theme-secondary">
                {row.gf}:{row.ga}
              </td>
              <td className="py-2.5 pl-2 pr-4 text-right tabular font-bold text-theme-primary">
                {row.pts}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </section>
);

export const FootballStatsView: React.FC<FootballStatsViewProps> = ({ onOpenLiveMatches }) => {
  const [league, setLeague] = useState<CoreLeague>('EPL');
  const [activeTab, setActiveTab] = useState<StatsTab>('overview');
  const [splitTab, setSplitTab] = useState<SplitTab>('home');
  const [halfVenue, setHalfVenue] = useState<SplitVenue>('combined');

  const [standingsSort, setStandingsSort] = useState<{ key: StandingsSortKey; dir: 'asc' | 'desc' }>({
    key: 'pos',
    dir: 'asc',
  });

  const [refShowAllLeagues, setRefShowAllLeagues] = useState(false);
  const [refSort, setRefSort] = useState<{ key: RefSortKey; dir: 'asc' | 'desc' }>({
    key: 'avgYellow',
    dir: 'desc',
  });

  const leagueMeta = LEAGUES[league];
  const pulse = LEAGUE_PULSES[league];

  const sortedStandings = useMemo<StandingRow[]>(() => {
    const base = [...SAMPLE_STANDINGS[league]];
    const { key, dir } = standingsSort;
    base.sort((a, b) => {
      const diff = a[key] - b[key];
      return dir === 'asc' ? diff : -diff;
    });
    return base;
  }, [league, standingsSort]);

  const toggleStandingsSort = (key: StandingsSortKey) => {
    setStandingsSort((prev) => {
      if (prev.key === key) return { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' };
      const defaultAsc = key === 'pos' || key === 'sotAgainst';
      return { key, dir: defaultAsc ? 'asc' : 'desc' };
    });
  };

  const filteredReferees = useMemo<DisciplineRefereeRow[]>(() => {
    const pool = refShowAllLeagues
      ? REFEREE_DISCIPLINE
      : REFEREE_DISCIPLINE.filter((r) => r.league === league);
    const copy = [...pool];
    const { key, dir } = refSort;
    copy.sort((a, b) => {
      if (key === 'name') {
        const cmp = a.name.localeCompare(b.name);
        return dir === 'asc' ? cmp : -cmp;
      }
      const diff = a[key] - b[key];
      return dir === 'asc' ? diff : -diff;
    });
    return copy;
  }, [league, refShowAllLeagues, refSort]);

  const toggleRefSort = (key: RefSortKey) => {
    setRefSort((prev) => {
      if (prev.key === key) return { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' };
      return { key, dir: key === 'name' ? 'asc' : 'desc' };
    });
  };

  const refSummary = useMemo(() => {
    if (filteredReferees.length === 0) {
      return { avgFouls: 0, avgYellow: 0, avgRed: 0, totalCards: 0 };
    }
    const matches = filteredReferees.reduce((acc, r) => acc + r.matches, 0);
    const weightedFouls = filteredReferees.reduce((acc, r) => acc + r.avgFouls * r.matches, 0);
    const totalYellow = filteredReferees.reduce((acc, r) => acc + r.totalYellow, 0);
    const totalRed = filteredReferees.reduce((acc, r) => acc + r.totalRed, 0);
    return {
      avgFouls: weightedFouls / Math.max(1, matches),
      avgYellow: totalYellow / Math.max(1, matches),
      avgRed: totalRed / Math.max(1, matches),
      totalCards: totalYellow + totalRed,
    };
  }, [filteredReferees]);

  const halfData = HALF_TIME_SPLITS[league];

  return (
    <div className="flex flex-col gap-5 w-full pb-20">
      {/* Compact Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-theme-primary text-balance">
            Football Stats
          </h1>
          <p className="text-xs sm:text-sm text-theme-secondary opacity-75 mt-1">
            Paid beta preview · Sample data until /api/football/* mounts · {pulse.label} ({pulse.season})
          </p>
        </div>

        {onOpenLiveMatches && (
          <button
            type="button"
            onClick={onOpenLiveMatches}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-panel hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0 self-start sm:self-auto"
          >
            <span>Live Matches & Slip</span>
            <ArrowRight className="w-3.5 h-3.5 text-emerald-400" />
          </button>
        )}
      </div>

      {/* League Switcher */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-1 p-1 rounded-xl bg-theme-panel border border-theme overflow-x-auto custom-scrollbar">
          {CORE_LEAGUES.map((code) => {
            const meta = LEAGUES[code];
            const active = league === code;
            return (
              <button
                key={code}
                type="button"
                onClick={() => setLeague(code)}
                className={`inline-flex items-center gap-1.5 px-3 py-2 min-h-[38px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
                  active
                    ? 'bg-emerald-600 text-white'
                    : 'text-theme-secondary hover:text-theme-primary'
                }`}
              >
                <ClubBadge
                  name={meta.label}
                  code={meta.shortLabel}
                  primaryColor={meta.primaryColor}
                  accentColor={meta.accentColor}
                  logoUrl={meta.logoUrl}
                  size="xs"
                  variant="league"
                />
                <span>{meta.shortLabel}</span>
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2 text-xs text-theme-secondary opacity-80">
          <ClubBadge
            name={leagueMeta.label}
            code={leagueMeta.shortLabel}
            primaryColor={leagueMeta.primaryColor}
            accentColor={leagueMeta.accentColor}
            logoUrl={leagueMeta.logoUrl}
            size="xs"
            variant="league"
          />
          <span className="tabular">
            {pulse.label} · {pulse.matches} matches sampled
          </span>
        </div>
      </div>

      {/* Sub-navigation Tabs */}
      <nav
        aria-label="Football stats sections"
        className="flex items-center gap-1 border-b border-theme overflow-x-auto custom-scrollbar"
      >
        {TAB_ITEMS.map((tab) => {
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
            </button>
          );
        })}
      </nav>

      {/* SECTION 1: League Pulse & Overview */}
      {activeTab === 'overview' && (
        <div className="flex flex-col gap-5">
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
            {[
              { label: 'Goals / game', data: pulse.goalsPerGame },
              { label: 'Shots / game', data: pulse.shotsPerGame },
              { label: 'SOT / game', data: pulse.sotPerGame },
              { label: 'Corners / game', data: pulse.cornersPerGame },
            ].map((kpi) => {
              const diff = kpi.data.home - kpi.data.away;
              return (
                <div
                  key={kpi.label}
                  className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-1.5"
                >
                  <p className="text-xs text-theme-secondary opacity-75">{kpi.label}</p>
                  <p className="text-2xl font-bold tabular text-theme-primary">
                    {kpi.data.total.toFixed(2)}
                  </p>
                  <p className="text-xs tabular text-theme-secondary opacity-80">
                    H {kpi.data.home.toFixed(2)} · A {kpi.data.away.toFixed(2)}
                  </p>
                  <p className="text-xs tabular font-semibold text-emerald-400">
                    H/A diff +{diff.toFixed(2)}
                  </p>
                </div>
              );
            })}
          </div>

          <section className="rounded-2xl border border-theme bg-theme-panel p-4 sm:p-5 flex flex-col gap-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-base font-bold text-theme-primary">
                  Result Distribution & Market Rates
                </h2>
                <p className="text-xs tabular text-theme-secondary opacity-75 mt-0.5">
                  Home {pulse.resultSplit.home.toFixed(1)}% · Draw {pulse.resultSplit.draw.toFixed(1)}% · Away{' '}
                  {pulse.resultSplit.away.toFixed(1)}% · Over 2.5 {pulse.over25Pct.toFixed(1)}% · BTTS{' '}
                  {pulse.bttsPct.toFixed(1)}%
                </p>
              </div>
              <div className="flex items-center gap-1 p-1 rounded-lg bg-theme-secondary border border-theme self-start">
                {([
                  { id: 'home', label: 'Home' },
                  { id: 'away', label: 'Away' },
                  { id: 'defence', label: 'Defence' },
                ] as const).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setSplitTab(tab.id)}
                    className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                      splitTab === tab.id
                        ? 'bg-emerald-600 text-white'
                        : 'text-theme-secondary hover:text-theme-primary'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Stacked Result Distribution Bar */}
            <div>
              <div className="h-2.5 w-full rounded-full overflow-hidden flex bg-theme-secondary">
                <div
                  className="h-full bg-emerald-500"
                  style={{ width: `${pulse.resultSplit.home}%` }}
                  title={`Home wins ${pulse.resultSplit.home}%`}
                />
                <div
                  className="h-full bg-slate-500/60"
                  style={{ width: `${pulse.resultSplit.draw}%` }}
                  title={`Draws ${pulse.resultSplit.draw}%`}
                />
                <div
                  className="h-full bg-sky-500"
                  style={{ width: `${pulse.resultSplit.away}%` }}
                  title={`Away wins ${pulse.resultSplit.away}%`}
                />
              </div>
            </div>

            <div className="flex flex-col">
              {pulse.splits[splitTab].map((row, idx) => (
                <div
                  key={row.team.code}
                  className="py-3 flex items-center justify-between gap-3 text-sm border-b border-theme last:border-b-0"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <span className="tabular text-xs text-theme-secondary opacity-60 w-4 shrink-0">
                      {idx + 1}
                    </span>
                    <ClubBadge
                      name={row.team.name}
                      code={row.team.code}
                      primaryColor={row.team.primaryColor}
                      accentColor={row.team.accentColor}
                      logoUrl={row.team.logoUrl}
                      size="sm"
                    />
                    <span className="font-semibold text-theme-primary truncate">
                      {row.team.name}
                    </span>
                  </div>
                  <div className="text-right tabular shrink-0">
                    <span className="font-bold text-theme-primary">
                      {splitTab === 'defence' ? `${row.total} GA` : `${row.total} GF`}
                    </span>
                    <span className="text-xs text-theme-secondary opacity-70 ml-2">
                      {row.perGame.toFixed(2)}/g
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}

      {/* SECTION 2: Extended Sortable Standings Table */}
      {activeTab === 'table' && (
        <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
          <div className="p-4 sm:p-5 border-b border-theme flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-bold text-theme-primary">
                {pulse.label} Extended Table
              </h2>
              <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
                Click any column header to sort · SOT, SOTA, Corners & Under 2.5% rates
              </p>
            </div>
            <div className="flex items-center gap-3 text-[11px] text-theme-secondary opacity-80 flex-wrap">
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-xs bg-emerald-500" />
                UCL
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-xs bg-sky-500" />
                Europa
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-xs bg-amber-400" />
                Conference
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-xs bg-rose-500" />
                Relegation
              </span>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs sm:text-sm">
              <thead>
                <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                  <th className="py-3 pl-4 pr-2 font-semibold w-12">
                    <button
                      type="button"
                      onClick={() => toggleStandingsSort('pos')}
                      className="inline-flex items-center hover:text-theme-primary whitespace-nowrap"
                    >
                      #
                      <SortIndicator active={standingsSort.key === 'pos'} dir={standingsSort.dir} />
                    </button>
                  </th>
                  <th className="py-3 px-2 font-semibold">Club</th>
                  {(
                    [
                      { key: 'played', label: 'P' },
                      { key: 'sotFor', label: 'SOT' },
                      { key: 'sotAgainst', label: 'SOTA' },
                      { key: 'cornersFor', label: 'CRN' },
                      { key: 'under25Pct', label: 'U2.5%' },
                      { key: 'gd', label: 'GD' },
                      { key: 'pts', label: 'Pts' },
                    ] as const
                  ).map((col) => (
                    <th key={col.key} className="py-3 px-2 font-semibold text-right">
                      <button
                        type="button"
                        onClick={() => toggleStandingsSort(col.key)}
                        className="inline-flex items-center justify-end hover:text-theme-primary whitespace-nowrap"
                      >
                        {col.label}
                        <SortIndicator
                          active={standingsSort.key === col.key}
                          dir={standingsSort.dir}
                        />
                      </button>
                    </th>
                  ))}
                  <th className="py-3 pl-2 pr-4 font-semibold text-right hidden md:table-cell">
                    Last 5
                  </th>
                </tr>
              </thead>
              <tbody>
                {sortedStandings.map((row) => (
                  <tr
                    key={row.team.code}
                    className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors"
                  >
                    <td className="py-3 pl-4 pr-2 tabular font-semibold text-theme-secondary">
                      <span className="inline-flex items-center gap-2">
                        <span className={`w-1 h-4 rounded-full ${ZONE_BAR_CLASS[row.zone]}`} />
                        <span>{row.pos}</span>
                      </span>
                    </td>
                    <td className="py-3 px-2 font-semibold text-theme-primary">
                      <span className="inline-flex items-center gap-2 min-w-0">
                        <ClubBadge
                          name={row.team.name}
                          code={row.team.code}
                          primaryColor={row.team.primaryColor}
                          accentColor={row.team.accentColor}
                          logoUrl={row.team.logoUrl}
                          size="xs"
                        />
                        <span className="truncate">{row.team.name}</span>
                      </span>
                    </td>
                    <td className="py-3 px-2 text-right tabular text-theme-secondary">
                      {row.played}
                    </td>
                    <td className="py-3 px-2 text-right tabular text-theme-primary">
                      {row.sotFor}
                    </td>
                    <td className="py-3 px-2 text-right tabular text-theme-secondary">
                      {row.sotAgainst}
                    </td>
                    <td className="py-3 px-2 text-right tabular text-theme-secondary">
                      {row.cornersFor}
                    </td>
                    <td className="py-3 px-2 text-right tabular text-theme-secondary">
                      {row.under25Pct}%
                    </td>
                    <td className="py-3 px-2 text-right tabular text-theme-secondary">
                      {row.gd > 0 ? `+${row.gd}` : row.gd}
                    </td>
                    <td className="py-3 px-2 text-right tabular font-bold text-theme-primary">
                      {row.pts}
                    </td>
                    <td className="py-3 pl-2 pr-4 text-right hidden md:table-cell">
                      <span className="inline-flex items-center gap-1 tabular text-[11px] font-bold">
                        {row.form.map((res, i) => (
                          <span
                            key={i}
                            className={
                              res === 'W'
                                ? 'text-emerald-400'
                                : res === 'L'
                                ? 'text-rose-400'
                                : 'text-theme-secondary opacity-65'
                            }
                          >
                            {res}
                          </span>
                        ))}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* SECTION 3: Half-Time Split (1st Half vs 2nd Half) */}
      {activeTab === 'halftime' && (
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-bold text-theme-primary">
                Half-Time Split Records
              </h2>
              <p className="text-xs text-theme-secondary opacity-75">
                Compare first-half (0–45&apos;) vs second-half (46–90&apos;) standings to spot late-surge or fast-start clubs
              </p>
            </div>
            <div className="flex items-center gap-1 p-1 rounded-lg bg-theme-panel border border-theme self-start">
              {([
                { id: 'combined', label: 'Combined' },
                { id: 'home', label: 'Home' },
                { id: 'away', label: 'Away' },
              ] as const).map((v) => (
                <button
                  key={v.id}
                  type="button"
                  onClick={() => setHalfVenue(v.id)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                    halfVenue === v.id
                      ? 'bg-emerald-600 text-white'
                      : 'text-theme-secondary hover:text-theme-primary'
                  }`}
                >
                  {v.label}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
            <HalfTimeTable
              title="First Half Record"
              subtitle={`0–45' · ${halfVenue}`}
              rows={halfData.firstHalf[halfVenue]}
            />
            <HalfTimeTable
              title="Second Half Record"
              subtitle={`46–90' · ${halfVenue}`}
              rows={halfData.secondHalf[halfVenue]}
            />
          </div>
        </div>
      )}

      {/* SECTION 4: Discipline & Referees */}
      {activeTab === 'discipline' && (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5">
            <div className="rounded-2xl border border-theme bg-theme-panel p-4">
              <p className="text-xs text-theme-secondary opacity-75">Avg Fouls / match</p>
              <p className="text-2xl font-bold tabular text-theme-primary mt-1">
                {refSummary.avgFouls.toFixed(1)}
              </p>
            </div>
            <div className="rounded-2xl border border-theme bg-theme-panel p-4">
              <p className="text-xs text-theme-secondary opacity-75">Avg Yellow / match</p>
              <p className="text-2xl font-bold tabular text-amber-400 mt-1">
                {refSummary.avgYellow.toFixed(2)}
              </p>
            </div>
            <div className="rounded-2xl border border-theme bg-theme-panel p-4">
              <p className="text-xs text-theme-secondary opacity-75">Avg Red / match</p>
              <p className="text-2xl font-bold tabular text-rose-400 mt-1">
                {refSummary.avgRed.toFixed(2)}
              </p>
            </div>
            <div className="rounded-2xl border border-theme bg-theme-panel p-4">
              <p className="text-xs text-theme-secondary opacity-75">Total Cards</p>
              <p className="text-2xl font-bold tabular text-theme-primary mt-1">
                {refSummary.totalCards}
              </p>
            </div>
          </div>

          <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
            <div className="p-4 sm:p-5 border-b border-theme flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-base font-bold text-theme-primary">
                  Referee Discipline Averages
                </h2>
                <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
                  Click columns to rank strictness for booking and foul markets
                </p>
              </div>
              <div className="flex items-center gap-1 p-1 rounded-lg bg-theme-secondary border border-theme self-start">
                <button
                  type="button"
                  onClick={() => setRefShowAllLeagues(false)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                    !refShowAllLeagues
                      ? 'bg-emerald-600 text-white'
                      : 'text-theme-secondary hover:text-theme-primary'
                  }`}
                >
                  {leagueMeta.shortLabel}
                </button>
                <button
                  type="button"
                  onClick={() => setRefShowAllLeagues(true)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                    refShowAllLeagues
                      ? 'bg-emerald-600 text-white'
                      : 'text-theme-secondary hover:text-theme-primary'
                  }`}
                >
                  All Leagues
                </button>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-xs sm:text-sm">
                <thead>
                  <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                    <th className="py-3 pl-4 pr-2 font-semibold">
                      <button
                        type="button"
                        onClick={() => toggleRefSort('name')}
                        className="inline-flex items-center hover:text-theme-primary whitespace-nowrap"
                      >
                        Referee
                        <SortIndicator active={refSort.key === 'name'} dir={refSort.dir} />
                      </button>
                    </th>
                    <th className="py-3 px-2 font-semibold">League</th>
                    {(
                      [
                        { key: 'matches', label: 'Matches' },
                        { key: 'avgFouls', label: 'Avg Fouls' },
                        { key: 'avgYellow', label: 'Avg Y' },
                        { key: 'avgRed', label: 'Avg R' },
                        { key: 'totalYellow', label: 'Total Y' },
                        { key: 'totalRed', label: 'Total R' },
                      ] as const
                    ).map((col) => (
                      <th key={col.key} className="py-3 px-2 last:pr-4 font-semibold text-right">
                        <button
                          type="button"
                          onClick={() => toggleRefSort(col.key)}
                          className="inline-flex items-center justify-end hover:text-theme-primary whitespace-nowrap"
                        >
                          {col.label}
                          <SortIndicator active={refSort.key === col.key} dir={refSort.dir} />
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filteredReferees.map((ref) => (
                    <tr
                      key={ref.id}
                      className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors"
                    >
                      <td className="py-3 pl-4 pr-2 font-semibold text-theme-primary whitespace-nowrap">
                        {ref.name}
                      </td>
                      <td className="py-3 px-2 text-theme-secondary whitespace-nowrap">
                        {LEAGUES[ref.league].shortLabel}
                      </td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">
                        {ref.matches}
                      </td>
                      <td className="py-3 px-2 text-right tabular text-theme-primary font-semibold">
                        {ref.avgFouls.toFixed(1)}
                      </td>
                      <td className="py-3 px-2 text-right tabular text-amber-400 font-semibold">
                        {ref.avgYellow.toFixed(2)}
                      </td>
                      <td className="py-3 px-2 text-right tabular text-rose-400 font-semibold">
                        {ref.avgRed.toFixed(2)}
                      </td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">
                        {ref.totalYellow}
                      </td>
                      <td className="py-3 pl-2 pr-4 text-right tabular text-theme-secondary">
                        {ref.totalRed}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
};
