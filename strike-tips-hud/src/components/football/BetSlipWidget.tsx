import React, { useEffect, useMemo, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  Copy,
  ReceiptText,
  Trash2,
  X,
} from 'lucide-react';
import {
  calculateDutching,
  calculateMultiBet,
  decimalToAmerican,
  decimalToFractional,
  impliedProbabilityPct,
  parseOddsToDecimal,
  type MultiBetType,
} from '../../lib/betting-calculators';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from '../../lib/local-prefs';
import { ClubBadge } from './ClubBadge';
import {
  formatOdds,
  type OddsFormat,
  type SampleFixture,
  type SlipMarketKey,
} from './sampleData';

export interface BetSlipLeg {
  fixtureId: string;
  marketKey: SlipMarketKey;
  marketLabel: string;
  oddsAtAdd: number;
}

export interface ResolvedBetSlipLeg extends BetSlipLeg {
  fixture: SampleFixture | null;
  liveOdds: number;
  direction: 'up' | 'down' | 'flat';
}

type SlipTab = 'slip' | 'multi' | 'odds' | 'dutch';

interface CalcPrefs {
  multiType: MultiBetType;
  eachWay: boolean;
  ewFraction: number;
  dutchStake: number;
  oddsInput: string;
}

const DEFAULT_CALC_PREFS: CalcPrefs = {
  multiType: 'accumulator',
  eachWay: false,
  ewFraction: 0.25,
  dutchStake: 500,
  oddsInput: '5/2',
};

interface BetSlipWidgetProps {
  legs: ResolvedBetSlipLeg[];
  stake: number;
  oddsFormat: OddsFormat;
  isOpen: boolean;
  onToggleOpen: () => void;
  onStakeChange: (nextStake: number) => void;
  onRemoveLeg: (fixtureId: string) => void;
  onClearAll: () => void;
  onSelectFixture: (fixtureId: string) => void;
}

const STAKE_PRESETS = [50, 100, 250, 500];

const MULTI_OPTIONS: Array<{ id: MultiBetType; label: string }> = [
  { id: 'singles', label: 'Singles' },
  { id: 'doubles', label: 'Doubles' },
  { id: 'trebles', label: 'Trebles' },
  { id: 'accumulator', label: 'Acca' },
  { id: 'yankee', label: 'Yankee' },
  { id: 'lucky15', label: 'Lucky 15' },
];

export const BetSlipWidget: React.FC<BetSlipWidgetProps> = ({
  legs,
  stake,
  oddsFormat,
  isOpen,
  onToggleOpen,
  onStakeChange,
  onRemoveLeg,
  onClearAll,
  onSelectFixture,
}) => {
  const [tab, setTab] = useState<SlipTab>('slip');
  const [copied, setCopied] = useState(false);
  const [prefs, setPrefs] = useState<CalcPrefs>(() =>
    loadLocalJson<CalcPrefs>(STORAGE_KEYS.CALC_PREFS, DEFAULT_CALC_PREFS),
  );
  const [manualDutchOdds, setManualDutchOdds] = useState<[string, string, string]>([
    '2.80',
    '3.40',
    '4.20',
  ]);

  useEffect(() => {
    saveLocalJson(STORAGE_KEYS.CALC_PREFS, prefs);
  }, [prefs]);

  const combinedOdds =
    legs.length > 0 ? legs.reduce((acc, leg) => acc * leg.liveOdds, 1) : 0;
  const safeStake = Number.isFinite(stake) && stake > 0 ? stake : 0;
  const potentialPayout = legs.length > 0 ? safeStake * combinedOdds : 0;
  const estimatedProfit = Math.max(0, potentialPayout - safeStake);

  const multiResult = useMemo(
    () =>
      calculateMultiBet(
        prefs.multiType,
        legs.map((l) => l.liveOdds),
        safeStake,
        prefs.eachWay,
        prefs.ewFraction,
      ),
    [prefs.multiType, prefs.eachWay, prefs.ewFraction, legs, safeStake],
  );

  const convertedDecimal = useMemo(
    () => parseOddsToDecimal(prefs.oddsInput),
    [prefs.oddsInput],
  );

  const dutchingEntries = useMemo(() => {
    if (legs.length >= 2) {
      return legs.map((l) => ({
        id: l.fixtureId,
        label: l.fixture ? `${l.fixture.home.code} · ${l.marketLabel}` : l.marketLabel,
        decimalOdds: l.liveOdds,
      }));
    }
    return manualDutchOdds
      .map((raw, i) => ({
        id: `m-${i}`,
        label: `Selection ${i + 1}`,
        decimalOdds: parseOddsToDecimal(raw) ?? 0,
      }))
      .filter((e) => e.decimalOdds > 1);
  }, [legs, manualDutchOdds]);

  const dutchingResult = useMemo(
    () => calculateDutching(dutchingEntries, prefs.dutchStake),
    [dutchingEntries, prefs.dutchStake],
  );

  const handleCopy = async () => {
    if (legs.length === 0) return;
    const lines = legs.map((leg) => {
      const match = leg.fixture
        ? `${leg.fixture.home.name} vs ${leg.fixture.away.name}`
        : leg.fixtureId;
      return `• ${match} — ${leg.marketLabel} @ ${formatOdds(leg.liveOdds, oddsFormat)}`;
    });
    const summary = [
      `Strike Tips Slip (${legs.length === 1 ? 'Single' : `${legs.length}-Fold Acca`})`,
      ...lines,
      `Combined: ${combinedOdds.toFixed(2)} | Stake: R${safeStake.toFixed(2)} | Est. Payout: R${potentialPayout.toFixed(2)}`,
    ].join('\n');
    try {
      await navigator.clipboard.writeText(summary);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be blocked in restricted iframes
    }
  };

  return (
    <div className="fixed bottom-20 lg:bottom-6 right-4 lg:right-6 z-40 flex flex-col items-end gap-2.5 pointer-events-none">
      <AnimatePresence>
        {isOpen && (
          <motion.aside
            key="football-bet-slip"
            role="region"
            aria-label="Bet slip and calculators"
            initial={{ opacity: 0, y: 16, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 16, scale: 0.97 }}
            transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
            className="pointer-events-auto w-[calc(100vw-2rem)] sm:w-[368px] max-h-[76dvh] rounded-2xl border border-theme bg-theme-panel shadow-2xl flex flex-col overflow-hidden"
          >
            {/* Header */}
            <div className="px-4 py-3 border-b border-theme flex items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2 min-w-0">
                <ReceiptText className="w-4 h-4 text-emerald-400 shrink-0" />
                <div className="min-w-0">
                  <h2 className="text-sm font-bold text-theme-primary leading-tight">
                    Bet Slip & Calculators
                  </h2>
                  <p className="text-[11px] text-theme-secondary opacity-75 leading-tight">
                    {legs.length === 0
                      ? 'Saved locally · Tap any odds to add'
                      : `${legs.length} ${legs.length === 1 ? 'selection' : 'selections'} · Saved locally`}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-1 shrink-0">
                {legs.length > 0 && tab === 'slip' && (
                  <button
                    type="button"
                    onClick={onClearAll}
                    aria-label="Clear all selections"
                    className="p-2 rounded-lg text-theme-secondary hover:text-rose-400 hover:bg-theme-secondary transition-colors"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                )}
                <button
                  type="button"
                  onClick={onToggleOpen}
                  aria-label="Collapse bet slip"
                  className="p-2 rounded-lg text-theme-secondary hover:text-theme-primary hover:bg-theme-secondary transition-colors"
                >
                  <ChevronDown className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* 4 Calculator Tabs */}
            <div className="flex items-center border-b border-theme px-2 gap-1 shrink-0 overflow-x-auto custom-scrollbar">
              {([
                { id: 'slip', label: `Slip (${legs.length})` },
                { id: 'multi', label: 'Multi/EW' },
                { id: 'odds', label: 'Odds' },
                { id: 'dutch', label: 'Dutching' },
              ] as const).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className={`px-2.5 py-2.5 text-xs font-semibold border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                    tab === item.id
                      ? 'border-emerald-500 text-theme-primary'
                      : 'border-transparent text-theme-secondary opacity-70 hover:opacity-100'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto custom-scrollbar px-4 py-3">
              {tab === 'slip' && (
                legs.length === 0 ? (
                  <div className="py-8 text-center flex flex-col items-center gap-2">
                    <p className="text-xs text-theme-secondary opacity-80">
                      Your accumulator slip is empty.
                    </p>
                    <p className="text-[11px] text-theme-secondary opacity-60 max-w-[250px]">
                      Tap any odds price across 1X2, Goals, Double Chance, Bookings, Corners, Combos, or Player Specials to build live combined odds. Selections stay saved in your browser.
                    </p>
                  </div>
                ) : (
                  <div className="flex flex-col">
                    {legs.map((leg) => (
                      <div
                        key={leg.fixtureId}
                        className="py-2.5 border-b border-theme last:border-b-0 flex items-start justify-between gap-2.5"
                      >
                        <button
                          type="button"
                          onClick={() => onSelectFixture(leg.fixtureId)}
                          className="min-w-0 flex-1 text-left group"
                        >
                          {leg.fixture ? (
                            <div className="flex items-center gap-1.5 text-xs font-semibold text-theme-primary group-hover:text-emerald-400 transition-colors">
                              <ClubBadge
                                name={leg.fixture.home.name}
                                code={leg.fixture.home.code}
                                primaryColor={leg.fixture.home.primaryColor}
                                accentColor={leg.fixture.home.accentColor}
                                logoUrl={leg.fixture.home.logoUrl}
                                size="xs"
                              />
                              <span className="truncate">
                                {leg.fixture.home.code} vs {leg.fixture.away.code}
                              </span>
                              {leg.fixture.isLive && (
                                <span className="text-[10px] font-bold text-emerald-400 tabular shrink-0">
                                  {leg.fixture.countdown}
                                </span>
                              )}
                            </div>
                          ) : (
                            <p className="text-xs font-semibold text-theme-primary truncate">
                              {leg.fixtureId}
                            </p>
                          )}
                          <p className="text-[11px] text-theme-secondary opacity-80 mt-0.5">
                            {leg.marketLabel}
                          </p>
                        </button>

                        <div className="flex items-center gap-2 shrink-0">
                          <span
                            className={`inline-flex items-center gap-0.5 text-xs font-bold tabular ${
                              leg.direction === 'up'
                                ? 'text-emerald-400'
                                : leg.direction === 'down'
                                ? 'text-rose-400'
                                : 'text-theme-primary'
                            }`}
                          >
                            {formatOdds(leg.liveOdds, oddsFormat)}
                            {leg.direction === 'up' && <ArrowUp className="w-3 h-3" aria-hidden="true" />}
                            {leg.direction === 'down' && <ArrowDown className="w-3 h-3" aria-hidden="true" />}
                          </span>
                          <button
                            type="button"
                            onClick={() => onRemoveLeg(leg.fixtureId)}
                            aria-label={`Remove ${leg.marketLabel}`}
                            className="p-1 rounded-md text-theme-secondary hover:text-rose-400 hover:bg-theme-secondary transition-colors"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )
              )}

              {tab === 'multi' && (
                <div className="flex flex-col gap-3">
                  <div className="grid grid-cols-3 gap-1.5">
                    {MULTI_OPTIONS.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setPrefs((p) => ({ ...p, multiType: opt.id }))}
                        className={`py-2 px-1.5 rounded-lg text-[11px] font-semibold border transition-colors whitespace-nowrap ${
                          prefs.multiType === opt.id
                            ? 'bg-emerald-600 border-emerald-500 text-white'
                            : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>

                  <div className="flex items-center justify-between gap-2 text-xs">
                    <label className="inline-flex items-center gap-2 cursor-pointer text-theme-primary font-semibold">
                      <input
                        type="checkbox"
                        checked={prefs.eachWay}
                        onChange={(e) => setPrefs((p) => ({ ...p, eachWay: e.target.checked }))}
                        className="accent-emerald-500 w-4 h-4 rounded"
                      />
                      Each-Way (doubles stake)
                    </label>
                    {prefs.eachWay && (
                      <select
                        aria-label="Each-way place fraction"
                        value={prefs.ewFraction}
                        onChange={(e) =>
                          setPrefs((p) => ({ ...p, ewFraction: Number(e.target.value) }))
                        }
                        className="px-2 py-1 rounded-lg bg-theme-secondary border border-theme text-xs font-semibold text-theme-primary"
                      >
                        <option value={0.25}>1/4 odds</option>
                        <option value={0.2}>1/5 odds</option>
                      </select>
                    )}
                  </div>

                  {!multiResult.valid ? (
                    <div className="rounded-xl border border-dashed border-theme p-4 text-center text-xs text-theme-secondary opacity-80">
                      {multiResult.note}. Select more fixtures from the cards to unlock {multiResult.label}.
                    </div>
                  ) : (
                    <div className="rounded-xl border border-theme bg-theme-secondary p-3.5 flex flex-col gap-1.5 text-xs">
                      <div className="flex justify-between">
                        <span className="text-theme-secondary opacity-80">Bets / Unit</span>
                        <span className="tabular font-bold text-theme-primary">
                          {multiResult.betsCount} × R{safeStake.toFixed(0)}
                        </span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-theme-secondary opacity-80">Total Outlay</span>
                        <span className="tabular font-bold text-theme-primary">
                          R {multiResult.ewTotalStake.toFixed(2)}
                        </span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-theme-secondary opacity-80">Win Return</span>
                        <span className="tabular font-semibold text-theme-primary">
                          R {multiResult.projectedWinReturn.toFixed(2)}
                        </span>
                      </div>
                      {prefs.eachWay && (
                        <div className="flex justify-between">
                          <span className="text-theme-secondary opacity-80">Place Return</span>
                          <span className="tabular font-semibold text-theme-primary">
                            R {multiResult.projectedPlaceReturn.toFixed(2)}
                          </span>
                        </div>
                      )}
                      <div className="flex justify-between pt-1.5 border-t border-theme text-sm">
                        <span className="font-semibold text-theme-primary">All-In Payout</span>
                        <span className="tabular font-bold text-emerald-400">
                          R {multiResult.projectedTotalReturn.toFixed(2)}
                        </span>
                      </div>
                      {multiResult.note && (
                        <p className="text-[11px] text-theme-secondary opacity-70 pt-1">
                          {multiResult.note}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}

              {tab === 'odds' && (
                <div className="flex flex-col gap-3">
                  <div>
                    <label
                      htmlFor="st-odds-converter"
                      className="text-xs font-semibold text-theme-secondary block mb-1.5"
                    >
                      Enter Fractional, Decimal, or American
                    </label>
                    <input
                      id="st-odds-converter"
                      type="text"
                      value={prefs.oddsInput}
                      onChange={(e) => setPrefs((p) => ({ ...p, oddsInput: e.target.value }))}
                      placeholder="e.g. 5/2, 3.50, +250, EVS"
                      className="w-full h-10 px-3 rounded-xl bg-theme-secondary border border-theme text-sm font-bold tabular text-theme-primary focus:outline-none focus:border-emerald-500/60"
                    />
                  </div>

                  {convertedDecimal ? (
                    <div className="grid grid-cols-2 gap-2.5 text-center">
                      <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                        <p className="text-[11px] text-theme-secondary opacity-70">Decimal</p>
                        <p className="text-lg font-bold tabular text-theme-primary mt-0.5">
                          {convertedDecimal.toFixed(2)}
                        </p>
                      </div>
                      <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                        <p className="text-[11px] text-theme-secondary opacity-70">Fractional</p>
                        <p className="text-lg font-bold tabular text-theme-primary mt-0.5">
                          {decimalToFractional(convertedDecimal)}
                        </p>
                      </div>
                      <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                        <p className="text-[11px] text-theme-secondary opacity-70">American</p>
                        <p className="text-lg font-bold tabular text-theme-primary mt-0.5">
                          {decimalToAmerican(convertedDecimal)}
                        </p>
                      </div>
                      <div className="rounded-xl border border-theme bg-theme-secondary p-3">
                        <p className="text-[11px] text-theme-secondary opacity-70">Implied Prob</p>
                        <p className="text-lg font-bold tabular text-emerald-400 mt-0.5">
                          {impliedProbabilityPct(convertedDecimal).toFixed(1)}%
                        </p>
                      </div>
                    </div>
                  ) : (
                    <p className="text-xs text-theme-secondary opacity-70 text-center py-4">
                      Try formats like <strong className="text-theme-primary">5/2</strong>,{' '}
                      <strong className="text-theme-primary">2.75</strong>,{' '}
                      <strong className="text-theme-primary">+150</strong>, or{' '}
                      <strong className="text-theme-primary">EVS</strong>.
                    </p>
                  )}
                </div>
              )}

              {tab === 'dutch' && (
                <div className="flex flex-col gap-3">
                  <div>
                    <label
                      htmlFor="st-dutch-stake"
                      className="text-xs font-semibold text-theme-secondary block mb-1"
                    >
                      Total Dutching Stake (ZAR)
                    </label>
                    <input
                      id="st-dutch-stake"
                      type="number"
                      min="0"
                      step="50"
                      inputMode="decimal"
                      value={prefs.dutchStake === 0 ? '' : prefs.dutchStake}
                      onChange={(e) => {
                        const val = parseFloat(e.target.value);
                        setPrefs((p) => ({
                          ...p,
                          dutchStake: Number.isFinite(val) && val >= 0 ? val : 0,
                        }));
                      }}
                      className="w-full h-10 px-3 rounded-xl bg-theme-secondary border border-theme text-sm font-bold tabular text-theme-primary focus:outline-none focus:border-emerald-500/60"
                    />
                  </div>

                  {legs.length < 2 && (
                    <div className="flex flex-col gap-1.5">
                      <p className="text-[11px] text-theme-secondary opacity-75">
                        Using manual decimal odds (or add 2+ slip legs):
                      </p>
                      <div className="grid grid-cols-3 gap-2">
                        {manualDutchOdds.map((val, idx) => (
                          <input
                            key={idx}
                            type="text"
                            aria-label={`Dutch selection ${idx + 1} odds`}
                            value={val}
                            onChange={(e) => {
                              const next: [string, string, string] = [...manualDutchOdds];
                              next[idx] = e.target.value;
                              setManualDutchOdds(next);
                            }}
                            className="h-9 px-2 rounded-lg bg-theme-secondary border border-theme text-xs font-bold tabular text-center text-theme-primary focus:outline-none focus:border-emerald-500/60"
                          />
                        ))}
                      </div>
                    </div>
                  )}

                  <div className="rounded-xl border border-theme bg-theme-secondary p-3 flex flex-col gap-2 text-xs">
                    {dutchingResult.rows.map((row) => (
                      <div
                        key={row.id}
                        className="flex items-center justify-between gap-2 pb-1.5 border-b border-theme last:border-b-0 last:pb-0"
                      >
                        <div className="min-w-0">
                          <p className="font-semibold text-theme-primary truncate">{row.label}</p>
                          <p className="text-[10px] text-theme-secondary opacity-70 tabular">
                            @{row.decimalOdds.toFixed(2)} · {row.impliedPct.toFixed(1)}%
                          </p>
                        </div>
                        <span className="tabular font-bold text-theme-primary shrink-0">
                          R {row.stake.toFixed(2)}
                        </span>
                      </div>
                    ))}
                  </div>

                  <div className="text-xs flex flex-col gap-1 pt-1">
                    <div className="flex justify-between">
                      <span className="text-theme-secondary opacity-80">Combined Book</span>
                      <span
                        className={`tabular font-bold ${
                          dutchingResult.hasEdge ? 'text-emerald-400' : 'text-amber-400'
                        }`}
                      >
                        {dutchingResult.overroundPct.toFixed(1)}%
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-theme-secondary opacity-80">Equal Payout</span>
                      <span className="tabular font-bold text-theme-primary">
                        R {dutchingResult.projectedPayout.toFixed(2)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-theme-secondary opacity-80">Net Profit</span>
                      <span
                        className={`tabular font-bold ${
                          dutchingResult.projectedProfit >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {dutchingResult.projectedProfit >= 0 ? '+' : ''}R{' '}
                        {dutchingResult.projectedProfit.toFixed(2)}
                      </span>
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* Stake & Auto-Calculated Payout Footer (shown on Slip & Multi) */}
            {(tab === 'slip' || tab === 'multi') && legs.length > 0 && (
              <div className="p-4 border-t border-theme bg-theme-secondary flex flex-col gap-2.5 shrink-0">
                <div className="flex items-center justify-between gap-2">
                  <label
                    htmlFor="football-slip-stake"
                    className="text-xs font-semibold text-theme-secondary"
                  >
                    {tab === 'multi' ? 'Unit Stake (ZAR)' : 'Stake (ZAR)'}
                  </label>
                  <div className="flex items-center gap-1">
                    {STAKE_PRESETS.map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        onClick={() => onStakeChange(preset)}
                        className={`px-2 py-0.5 rounded-md text-[11px] font-semibold tabular border transition-colors ${
                          safeStake === preset
                            ? 'bg-emerald-600 border-emerald-500 text-white'
                            : 'bg-theme-panel border-theme text-theme-secondary hover:text-theme-primary'
                        }`}
                      >
                        R{preset}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="relative">
                  <span className="absolute left-3 top-1/2 -translate-y-1/2 text-xs font-bold text-theme-secondary opacity-70 pointer-events-none">
                    R
                  </span>
                  <input
                    id="football-slip-stake"
                    type="number"
                    min="0"
                    step="10"
                    inputMode="decimal"
                    value={safeStake === 0 ? '' : safeStake}
                    onChange={(e) => {
                      const raw = parseFloat(e.target.value);
                      onStakeChange(Number.isFinite(raw) && raw >= 0 ? raw : 0);
                    }}
                    placeholder="0"
                    className="w-full h-10 pl-7 pr-3 rounded-xl bg-theme-panel border border-theme text-sm font-bold tabular text-theme-primary focus:outline-none focus:border-emerald-500/60"
                  />
                </div>

                {tab === 'slip' && (
                  <>
                    <div className="flex flex-col gap-1 text-xs border-t border-theme pt-2">
                      <div className="flex items-center justify-between">
                        <span className="text-theme-secondary opacity-80">Combined Odds</span>
                        <span className="font-bold tabular text-theme-primary">
                          {combinedOdds.toFixed(2)}
                          {oddsFormat === 'fractional'
                            ? ` (${formatOdds(combinedOdds, 'fractional')})`
                            : ''}
                        </span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-theme-secondary opacity-80">Est. Profit</span>
                        <span className="font-semibold tabular text-emerald-400">
                          +R {estimatedProfit.toFixed(2)}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-sm pt-0.5">
                        <span className="font-semibold text-theme-primary">Potential Payout</span>
                        <span className="font-bold tabular text-emerald-400">
                          R {potentialPayout.toFixed(2)}
                        </span>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={handleCopy}
                      className="w-full min-h-[42px] rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition-colors inline-flex items-center justify-center gap-1.5"
                    >
                      {copied ? (
                        <>
                          <Check className="w-4 h-4" />
                          Slip Copied
                        </>
                      ) : (
                        <>
                          <Copy className="w-4 h-4" />
                          Copy Accumulator Slip
                        </>
                      )}
                    </button>
                  </>
                )}
              </div>
            )}
          </motion.aside>
        )}
      </AnimatePresence>

      {/* Compact Floating Trigger Pill */}
      <button
        type="button"
        onClick={onToggleOpen}
        aria-expanded={isOpen}
        aria-label={isOpen ? 'Minimize bet slip' : `Open bet slip with ${legs.length} selections`}
        className={`pointer-events-auto min-h-[46px] px-4 py-2.5 rounded-full border shadow-lg flex items-center gap-2.5 text-xs font-bold transition-all ${
          legs.length > 0
            ? 'bg-emerald-600 hover:bg-emerald-500 border-emerald-400/70 text-white'
            : 'bg-theme-panel hover:border-emerald-500/50 border-theme text-theme-primary'
        }`}
      >
        <ReceiptText className="w-4 h-4 shrink-0" />
        <span className="whitespace-nowrap">Slip & Calc</span>
        <span
          className={`tabular px-1.5 py-0.5 rounded-full text-[11px] font-extrabold ${
            legs.length > 0
              ? 'bg-white/20 text-white'
              : 'bg-theme-secondary text-theme-secondary'
          }`}
        >
          {legs.length}
        </span>
        {legs.length > 0 && (
          <span className="tabular whitespace-nowrap border-l border-white/25 pl-2">
            {combinedOdds.toFixed(2)}x
          </span>
        )}
      </button>
    </div>
  );
};
