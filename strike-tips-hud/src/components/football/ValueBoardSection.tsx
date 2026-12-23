import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronUp, Copy, Lock } from 'lucide-react';
import { ClubBadge } from './ClubBadge';
import { EventMarketsBoard } from './EventMarketsBoard';
import { ModelFairMarketsPanel, UnavailablePropsNote } from './ModelFairMarketsPanel';
import {
  LEAGUES,
  formatOdds,
  type FootballMarketKey,
  type OddsFormat,
  type SampleFixture,
} from './sampleData';

type QualityFilter = 'calibrated' | 'all';
type MarketGroupFilter = 'all' | '1x2' | 'goals' | 'btts';

interface ValueBoardSectionProps {
  fixtures: SampleFixture[];
  oddsFormat: OddsFormat;
  previewPro: boolean;
  onOpenMatchCenter: (fixtureId: string) => void;
}

function marketGroup(key: FootballMarketKey): Exclude<MarketGroupFilter, 'all'> {
  if (key === '1' || key === 'X' || key === '2') return '1x2';
  if (key === 'O2.5' || key === 'U2.5') return 'goals';
  return 'btts';
}

function isFlaggedFixture(fixture: SampleFixture): boolean {
  if (fixture.modelMeta?.outlierFlag) return true;
  if (fixture.modelMeta && fixture.modelMeta.strengthQuality !== 'matched_both') return true;
  return fixture.bestEdgePct >= 15;
}

function flagLabel(fixture: SampleFixture): string | null {
  const meta = fixture.modelMeta;
  if (meta?.strengthQuality === 'unmatched') return 'Unmatched';
  if (meta?.strengthQuality === 'partial') return 'Partial match';
  if (meta?.outlierFlag || fixture.bestEdgePct >= 15) return 'Outlier — verify';
  return null;
}

function isHighValueEdge(
  fixture: SampleFixture,
  locked: boolean,
  flagged: string | null,
): boolean {
  return !locked && !flagged && fixture.bestEdgePct >= 8;
}

function formatShareSummary(
  fixture: SampleFixture,
  oddsFormat: OddsFormat,
  flagged: string | null,
): string {
  const league = LEAGUES[fixture.league].shortLabel;
  const lines: string[] = [
    `${league} | ${fixture.home.name} vs ${fixture.away.name}`,
    fixture.kickoff ? `Kickoff: ${fixture.kickoff}` : '',
    `Pick: ${fixture.bestMarket} | Book ${formatOdds(fixture.bestBookOdds, oddsFormat)} vs Fair ${formatOdds(fixture.bestFairOdds, oddsFormat)} (${Math.round(fixture.bestFairProb * 100)}%)`,
    `Edge: +${fixture.bestEdgePct.toFixed(1)}% | Kelly: ${fixture.kellyPct.toFixed(1)}% | ${flagged ? `Status: ${flagged}` : 'Calibrated'}`,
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

  const handleCopy = async (fixture: SampleFixture, flagged: string | null) => {
    const text = formatShareSummary(fixture, oddsFormat, flagged);
    const ok = await copyTextWithFallback(text);
    if (!ok) return;
    setCopiedId(fixture.id);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopiedId(null), 1800);
  };

  const positiveFixtures = useMemo(
    () =>
      [...fixtures]
        .filter((f) => f.bestEdgePct > 0)
        .sort((a, b) => b.bestEdgePct - a.bestEdgePct),
    [fixtures],
  );

  const calibratedCount = useMemo(
    () => positiveFixtures.filter((f) => !isFlaggedFixture(f)).length,
    [positiveFixtures],
  );
  const flaggedCount = positiveFixtures.length - calibratedCount;

  const displayedFixtures = useMemo(() => {
    return positiveFixtures.filter((f) => {
      if (qualityFilter === 'calibrated' && isFlaggedFixture(f)) return false;
      if (marketFilter !== 'all' && marketGroup(f.bestMarket) !== marketFilter) return false;
      return true;
    });
  }, [positiveFixtures, qualityFilter, marketFilter]);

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
                Live market prices vs calibrated Dixon-Coles fair odds (empirical-Bayes shrunk standings)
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
                All incl. flagged ({positiveFixtures.length})
              </button>
            </div>

            <div className="flex items-center gap-1 flex-wrap">
              {([
                { id: 'all', label: 'All' },
                { id: '1x2', label: '1X2' },
                { id: 'goals', label: 'Goals' },
                { id: 'btts', label: 'BTTS' },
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

          {flaggedCount > 0 && qualityFilter === 'calibrated' && (
            <p className="text-[11px] text-amber-300/90">
              {flaggedCount} {flaggedCount === 1 ? 'fixture' : 'fixtures'} flagged as unmatched/partial standings or ≥15% outlier edge and hidden from Calibrated view. Switch to <span className="font-semibold">All incl. flagged</span> to inspect.
            </p>
          )}
        </div>

        {displayedFixtures.length === 0 ? (
          <div className="px-4 py-10 text-center flex flex-col items-center gap-3">
            <p className="text-sm font-semibold text-theme-primary">
              {positiveFixtures.length === 0
                ? 'No priced value edges right now.'
                : 'No calibrated edges match this filter.'}
            </p>
            <p className="text-xs text-theme-secondary opacity-75">
              {qualityFilter === 'calibrated' && flaggedCount > 0
                ? 'All current raw edges are flagged as partial/unmatched or ≥15% outliers.'
                : 'This is honest — no fake picks.'}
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
            {/* Mobile: Responsive stacked Value cards (zero horizontal scroll or overlap) */}
            <div className="md:hidden divide-y divide-theme">
              {displayedFixtures.map((fixture) => {
                const locked = !previewPro && !fixture.isFreePick && fixture.bestEdgePct >= 8;
                const flagged = flagLabel(fixture);
                const isExpanded = expandedId === fixture.id;
                const leagueMeta = LEAGUES[fixture.league];
                return (
                  <article key={fixture.id} className="p-4 flex flex-col gap-3">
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
                        {fixture.bestMarket}
                      </span>
                    </div>

                    <div className="min-w-0">
                      <p className="text-sm font-bold text-theme-primary leading-snug">
                        {fixture.home.name}{' '}
                        <span className="font-normal text-theme-secondary opacity-65">vs</span>{' '}
                        {fixture.away.name}
                      </p>
                      {flagged && (
                        <p className="text-[11px] font-semibold text-amber-300 mt-1">
                          {flagged}
                          {fixture.modelMeta?.qualityNote ? ` · ${fixture.modelMeta.qualityNote}` : ''}
                        </p>
                      )}
                    </div>

                    <div className="grid grid-cols-4 gap-2 pt-2 border-t border-theme/70 tabular text-center">
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Book</p>
                        <p className="text-xs font-semibold text-theme-primary mt-0.5">
                          {locked ? '—' : formatOdds(fixture.bestBookOdds, oddsFormat)}
                        </p>
                      </div>
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Fair</p>
                        <p className="text-xs font-semibold text-theme-primary mt-0.5">
                          {locked ? '—' : formatOdds(fixture.bestFairOdds, oddsFormat)}
                        </p>
                      </div>
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Edge</p>
                        <div className="mt-0.5 flex justify-center">
                          <EdgeValueBadge
                            edgePct={fixture.bestEdgePct}
                            locked={locked}
                            flagged={flagged}
                            highValue={isHighValueEdge(fixture, locked, flagged)}
                          />
                        </div>
                      </div>
                      <div>
                        <p className="text-[10px] text-theme-secondary opacity-65">Kelly</p>
                        <p className="text-xs font-semibold text-theme-primary mt-0.5">
                          {locked ? '—' : `${fixture.kellyPct.toFixed(1)}%`}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => toggleExpand(fixture.id)}
                          className="inline-flex items-center gap-1 px-3 py-2 min-h-[38px] rounded-lg border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0"
                        >
                          {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                          <span>Model Fair</span>
                        </button>
                        <button
                          type="button"
                          disabled={locked}
                          onClick={() => void handleCopy(fixture, flagged)}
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
                          />
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>

            {/* Desktop: Clean fixed-spacing table with flexible league label */}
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
                  {displayedFixtures.map((fixture) => {
                    const locked = !previewPro && !fixture.isFreePick && fixture.bestEdgePct >= 8;
                    const flagged = flagLabel(fixture);
                    const isExpanded = expandedId === fixture.id;
                    const leagueMeta = LEAGUES[fixture.league];
                    return (
                      <React.Fragment key={fixture.id}>
                        <tr className="border-b border-theme last:border-b-0 hover:bg-theme-secondary/60 transition-colors">
                          <td className="py-3.5 pl-5 pr-3 min-w-[260px]">
                            <div className="flex items-center gap-2.5 min-w-0">
                              <span className="text-xs font-semibold text-theme-secondary opacity-75 whitespace-nowrap shrink-0">
                                {leagueMeta.shortLabel}
                              </span>
                              <span className="font-semibold text-theme-primary truncate">
                                {fixture.home.name}{' '}
                                <span className="opacity-50 font-normal">vs</span>{' '}
                                {fixture.away.name}
                              </span>
                            </div>
                            <p className="text-[11px] text-theme-secondary opacity-65 mt-0.5 tabular">
                              {fixture.kickoff}
                              {fixture.modelMeta ? ` · xG ${fixture.modelMeta.lambdaHome.toFixed(2)}–${fixture.modelMeta.lambdaAway.toFixed(2)}` : ''}
                            </p>
                          </td>
                          <td className="py-3.5 px-3 font-semibold text-theme-primary whitespace-nowrap">
                            {fixture.bestMarket}
                          </td>
                          <td className="py-3.5 px-3 text-right tabular whitespace-nowrap">
                            {locked ? <span className="text-theme-secondary opacity-50">—</span> : formatOdds(fixture.bestBookOdds, oddsFormat)}
                          </td>
                          <td className="py-3.5 px-3 text-right tabular whitespace-nowrap">
                            {locked ? <span className="text-theme-secondary opacity-50">—</span> : formatOdds(fixture.bestFairOdds, oddsFormat)}
                          </td>
                          <td className="py-3.5 px-3 text-right whitespace-nowrap">
                            <EdgeValueBadge
                              edgePct={fixture.bestEdgePct}
                              locked={locked}
                              flagged={flagged}
                              highValue={isHighValueEdge(fixture, locked, flagged)}
                            />
                          </td>
                          <td className="py-3.5 px-3 text-right tabular text-theme-primary whitespace-nowrap">
                            {locked ? '—' : `${fixture.kellyPct.toFixed(1)}%`}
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
                                onClick={() => void handleCopy(fixture, flagged)}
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
                                className="inline-flex items-center gap-1 px-2.5 py-2 min-h-[36px] rounded-lg border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap"
                              >
                                {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                                <span>Fair</span>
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
