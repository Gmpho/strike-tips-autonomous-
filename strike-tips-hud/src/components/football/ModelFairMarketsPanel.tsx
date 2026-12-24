import React from 'react';
import {
  formatOdds,
  type ModelFairQuote,
  type ModelMarkets,
  type ModelMeta,
  type OddsFormat,
} from './sampleData';

interface ModelFairMarketsPanelProps {
  homeName: string;
  awayName: string;
  homeCode: string;
  awayCode: string;
  oddsFormat: OddsFormat;
  modelMeta?: ModelMeta | null;
  modelMarkets?: ModelMarkets | null;
  compact?: boolean;
}

function fmtPct(prob: number): string {
  return `${Math.round(prob * 100)}%`;
}

function fmtFair(quote: ModelFairQuote | undefined, format: OddsFormat): string {
  if (!quote || typeof quote.fairOdds !== 'number' || quote.fairOdds <= 1) return '—';
  return formatOdds(quote.fairOdds, format);
}

type QuoteBookFields = {
  bookOdds?: number | null;
  bookMarginPct?: number | null;
  edgePct?: number | null;
};

function fmtBook(quote: QuoteBookFields | undefined, format: OddsFormat): string | null {
  if (!quote || typeof quote.bookOdds !== 'number' || !Number.isFinite(quote.bookOdds) || quote.bookOdds <= 1) {
    return null;
  }
  return formatOdds(quote.bookOdds, format);
}

function fmtMargin(quote: QuoteBookFields | undefined): string | null {
  if (!quote || typeof quote.bookMarginPct !== 'number' || !Number.isFinite(quote.bookMarginPct)) {
    return null;
  }
  return `${quote.bookMarginPct.toFixed(1)}%`;
}

const FairRow: React.FC<{
  label: string;
  quote?: ModelFairQuote;
  format: OddsFormat;
}> = ({ label, quote, format }) => {
  const book = fmtBook(quote, format);
  const margin = fmtMargin(quote);
  return (
    <div className="flex items-center justify-between gap-2 py-1.5 border-b border-theme/60 last:border-b-0 text-xs">
      <span className="text-theme-secondary truncate" title={label}>{label}</span>
      <span className="tabular whitespace-nowrap shrink-0 flex items-center justify-end gap-2">
        <span className="text-[11px] text-theme-secondary opacity-70 w-8 text-right">
          {quote ? fmtPct(quote.prob) : '—'}
        </span>
        <strong className="text-theme-primary w-11 text-right">
          {fmtFair(quote, format)}
        </strong>
        {book ? (
          <span className="flex items-center justify-end gap-1 w-[98px] text-right">
            <strong className="text-amber-300">{book}</strong>
            {margin ? (
              <span className="text-[10px] text-theme-secondary opacity-70">m {margin}</span>
            ) : null}
          </span>
        ) : (
          <span className="w-[98px] text-right text-[10px] text-theme-secondary opacity-55">
            No Betway price
          </span>
        )}
      </span>
    </div>
  );
};

const MiniBook: React.FC<{ quote?: QuoteBookFields; format: OddsFormat }> = ({
  quote,
  format,
}) => {
  const book = fmtBook(quote, format);
  const margin = fmtMargin(quote);
  if (!book) {
    return (
      <p className="text-[9px] text-theme-secondary opacity-50 whitespace-nowrap">
        No Betway price
      </p>
    );
  }
  return (
    <p className="text-[9px] text-amber-300/90 tabular whitespace-nowrap">
      Book {book}{margin ? ` · ${margin}` : ''}
    </p>
  );
};

export const UnavailablePropsNote: React.FC<{ compact?: boolean }> = ({ compact = false }) => (
  <div className={`rounded-xl border border-theme bg-theme-secondary/60 ${compact ? 'px-3 py-2.5' : 'px-4 py-3'} text-xs text-theme-secondary leading-relaxed`}>
    <span className="font-semibold text-theme-primary">Model vs market scope:</span>{' '}
    Live Betway prices for <span className="text-theme-primary">Bookings</span> (cards),{' '}
    <span className="text-theme-primary">Corners</span>, <span className="text-theme-primary">Halves</span>,{' '}
    <span className="text-theme-primary">Handicaps</span>, <span className="text-theme-primary">Scores</span>,{' '}
    <span className="text-theme-primary">Combos</span>, and <span className="text-theme-primary">Player Specials</span> load on demand in <span className="text-theme-primary">Live Market Categories</span>, show per-market bookmaker margin where the quoted book is complete, and can be added to your Slip. Calculated Dixon-Coles fair odds evaluate full-time goals/result markets from league standings; independent model edge % is not fabricated for cards, corners, or player props without referee/corner/player-xG feeds.
  </div>
);

export const ModelFairMarketsPanel: React.FC<ModelFairMarketsPanelProps> = ({
  homeName,
  awayName,
  homeCode,
  awayCode,
  oddsFormat,
  modelMeta,
  modelMarkets,
  compact = false,
}) => {
  if (!modelMarkets || !modelMeta) {
    return (
      <div className="flex flex-col gap-2.5">
        <p className="text-xs text-theme-secondary opacity-75">
          Derived Model Fair markets are unavailable for this fixture until the live feed refreshes.
        </p>
        <UnavailablePropsNote compact={compact} />
      </div>
    );
  }

  const qualityLabel =
    modelMeta.strengthQuality === 'matched_both'
      ? 'Calibrated (both clubs matched)'
      : modelMeta.strengthQuality === 'partial'
      ? 'Partial match (one club neutral 1.0)'
      : 'Unmatched clubs (neutral 1.0 used)';

  return (
    <div className="flex flex-col gap-3">
      {/* Model xG & Calibration Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-theme text-xs">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 tabular">
          <span className="font-semibold text-theme-primary">Calculated Model Fair (Not Bookie Prices)</span>
          <span className="text-theme-secondary opacity-70">·</span>
          <span className="text-theme-secondary">
            xG{' '}
            <strong className="text-emerald-400">{modelMeta.lambdaHome.toFixed(2)}</strong>
            {' – '}
            <strong className="text-rose-400">{modelMeta.lambdaAway.toFixed(2)}</strong>
          </span>
          <span className="text-theme-secondary opacity-70">·</span>
          <span className="text-theme-secondary opacity-80">
            Lg avg {modelMeta.leagueAvgGoals.toFixed(2)}
          </span>
          {modelMeta.homePlayed > 0 || modelMeta.awayPlayed > 0 ? (
            <>
              <span className="text-theme-secondary opacity-70">·</span>
              <span className="text-theme-secondary opacity-80">
                Sample P {modelMeta.homePlayed}/{modelMeta.awayPlayed}
              </span>
            </>
          ) : null}
        </div>
        <span
          className={`text-[11px] font-semibold whitespace-nowrap ${
            modelMeta.outlierFlag ? 'text-amber-300' : 'text-emerald-400'
          }`}
        >
          {modelMeta.outlierFlag && modelMeta.strengthQuality === 'matched_both'
            ? 'Outlier edge — verify'
            : qualityLabel}
        </span>
      </div>

      {modelMeta.qualityNote && (
        <p className="text-[11px] text-amber-300/90 leading-snug">
          {modelMeta.qualityNote}
        </p>
      )}

      <p className="text-[11px] text-theme-secondary opacity-75">
        Statistical fair odds derived from the Dixon-Coles score grid and league standings (not bookmaker quotes). Each market shows the matched live Betway price and book margin beside Model Fair; unmatched markets read “No Betway price” and carry no edge. Open Live Market Categories below for full prices clickable into Slip &amp; Calc.
      </p>

      {/* Market Groups */}
      <div className={`grid grid-cols-1 ${compact ? 'sm:grid-cols-2 lg:grid-cols-3' : 'sm:grid-cols-2'} gap-4`}>
        {/* Double Chance + Draw No Bet */}
        <div>
          <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
            Double Chance &amp; Draw No Bet
          </h4>
          <FairRow label={`1X (${homeCode} or Draw)`} quote={modelMarkets.doubleChance['1X']} format={oddsFormat} />
          <FairRow label={`12 (${homeCode} or ${awayCode})`} quote={modelMarkets.doubleChance['12']} format={oddsFormat} />
          <FairRow label={`X2 (Draw or ${awayCode})`} quote={modelMarkets.doubleChance['X2']} format={oddsFormat} />
          <FairRow label={`DNB ${homeCode}`} quote={modelMarkets.drawNoBet.home} format={oddsFormat} />
          <FairRow label={`DNB ${awayCode}`} quote={modelMarkets.drawNoBet.away} format={oddsFormat} />
        </div>

        {/* Goals Lines & Ranges */}
        <div>
          <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
            Goal Lines &amp; Total Ranges
          </h4>
          <FairRow label="Over 1.5" quote={modelMarkets.goalLines.over15} format={oddsFormat} />
          <FairRow label="Under 1.5" quote={modelMarkets.goalLines.under15} format={oddsFormat} />
          <FairRow label="Over 3.5" quote={modelMarkets.goalLines.over35} format={oddsFormat} />
          <FairRow label="Under 3.5" quote={modelMarkets.goalLines.under35} format={oddsFormat} />
          <div className="grid grid-cols-4 gap-1.5 pt-2">
            {(['0-1', '2-3', '4-5', '6+'] as const).map((band) => {
              const q = modelMarkets.goalRanges[band];
              return (
                <div
                  key={band}
                  className="rounded-lg border border-theme bg-theme-panel px-1.5 py-1.5 text-center tabular"
                >
                  <p className="text-[10px] text-theme-secondary opacity-70">{band}</p>
                  <p className="text-xs font-bold text-theme-primary">{fmtFair(q, oddsFormat)}</p>
                  <p className="text-[10px] text-theme-secondary opacity-70">{fmtPct(q.prob)}</p>
                  <MiniBook quote={q} format={oddsFormat} />
                </div>
              );
            })}
          </div>
        </div>

        {/* Handicaps */}
        <div>
          <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
            Handicaps
          </h4>
          <FairRow label={`${homeCode} -1.5`} quote={modelMarkets.handicaps.homeMinus15} format={oddsFormat} />
          <FairRow label={`${homeCode} +1.5`} quote={modelMarkets.handicaps.homePlus15} format={oddsFormat} />
          <FairRow label={`${awayCode} -1.5`} quote={modelMarkets.handicaps.awayMinus15} format={oddsFormat} />
          <FairRow label={`${awayCode} +1.5`} quote={modelMarkets.handicaps.awayPlus15} format={oddsFormat} />
        </div>

        {/* Team to Score First + Clean Sheet / Win to Nil */}
        <div>
          <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
            First Goal &amp; Clean Sheets
          </h4>
          <FairRow label={`First Goal · ${homeName}`} quote={modelMarkets.firstGoal.home} format={oddsFormat} />
          <FairRow label={`First Goal · ${awayName}`} quote={modelMarkets.firstGoal.away} format={oddsFormat} />
          <FairRow label="No Goal (0–0)" quote={modelMarkets.firstGoal.noGoal} format={oddsFormat} />
          <FairRow label={`${homeCode} Clean Sheet`} quote={modelMarkets.cleanSheet.home} format={oddsFormat} />
          <FairRow label={`${awayCode} Clean Sheet`} quote={modelMarkets.cleanSheet.away} format={oddsFormat} />
          <FairRow label={`${homeCode} Win to Nil`} quote={modelMarkets.cleanSheet.homeWinToNil} format={oddsFormat} />
          <FairRow label={`${awayCode} Win to Nil`} quote={modelMarkets.cleanSheet.awayWinToNil} format={oddsFormat} />
        </div>

        {/* Exact Goals + Which Team To Score + Last Goal */}
        {(modelMarkets.exactGoals || modelMarkets.whichTeamToScore || modelMarkets.lastGoal) && (
          <div className={compact ? 'sm:col-span-2 lg:col-span-2' : 'sm:col-span-2'}>
            {modelMarkets.exactGoals && (
              <div className="mb-3">
                <h4 className="text-[11px] font-semibold text-theme-primary mb-1.5">
                  Goals · Exact Total Goals
                </h4>
                <div className="grid grid-cols-4 sm:grid-cols-7 gap-1.5">
                  {(['0', '1', '2', '3', '4', '5', '6+'] as const).map((g) => {
                    const q = modelMarkets.exactGoals?.[g];
                    return (
                      <div
                        key={g}
                        className="rounded-lg border border-theme bg-theme-panel px-1.5 py-1.5 text-center tabular"
                      >
                        <p className="text-[10px] text-theme-secondary opacity-70">{g}</p>
                        <p className="text-xs font-bold text-theme-primary">{fmtFair(q, oddsFormat)}</p>
                        <p className="text-[10px] text-theme-secondary opacity-70">{q ? fmtPct(q.prob) : '—'}</p>
                        <MiniBook quote={q} format={oddsFormat} />
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {modelMarkets.whichTeamToScore && (
                <div>
                  <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
                    Goals · Which Team To Score
                  </h4>
                  <FairRow label="None (0–0)" quote={modelMarkets.whichTeamToScore.none} format={oddsFormat} />
                  <FairRow label={`Only ${homeCode}`} quote={modelMarkets.whichTeamToScore.homeOnly} format={oddsFormat} />
                  <FairRow label={`Only ${awayCode}`} quote={modelMarkets.whichTeamToScore.awayOnly} format={oddsFormat} />
                  <FairRow label="Both Teams" quote={modelMarkets.whichTeamToScore.both} format={oddsFormat} />
                </div>
              )}
              {modelMarkets.lastGoal && (
                <div>
                  <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
                    Goals · Last Goal
                  </h4>
                  <FairRow label={`Last Goal · ${homeName}`} quote={modelMarkets.lastGoal.home} format={oddsFormat} />
                  <FairRow label={`Last Goal · ${awayName}`} quote={modelMarkets.lastGoal.away} format={oddsFormat} />
                  <FairRow label="No Goal (0–0)" quote={modelMarkets.lastGoal.noGoal} format={oddsFormat} />
                </div>
              )}
            </div>
          </div>
        )}

        {/* 3-Way European Handicaps */}
        {modelMarkets.euroHandicaps && (
          <div>
            <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
              Handicaps · 3-Way European
            </h4>
            <FairRow label={`0:1 · ${homeCode} (-1)`} quote={modelMarkets.euroHandicaps.home0_1.home} format={oddsFormat} />
            <FairRow label="0:1 · Draw" quote={modelMarkets.euroHandicaps.home0_1.draw} format={oddsFormat} />
            <FairRow label={`0:1 · ${awayCode} (+1)`} quote={modelMarkets.euroHandicaps.home0_1.away} format={oddsFormat} />
            <FairRow label={`1:0 · ${homeCode} (+1)`} quote={modelMarkets.euroHandicaps.home1_0.home} format={oddsFormat} />
            <FairRow label="1:0 · Draw" quote={modelMarkets.euroHandicaps.home1_0.draw} format={oddsFormat} />
            <FairRow label={`1:0 · ${awayCode} (-1)`} quote={modelMarkets.euroHandicaps.home1_0.away} format={oddsFormat} />
          </div>
        )}

        {/* Combos: 1X2 & BTTS + 1X2 & O/U 2.5 */}
        {modelMarkets.bttsAndResult && (
          <div>
            <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
              Combos · 1X2 &amp; BTTS
            </h4>
            <FairRow label={`${homeCode} & Yes`} quote={modelMarkets.bttsAndResult.homeYes} format={oddsFormat} />
            <FairRow label={`${homeCode} & No`} quote={modelMarkets.bttsAndResult.homeNo} format={oddsFormat} />
            <FairRow label="Draw & Yes" quote={modelMarkets.bttsAndResult.drawYes} format={oddsFormat} />
            <FairRow label="Draw & No" quote={modelMarkets.bttsAndResult.drawNo} format={oddsFormat} />
            <FairRow label={`${awayCode} & Yes`} quote={modelMarkets.bttsAndResult.awayYes} format={oddsFormat} />
            <FairRow label={`${awayCode} & No`} quote={modelMarkets.bttsAndResult.awayNo} format={oddsFormat} />
          </div>
        )}

        {modelMarkets.resultAndTotal25 && (
          <div>
            <h4 className="text-[11px] font-semibold text-theme-primary mb-1">
              Combos · 1X2 &amp; Total 2.5
            </h4>
            <FairRow label={`${homeCode} & O2.5`} quote={modelMarkets.resultAndTotal25.homeOver} format={oddsFormat} />
            <FairRow label={`${homeCode} & U2.5`} quote={modelMarkets.resultAndTotal25.homeUnder} format={oddsFormat} />
            <FairRow label="Draw & O2.5" quote={modelMarkets.resultAndTotal25.drawOver} format={oddsFormat} />
            <FairRow label="Draw & U2.5" quote={modelMarkets.resultAndTotal25.drawUnder} format={oddsFormat} />
            <FairRow label={`${awayCode} & O2.5`} quote={modelMarkets.resultAndTotal25.awayOver} format={oddsFormat} />
            <FairRow label={`${awayCode} & U2.5`} quote={modelMarkets.resultAndTotal25.awayUnder} format={oddsFormat} />
          </div>
        )}

        {/* Top 6 Correct Scores */}
        <div className={compact ? 'sm:col-span-2 lg:col-span-2' : 'sm:col-span-2'}>
          <h4 className="text-[11px] font-semibold text-theme-primary mb-1.5">
            Scores · Top Correct Scores ({homeCode} – {awayCode})
          </h4>
          <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5">
            {modelMarkets.correctScores.map((cs) => (
              <div
                key={cs.score}
                className="rounded-lg border border-theme bg-theme-panel px-2 py-1.5 text-center tabular"
              >
                <p className="text-xs font-bold text-theme-primary">{cs.score}</p>
                <p className="text-[11px] text-emerald-400 font-semibold">
                  {cs.fairOdds ? formatOdds(cs.fairOdds, oddsFormat) : '—'}
                </p>
                <p className="text-[10px] text-theme-secondary opacity-70">{fmtPct(cs.prob)}</p>
                <MiniBook quote={cs} format={oddsFormat} />
              </div>
            ))}
          </div>
        </div>
      </div>

      <UnavailablePropsNote compact={compact} />
    </div>
  );
};
