import React from 'react';
import { Pause, Play, X } from 'lucide-react';
import { AnimatePresence, motion } from 'framer-motion';
import { ClubBadge } from './ClubBadge';
import { LEAGUES, type GoalAlert, type SampleFixture } from './sampleData';

interface LiveScoreTickerProps {
  fixtures: SampleFixture[];
  isPlaying: boolean;
  onTogglePlay: () => void;
  onSelectFixture: (fixtureId: string) => void;
  goalAlert: GoalAlert | null;
  onDismissAlert: () => void;
}

export const LiveScoreTicker: React.FC<LiveScoreTickerProps> = ({
  fixtures,
  isPlaying,
  onTogglePlay,
  onSelectFixture,
  goalAlert,
  onDismissAlert,
}) => {
  const tickerItems = fixtures.filter((f) => f.isLive || f.league === 'EPL' || f.league === 'UCL' || f.league === 'PSL').slice(0, 6);

  return (
    <section
      aria-label="Live football score ticker"
      className="rounded-2xl border border-theme bg-theme-panel overflow-hidden"
    >
      {/* Goal alert flash banner */}
      <AnimatePresence>
        {goalAlert && (
          <motion.div
            key={goalAlert.id}
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2 }}
            className="px-4 py-2.5 bg-emerald-600 text-white flex items-center justify-between gap-3 text-xs sm:text-sm"
          >
            <button
              type="button"
              onClick={() => onSelectFixture(goalAlert.fixtureId)}
              className="text-left font-semibold truncate hover:underline"
            >
              GOAL · {goalAlert.minute}&apos; {goalAlert.teamName} ({goalAlert.scorer}) ·{' '}
              <span className="tabular">{goalAlert.matchLabel} {goalAlert.scoreText}</span>
            </button>
            <button
              type="button"
              onClick={onDismissAlert}
              aria-label="Dismiss goal alert"
              className="p-1 rounded-md hover:bg-white/15 shrink-0"
            >
              <X className="w-4 h-4" />
            </button>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="px-3 sm:px-4 py-2.5 flex items-center gap-3">
        <button
          type="button"
          onClick={onTogglePlay}
          aria-pressed={isPlaying}
          aria-label={isPlaying ? 'Pause live simulation' : 'Resume live simulation'}
          className="inline-flex items-center gap-1.5 px-2.5 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap shrink-0"
        >
          {isPlaying ? (
            <>
              <Pause className="w-3.5 h-3.5 text-emerald-400" />
              <span>Pause</span>
            </>
          ) : (
            <>
              <Play className="w-3.5 h-3.5 text-theme-secondary" />
              <span>Play</span>
            </>
          )}
        </button>

        <div className="flex items-stretch gap-2.5 overflow-x-auto custom-scrollbar flex-1 py-0.5">
          {tickerItems.map((fixture) => {
            const leagueMeta = LEAGUES[fixture.league];
            return (
              <button
                key={fixture.id}
                type="button"
                onClick={() => onSelectFixture(fixture.id)}
                className="flex items-center gap-2.5 px-3 py-2 min-h-[44px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 transition-colors shrink-0 text-left"
              >
                <ClubBadge
                  name={leagueMeta.label}
                  code={leagueMeta.shortLabel}
                  primaryColor={leagueMeta.primaryColor}
                  accentColor={leagueMeta.accentColor}
                  logoUrl={leagueMeta.logoUrl}
                  size="xs"
                  variant="league"
                />
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-theme-primary whitespace-nowrap">
                  <ClubBadge
                    name={fixture.home.name}
                    code={fixture.home.code}
                    primaryColor={fixture.home.primaryColor}
                    accentColor={fixture.home.accentColor}
                    logoUrl={fixture.home.logoUrl}
                    size="xs"
                  />
                  <span>{fixture.home.code}</span>
                  <span className="tabular font-bold text-emerald-400">
                    {fixture.isLive ? `${fixture.score.home}-${fixture.score.away}` : 'vs'}
                  </span>
                  <span>{fixture.away.code}</span>
                  <ClubBadge
                    name={fixture.away.name}
                    code={fixture.away.code}
                    primaryColor={fixture.away.primaryColor}
                    accentColor={fixture.away.accentColor}
                    logoUrl={fixture.away.logoUrl}
                    size="xs"
                  />
                </span>
                <span
                  className={`text-[11px] tabular whitespace-nowrap ${
                    fixture.isLive
                      ? 'text-emerald-400 font-semibold'
                      : 'text-theme-secondary opacity-70'
                  }`}
                >
                  {fixture.isLive ? `Live ${fixture.countdown}` : fixture.kickoff}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
};
