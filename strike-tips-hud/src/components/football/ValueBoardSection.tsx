import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronUp, Copy, Lock } from 'lucide-react';
import { ClubBadge } from './ClubBadge';
import { EventMarketsBoard } from './EventMarketsBoard';
import { ModelFairMarketsPanel, UnavailablePropsNote } from './ModelFairMarketsPanel';
import {
  LEAGUES,
  formatEventMarketTitle,
  formatOdds,
  type OddsFormat,
  type SampleFixture,
  type SlipMarketKey,
  type ValueEdgeCategory,
  type ValueEdgeEntry,
} from './sampleData';

type QualityFilter = 'calibrated' | 'all';
type MarketGroupFilter = 'all' | ValueEdgeCategory;

interface ValueBoardSectionProps {
  fixtures: SampleFixture[];
  oddsFormat: OddsFormat;
  previewPro: boolean;
  onOpenMatchCenter: (fixtureId: string) => void;
  isSelectionActive?: (fixtureId: string, marketKey: SlipMarketKey) => boolean;
  onToggleSelection?: (
    fixture: SampleFixture,
    marketKey: SlipMarketKey,
    marketLabel: string,
    odds: number,
  ) => void;
}

function marketGroup(key: string): ValueEdgeCategory {
  if (key === '1' || key === 'X' || key === '2') return '1x2';
  if (key === '1X' || key === '12' || key === 'X2') return 'double_chance';
  if (key === 'BTTS Y' || key === 'BTTS N') return 'btts';
  if (key.startsWith('DNB') || key.endsWith('CS')) return 'dnb_teams';
  if (key.includes('&')) return 'combos';
  return 'goals';
}

function resolveFixturePick(
  fixture: SampleFixture,
  marketFilter: MarketGroupFilter,
): ValueEdgeEntry | null {
  const edges = fixture.edges ?? [];
  const bestMargin =
    edges.find((e) => e.marketKey === fixture.bestMarket)?.bookMarginPct ?? null;
  if (marketFilter === 'all') {
    if (fixture.bestEdgePct > 0 && fixture.bestBookOdds > 1) {
      return {
        marketKey: fixture.bestMarket,
        category: marketGroup(fixture.bestMarket),
        bookOdds: fixture.bestBookOdds,
        bookMarginPct: bestMargin,
        fairOdds: fixture.bestFairOdds,
        fairProb: fixture.bestFairProb,
        edgePct: fixture.bestEdgePct,
        kellyPct: fixture.kellyPct,
        outlierFlag: Boolean(fixture.modelMeta?.outlierFlag),
      };
    }
    const top = edges.find((e) => e.edgePct > 0 && e.bookOdds > 1);
    return top ?? null;
  }

  const matched = edges.find(
    (e) => e.category === marketFilter && e.edgePct > 0 && e.bookOdds > 1,
  );
  if (matched) return matched;

  if (
    fixture.bestEdgePct > 0 &&
    fixture.bestBookOdds > 1 &&
    marketGroup(fixture.bestMarket) === marketFilter
  ) {
    return {
      marketKey: fixture.bestMarket,
      category: marketFilter,
      bookOdds: fixture.bestBookOdds,
      bookMarginPct: bestMargin,
      fairOdds: fixture.bestFairOdds,
      fairProb: fixture.bestFairProb,
      edgePct: fixture.bestEdgePct,
      kellyPct: fixture.kellyPct,
      outlierFlag: Boolean(fixture.modelMeta?.outlierFlag),
    };
  }
  return null;
}

function hasBookPrice(pick: ValueEdgeEntry): boolean {
  return Number.isFinite(pick.bookOdds) && pick.bookOdds > 1;
}

function isFlaggedPick(fixture: SampleFixture, pick: ValueEdgeEntry): boolean {
  if (fixture.modelMeta && fixture.modelMeta.strengthQuality !== 'matched_both') return true;
  if (pick.outlierFlag) return true;
  return pick.edgePct >= 15;
}

function pickFlagLabel(fixture: SampleFixture, pick: ValueEdgeEntry): string | null {
  const meta = fixture.modelMeta;
  if (meta?.strengthQuality === 'unmatched') return 'Unmatched';
  if (meta?.strengthQuality === 'partial') return 'Partial match';
  if (pick.outlierFlag || pick.edgePct >= 15) return 'Outlier — verify';
  return null;
}

function isHighValueEdge(
  pick: ValueEdgeEntry,
  locked: boolean,
  flagged: string | null,
): boolean {
  return !locked && !flagged && pick.edgePct >= 8;
}

function formatShareSummary(
  fixture: SampleFixture,
  pick: ValueEdgeEntry,
  oddsFormat: OddsFormat,
  flagged: string | null,
): string {
  const league = LEAGUES[fixture.league].shortLabel;
  const lines: string[] = [
    `${league} | ${fixture.home.name} vs ${fixture.away.name}`,
    fixture.kickoff ? `Kickoff: ${fixture.kickoff}` : '',
    `Pick: ${pick.marketKey} | Book ${formatOdds(pick.bookOdds, oddsFormat)}${typeof pick.bookMarginPct === 'number' ? ` (Mkt margin ${pick.bookMarginPct.toFixed(1)}%)` : ''} vs Fair ${formatOdds(pick.fairOdds, oddsFormat)} (${Math.round(pick.fairProb * 100)}%)`,
    `Edge: +${pick.edgePct.toFixed(1)}% | Kelly: ${pick.kellyPct.toFixed(1)}% | ${flagged ? `Status: ${flagged}` : 'Calibrated'}`,
  ];
  if (fixture.modelMeta) {
    lines.push(
      `Model xG: ${fixture.modelMeta.lambdaHome.toFixed(2)} - ${fixture.modelMeta.lambdaAway.toFixed(2)} (Lg avg ${fixture.modelMeta.leagueAvgGoals.toFixed(2)})`,
    );
  }
  const topScore = fixture.modelMarkets?.correctScores?.[0];
  if (topScore?.fairOdds) {
    lines.push(
      `Top Score: ${topScore.score} @ ${formatOdds(topScore.fairOdds, oddsFormat)} (${Math.round(topScore.prob * 100)}%)`,
    );
  }
  return lines.filter(Boolean).join('\n');
}

async function copyTextWithFallback(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to textarea fallback (e.g., restricted iframe contexts).
    }
  }
  if (typeof document === 'undefined') return false;
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.className = 'fixed top-0 left-0 opacity-0 pointer-events-none';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

const EdgeValueBadge: React.FC<{
  edgePct: number;
  locked: boolean;
  flagged: string | null;
  highValue: boolean;
}> = ({ edgePct, locked, flagged, highValue }) => {
  if (locked) {
    return (
      <span className="inline-flex items-center gap-1 text-xs font-semibold text-amber-400">
        <Lock className="w-3 h-3" />Pro
      </span>
    );
  }
  if (highValue) {
    return (
      <span
        className="relative inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md border border-emerald-400/50 bg-emerald-500/15 text-emerald-300 font-bold tabular text-xs shadow-[0_0_14px_rgba(16,185,129,0.45)] animate-pulse motion-reduce:animate-none"
        title="High-value calibrated edge (≥8%)"
      >
        <span className="relative flex h-1.5 w-1.5 shrink-0" aria-hidden="true">
          <span className="absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75 animate-ping motion-reduce:animate-none" />
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-emerald-300" />
        </span>
        +{edgePct.toFixed(1)}%
      </span>
    );
  }
  return (
    <span className={`font-bold tabular text-xs ${flagged ? 'text-amber-300' : 'text-emerald-400'}`}>
      +{edgePct.toFixed(1)}%
    </span>
  );
};

export const ValueBoardSection: React.FC<ValueBoardSectionProps> = ({
  fixtures,
  oddsFormat,
  previewPro,
  onOpenMatchCenter,
  isSelectionActive,
  onToggleSelection,
}) => {
  const [qualityFilter, setQualityFilter] = useState<QualityFilter>('calibrated');
  const [marketFilter, setMarketFilter] = useState<MarketGroupFilter>('all');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const handleCopy = async (
    fixture: SampleFixture,
    pick: ValueEdgeEntry,
    flagged: string | null,
  ) => {
    const text = formatShareSummary(fixture, pick, oddsFormat, flagged);
    const ok = await copyTextWithFallback(text);
    if (!ok) return;
    setCopiedId(fixture.id);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopiedId(null), 1800);
  };

  const marketMatchedRows = useMemo(() => {
    const rows: Array<{ fixture: SampleFixture; pick: ValueEdgeEntry }> = [];
    for (const f of fixtures) {
      const pick = resolveFixturePick(f, marketFilter);
      if (pick) rows.push({ fixture: f, pick });
    }
    rows.sort((a, b) => b.pick.edgePct - a.pick.edgePct);
    return rows;
  }, [fixtures, marketFilter]);

  const calibratedCount = useMemo(
    () => marketMatchedRows.filter((r) => !isFlaggedPick(r.fixture, r.pick)).length,
    [marketMatchedRows],
  );
  const flaggedCount = marketMatchedRows.length - calibratedCount;

  const displayedRows = useMemo(() => {
    if (qualityFilter === 'all') return marketMatchedRows;
    return marketMatchedRows.filter((r) => !isFlaggedPick(r.fixture, r.pick));
  }, [marketMatchedRows, qualityFilter]);

  const toggleExpand = (id: string) => setExpandedId((prev) => (prev === id ? null : id));

  return (
    <div className="flex flex-col gap-4 pb-24 sm:pb-6">
      <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
        {/* Header + Filters */}
        <div className="px-4 sm:px-5 py-4 border-b border-theme flex flex-col gap-3">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <h2 className="text-base font-bold text-theme-primary">Value Board</h2>
              <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
                Live Betway odds vs calculated Dixon-Coles fair odds across 1X2, Double Chance, Goals, BTTS, DNB, Clean Sheets &amp; Combos · click Book odds to add to slip
              </p>
            </div>
            {!previewPro && (
              <span className="self-start text-[11px] font-semibold px-2.5 py-1 rounded-md border border-amber-500/30 bg-amber-500/10 text-amber-300 whitespace-nowrap shrink-0">
                Pro preview mode off
              </span>
            )}
          </div>

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-1 p-1 rounded-xl bg-theme-secondary border border-theme w-fit max-w-full overflow-x-auto">
              <button
                type="button"
                onClick={() => setQualityFilter('calibrated')}
                className={`px-3 py-1.5 min-h-[34px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
                  qualityFilter === 'calibrated'
                    ? 'bg-emerald-600 text-white'
                    : 'text-theme-secondary hover:text-theme-primary'
                }`}
              >
                Calibrated ({calibratedCount})
              </button>
              <button
                type="button"
                onClick={() => setQualityFilter('all')}
                className={`px-3 py-1.5 min-h-[34px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
                  qualityFilter === 'all'
                    ? 'bg-emerald-600 text-white'
                    : 'text-theme-secondary hover:text-theme-primary'
                }`}
              >
                All incl. flagged ({marketMatchedRows.length})
              </button>
            </div>

            <div className="flex items-center gap-1 flex-wrap">
              {([
                { id: 'all', label: 'All' },
                { id: '1x2', label: '1X2' },
                { id: 'double_chance', label: 'Double Chance' },
                { id: 'goals', label: 'Goals' },
                { id: 'btts', label: 'BTTS' },
                { id: 'dnb_teams', label: 'DNB / Teams' },
                { id: 'combos', label: 'Combos' },
              ] as const).map((chip) => (
                <button
                  key={chip.id}
                  type="button"
                  onClick={() => setMarketFilter(chip.id)}
                  className={`px-2.5 py-1.5 min-h-[32px] text-xs font-semibold rounded-lg border transition-colors whitespace-nowrap shrink-0 ${
                    marketFilter === chip.id
                      ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                      : 'border-theme bg-theme-secondary text-theme-secondary hover:text-theme-primary'
                  }`}
                >
                  {chip.label}
                </button>
              ))}
            </div>
          </div>

          <p className="text-[11px] text-theme-secondary opacity-75">
            Bookings (cards), Corners, and Player Specials are live Betway prices inside <span className="font-semibold text-theme-primary">Fair &amp; Markets</span> with per-market margins where the quoted book is complete (clickable to Slip) without fake Fair odds.
          </p>

          {flaggedCount > 0 && qualityFilter === 'calibrated' && (
            <p className="text-[11px] text-amber-300/90">
              {flaggedCount} {flaggedCount === 1 ? 'fixture' : 'fixtures'} flagged as unmatched/partial standings or ≥15% outlier edge and hidden from Calibrated view. Switch to <span className="font-semibold">All incl. flagged</span> to inspect.
            </p>
          )}
        </div>

        {displayedRows.length === 0 ? (
          <div className="px-4 py-10 text-center flex flex-col items-center gap-3">
            <p className="text-sm font-semibold text-theme-primary">
              {marketMatchedRows.length === 0
                ? 'No priced value edges for this market filter right now.'
                : 'No calibrated edges match this filter.'}
            </p>
            <p className="text-xs text-theme-secondary opacity-75">
              {qualityFilter === 'calibrated' && flaggedCount > 0
                ? 'All current raw edges here are flagged as partial/unmatched or ≥15% outliers.'
                : 'This is honest — only real bookmaker prices matched against the Dixon-Coles grid appear here.'}
            </p>
            {qualityFilter === 'calibrated' && flaggedCount > 0 && (
              <button
                type="button"
                onClick={() => setQualityFilter('all')}
                className="px-3.5 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors"
              >
                Show flagged ({flaggedCount})
              </button>
            )}
          </div>
        ) : (
          <>
            {/* Mobile: Responsive stacked Value cards (real club + league badges, zero overlap) */}
            <div className="md:hidden divide-y divide-theme">
              {displayedRows.map(({ fixture, pick }) => {
                const locked = !previewPro && !fixture.isFreePick && pick.edgePct >= 8;
                const flagged = pickFlagLabel(fixture, pick);
                const isExpanded = expandedId === fixture.id;
                const leagueMeta = LEAGUES[fixture.league];
                const bookSelected = Boolean(isSelectionActive?.(fixture.id, pick.marketKey));
                return (
                  <article key={`${fixture.id}-${pick.marketKey}`} className="p-4 flex flex-col gap-3">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-1.5 min-w-0 text-theme-secondary">
                        <ClubBadge
                          name={leagueMeta.label}
                          code={leagueMeta.shortLabel}
                          primaryColor={leagueMeta.primaryColor}
                          accentColor={leagueMeta.accentColor}
                          logoUrl={leagueMeta.logoUrl}
                          size="xs"
                          variant="league"
                        />
                        <span className="font-semibold whitespace-nowrap shrink-0">{leagueMeta.shortLabel}</span>
                        <span className="opacity-50">·</span>
                        <span className="truncate tabular opacity-75">{fixture.kickoff}</span>
                      </div>
                      <span className="font-bold text-theme-primary whitespace-nowrap shrink-0">
                        {pick.marketKey}
                      </span>
                    </div>

                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap text-sm font-bold text-theme-primary leading-snug">
                        <span className="inline-flex items-center gap-1.5 min-w-0">
                          <ClubBadge
                            name={fixture.home.name}
                            code={fixture.home.code}
                            primaryColor={fixture.home.primaryColor}
                            accentColor={fixture.home.accentColor}
                            logoUrl={fixture.home.logoUrl}
                            size="xs"
                          />
                          <span className="truncate">{fixture.home.name}</span>
                        </span>
                        <span className="font-normal text-theme-secondary opacity-65 text-xs">vs</span>
                        <span className="inline-flex items-center gap-1.5 min-w-0">
                          <ClubBadge
                            name={fixture.away.name}
                            code={fixture.away.code}
                            primaryColor={fixture.away.primaryColor}
                            accentColor={fixture.away.accentColor}
                            logoUrl={fixture.away.logoUrl}
                            size="xs"
                          />
                          <span className="truncate">{fixture.away.name}</span>
                        </span>
                      </div>
                      {flagged && (
                        <p className="text-[11px] font-semibold text-amber-300 mt-1">
                          {flagged}
                          {fixture.modelMeta?.qualityNote ? ` · ${fixture.modelMeta.qualityNote}` : ''}
                        </p>
                      )}
                    </div>

                    <div className="grid grid-cols-4 gap-2 pt-2 border-t border-theme/70 tabular text-center items-center">
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Book</p>
                        {!hasBookPrice(pick) ? (
                          <p className="text-[10px] font-semibold text-theme-secondary opacity-70 mt-0.5">
                            No Betway price
                          </p>
                        ) : !locked && onToggleSelection ? (
                          <button
                            type="button"
                            onClick={() => onToggleSelection(fixture, pick.marketKey, pick.marketKey, pick.bookOdds)}
                            aria-pressed={bookSelected}
                            title={bookSelected ? 'Remove from slip' : `Add ${pick.marketKey} @ ${pick.bookOdds.toFixed(2)} to slip`}
                            className={`mt-0.5 px-2 py-0.5 rounded-md border text-xs font-bold transition-colors ${
                              bookSelected
                                ? 'border-emerald-500 bg-emerald-500/20 text-emerald-300'
                                : 'border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/50'
                            }`}
                          >
                            {formatOdds(pick.bookOdds, oddsFormat)}
                          </button>
                        ) : (
                          <p className="text-xs font-semibold text-theme-primary mt-0.5">
                            {locked ? '—' : formatOdds(pick.bookOdds, oddsFormat)}
                          </p>
                        )}
                        {hasBookPrice(pick) && typeof pick.bookMarginPct === 'number' && (
                          <p className="text-[9px] text-theme-secondary opacity-65 mt-0.5 whitespace-nowrap">
                            Mkt {pick.bookMarginPct.toFixed(1)}%
                          </p>
                        )}
                      </div>
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Fair</p>
                        <p className="text-xs font-semibold text-theme-primary mt-0.5">
                          {locked ? '—' : formatOdds(pick.fairOdds, oddsFormat)}
                        </p>
                      </div>
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Edge</p>
                        <div className="mt-0.5 flex justify-center">
                          {hasBookPrice(pick) ? (
                            <EdgeValueBadge
                              edgePct={pick.edgePct}
                              locked={locked}
                              flagged={flagged}
                              highValue={isHighValueEdge(pick, locked, flagged)}
                            />
                          ) : (
                            <span className="text-[10px] text-theme-secondary opacity-70">No price</span>
                          )}
                        </div>
                      </div>
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Kelly</p>
                        <p className="text-xs font-semibold text-theme-primary mt-0.5">
                          {locked ? '—' : `${pick.kellyPct.toFixed(1)}%`}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => toggleExpand(fixture.id)}
                          aria-expanded={isExpanded}
                          className={`inline-flex items-center gap-1 px-3 py-2 min-h-[38px] rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
                            isExpanded
                              ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                              : 'border-theme bg-theme-secondary hover:border-emerald-500/40 text-theme-primary'
                          }`}
                        >
                          {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                          <span>Fair &amp; Markets</span>
                        </button>
                        <button
                          type="button"
                          disabled={locked}
                          onClick={() => void handleCopy(fixture, pick, flagged)}
                          aria-label={`Copy prediction for ${fixture.home.name} vs ${fixture.away.name}`}
                          title={locked ? 'Unlock Pro to copy this prediction' : 'Copy formatted prediction & fair odds'}
                          className={`inline-flex items-center gap-1 px-2.5 py-2 min-h-[38px] rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
                            locked
                              ? 'border-theme bg-theme-secondary/50 text-theme-secondary opacity-45 cursor-not-allowed'
                              : copiedId === fixture.id
                              ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                              : 'border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/40'
                          }`}
                        >
                          {copiedId === fixture.id ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                          <span>{copiedId === fixture.id ? 'Copied' : 'Copy'}</span>
                        </button>
                      </div>
                      <button
                        type="button"
                        onClick={() => onOpenMatchCenter(fixture.id)}
                        className="px-3.5 py-2 min-h-[38px] rounded-lg border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0"
                      >
                        Match Center
                      </button>
                    </div>

                    {isExpanded && (
                      <div className="pt-3 border-t border-theme flex flex-col gap-4">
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
                    )}
                  </article>
                );
              })}
            </div>

            {/* Desktop: Clean fixed-spacing table with real league + club badges */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                    <th className="py-3 pl-5 pr-3 font-semibold">Match</th>
                    <th className="py-3 px-3 font-semibold whitespace-nowrap">Market</th>
                    <th className="py-3 px-3 font-semibold text-right whitespace-nowrap">Book</th>
                    <th className="py-3 px-3 font-semibold text-right whitespace-nowrap">Fair</th>
                    <th className="py-3 px-3 font-semibold text-right whitespace-nowrap">Edge</th>
                    <th className="py-3 px-3 font-semibold text-right whitespace-nowrap">Kelly</th>
                    <th className="py-3 px-3 font-semibold whitespace-nowrap">Status</th>
                    <th className="py-3 pl-3 pr-5 font-semibold text-right whitespace-nowrap">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {displayedRows.map(({ fixture, pick }) => {
                    const locked = !previewPro && !fixture.isFreePick && pick.edgePct >= 8;
                    const flagged = pickFlagLabel(fixture, pick);
                    const isExpanded = expandedId === fixture.id;
                    const leagueMeta = LEAGUES[fixture.league];
                    const bookSelected = Boolean(isSelectionActive?.(fixture.id, pick.marketKey));
                    return (
                      <React.Fragment key={`${fixture.id}-${pick.marketKey}`}>
                        <tr className="border-b border-theme last:border-b-0 hover:bg-theme-secondary/60 transition-colors">
                          <td className="py-3.5 pl-5 pr-3 min-w-[290px]">
                            <div className="flex items-center gap-2 min-w-0">
                              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-theme-secondary opacity-85 whitespace-nowrap shrink-0">
                                <ClubBadge
                                  name={leagueMeta.label}
                                  code={leagueMeta.shortLabel}
                                  primaryColor={leagueMeta.primaryColor}
                                  accentColor={leagueMeta.accentColor}
                                  logoUrl={leagueMeta.logoUrl}
                                  size="xs"
                                  variant="league"
                                />
                                <span>{leagueMeta.shortLabel}</span>
                              </span>
                              <span className="inline-flex items-center gap-1.5 font-semibold text-theme-primary min-w-0">
                                <ClubBadge
                                  name={fixture.home.name}
                                  code={fixture.home.code}
                                  primaryColor={fixture.home.primaryColor}
                                  accentColor={fixture.home.accentColor}
                                  logoUrl={fixture.home.logoUrl}
                                  size="xs"
                                />
                                <span className="truncate">{fixture.home.name}</span>
                              </span>
                              <span className="opacity-50 font-normal text-xs shrink-0">vs</span>
                              <span className="inline-flex items-center gap-1.5 font-semibold text-theme-primary min-w-0">
                                <ClubBadge
                                  name={fixture.away.name}
                                  code={fixture.away.code}
                                  primaryColor={fixture.away.primaryColor}
                                  accentColor={fixture.away.accentColor}
                                  logoUrl={fixture.away.logoUrl}
                                  size="xs"
                                />
                                <span className="truncate">{fixture.away.name}</span>
                              </span>
                            </div>
                            <p className="text-[11px] text-theme-secondary opacity-65 mt-0.5 tabular">
                              {fixture.kickoff}
                              {fixture.modelMeta ? ` · xG ${fixture.modelMeta.lambdaHome.toFixed(2)}–${fixture.modelMeta.lambdaAway.toFixed(2)}` : ''}
                            </p>
                          </td>
                          <td className="py-3.5 px-3 font-semibold text-theme-primary whitespace-nowrap">
                            {pick.marketKey}
                          </td>
                          <td className="py-3.5 px-3 text-right tabular whitespace-nowrap">
                            {!hasBookPrice(pick) ? (
                              <span className="text-xs font-semibold text-theme-secondary opacity-70">
                                No Betway price
                              </span>
                            ) : locked ? (
                              <span className="text-theme-secondary opacity-50">—</span>
                            ) : onToggleSelection ? (
                              <button
                                type="button"
                                onClick={() => onToggleSelection(fixture, pick.marketKey, pick.marketKey, pick.bookOdds)}
                                aria-pressed={bookSelected}
                                title={bookSelected ? 'Remove from slip' : `Add ${pick.marketKey} @ ${pick.bookOdds.toFixed(2)} to slip`}
                                className={`px-2 py-1 rounded-md border text-xs font-bold tabular transition-colors ${
                                  bookSelected
                                    ? 'border-emerald-500 bg-emerald-500/20 text-emerald-300'
                                    : 'border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/50'
                                }`}
                              >
                                {formatOdds(pick.bookOdds, oddsFormat)}
                              </button>
                            ) : (
                              formatOdds(pick.bookOdds, oddsFormat)
                            )}
                            {hasBookPrice(pick) && typeof pick.bookMarginPct === 'number' && (
                              <p className="text-[10px] text-theme-secondary opacity-65 mt-0.5">
                                Mkt {pick.bookMarginPct.toFixed(1)}%
                              </p>
                            )}
                          </td>
                          <td className="py-3.5 px-3 text-right tabular whitespace-nowrap">
                            {locked ? <span className="text-theme-secondary opacity-50">—</span> : formatOdds(pick.fairOdds, oddsFormat)}
                          </td>
                          <td className="py-3.5 px-3 text-right whitespace-nowrap">
                            {hasBookPrice(pick) ? (
                              <EdgeValueBadge
                                edgePct={pick.edgePct}
                                locked={locked}
                                flagged={flagged}
                                highValue={isHighValueEdge(pick, locked, flagged)}
                              />
                            ) : (
                              <span className="text-[11px] text-theme-secondary opacity-70">No price</span>
                            )}
                          </td>
                          <td className="py-3.5 px-3 text-right tabular text-theme-primary whitespace-nowrap">
                            {locked ? '—' : `${pick.kellyPct.toFixed(1)}%`}
                          </td>
                          <td className="py-3.5 px-3 whitespace-nowrap text-xs">
                            {flagged ? (
                              <span className="text-amber-300 font-semibold" title={fixture.modelMeta?.qualityNote || flagged}>
                                {flagged}
                              </span>
                            ) : (
                              <span className="text-emerald-400 opacity-85 font-semibold">Calibrated</span>
                            )}
                          </td>
                          <td className="py-3.5 pl-3 pr-5 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              <button
                                type="button"
                                disabled={locked}
                                onClick={() => void handleCopy(fixture, pick, flagged)}
                                aria-label={`Copy prediction for ${fixture.home.name} vs ${fixture.away.name}`}
                                title={locked ? 'Unlock Pro to copy this prediction' : 'Copy formatted prediction & fair odds'}
                                className={`inline-flex items-center gap-1 px-2.5 py-2 min-h-[36px] rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap ${
                                  locked
                                    ? 'border-theme bg-theme-secondary/50 text-theme-secondary opacity-45 cursor-not-allowed'
                                    : copiedId === fixture.id
                                    ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                                    : 'border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/40'
                                }`}
                              >
                                {copiedId === fixture.id ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                                <span>{copiedId === fixture.id ? 'Copied' : 'Copy'}</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => toggleExpand(fixture.id)}
                                aria-expanded={isExpanded}
                                className={`inline-flex items-center gap-1 px-2.5 py-2 min-h-[36px] rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap ${
                                  isExpanded
                                    ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                                    : 'border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/40'
                                }`}
                              >
                                {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                                <span>Fair &amp; Markets</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => onOpenMatchCenter(fixture.id)}
                                className="px-3 py-2 min-h-[36px] rounded-lg border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap"
                              >
                                Match Center
                              </button>
                            </div>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr className="border-b border-theme bg-theme-secondary/35">
                            <td colSpan={8} className="px-5 py-4">
                              <div className="flex flex-col gap-4">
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
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>

      <UnavailablePropsNote />
    </div>
  );
};
