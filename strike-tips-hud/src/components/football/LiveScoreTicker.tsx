import React from 'react';
import { Radio, X } from 'lucide-react';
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
  onSelectFixture,
  goalAlert,
  onDismissAlert,
}) => {
  const live = fixtures.filter((f) => f.isLive);
  const tickerItems = (live.length > 0 ? live : fixtures).slice(0, 8);

  return (
    <section aria-label="Live football score ticker" className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
      <AnimatePresence>
        {goalAlert && (
          <motion.div key={goalAlert.id} initial={{ opacity: 0, y: -8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.2 }} className="px-4 py-2.5 bg-emerald-600 text-white flex items-center justify-between gap-3 text-xs sm:text-sm">
            <button type="button" onClick={() => onSelectFixture(goalAlert.fixtureId)} className="text-left font-semibold truncate hover:underline">
              GOAL · {goalAlert.minute}&apos; {goalAlert.teamName} ({goalAlert.scorer}) · <span className="tabular">{goalAlert.matchLabel} {goalAlert.scoreText}</span>
            </button>
            <button type="button" onClick={onDismissAlert} aria-label="Dismiss goal alert" className="p-1 rounded-md hover:bg-white/15 shrink-0"><X className="w-4 h-4" /></button>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="px-3 sm:px-4 py-2.5 flex items-center gap-3">
        <div className="inline-flex items-center gap-1.5 px-2.5 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary whitespace-nowrap shrink-0">
          <Radio className={`w-3.5 h-3.5 ${live.length > 0 ? 'text-emerald-400' : 'text-theme-secondary opacity-60'}`} />
          <span>{live.length > 0 ? `${live.length} Live` : 'Live feed'}</span>
        </div>

        <div className="flex items-stretch gap-2.5 overflow-x-auto custom-scrollbar flex-1 py-0.5">
          {tickerItems.length === 0 ? (
            <div className="text-xs text-theme-secondary opacity-70 px-2 py-2">No fixtures loaded yet.</div>
          ) : tickerItems.map((fixture) => {
            const leagueMeta = LEAGUES[fixture.league];
            const hasScore = fixture.score.home != null && fixture.score.away != null;
            return (
              <button key={fixture.id} type="button" onClick={() => onSelectFixture(fixture.id)} className="flex items-center gap-2.5 px-3 py-2 min-h-[44px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 transition-colors shrink-0 text-left">
                <ClubBadge name={leagueMeta.label} code={leagueMeta.shortLabel} primaryColor={leagueMeta.primaryColor} accentColor={leagueMeta.accentColor} logoUrl={leagueMeta.logoUrl} size="xs" variant="league" />
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-theme-primary whitespace-nowrap">
                  <ClubBadge name={fixture.home.name} code={fixture.home.code} primaryColor={fixture.home.primaryColor} accentColor={fixture.home.accentColor} logoUrl={fixture.home.logoUrl} size="xs" />
                  <span>{fixture.home.code}</span>
                  <span className={`tabular font-bold ${fixture.isLive ? 'text-emerald-400' : 'text-theme-secondary'}`}>{hasScore ? `${fixture.score.home}-${fixture.score.away}` : 'vs'}</span>
                  <span>{fixture.away.code}</span>
                  <ClubBadge name={fixture.away.name} code={fixture.away.code} primaryColor={fixture.away.primaryColor} accentColor={fixture.away.accentColor} logoUrl={fixture.away.logoUrl} size="xs" />
                </span>
                <span className={`text-[11px] tabular ${fixture.isLive ? 'text-emerald-400 font-semibold' : 'text-theme-secondary opacity-70'}`}>{fixture.isLive ? `${fixture.minute || 'Live'}'` : (fixture.countdown || 'Sched')}</span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
};
