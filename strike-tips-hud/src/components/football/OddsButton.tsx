import React from 'react';
import { ArrowDown, ArrowUp } from 'lucide-react';
import { formatOdds, type OddsFormat, type OddsQuote } from './sampleData';

interface OddsButtonProps {
  label: string;
  quote: OddsQuote;
  format: OddsFormat;
  highlightEdge?: boolean;
  selected?: boolean;
  disabled?: boolean;
  onClick?: () => void;
  compact?: boolean;
}

export const OddsButton: React.FC<OddsButtonProps> = ({
  label,
  quote,
  format,
  highlightEdge = false,
  selected = false,
  disabled = false,
  onClick,
  compact = false,
}) => {
  const hasPrice = typeof quote.current === 'number' && quote.current > 1;
  const isUp = hasPrice && quote.direction === 'up';
  const isDown = hasPrice && quote.direction === 'down';
  const isDisabled = disabled || !hasPrice;

  const toneClass = selected
    ? 'bg-emerald-600 border-emerald-400 text-white shadow-sm ring-1 ring-emerald-400/50'
    : isDisabled
    ? 'bg-theme-secondary/60 border-theme text-theme-secondary opacity-60 cursor-not-allowed'
    : isUp
    ? 'bg-emerald-500/15 border-emerald-500/50 text-emerald-400'
    : isDown
    ? 'bg-rose-500/15 border-rose-500/50 text-rose-400'
    : highlightEdge
    ? 'bg-emerald-500/12 border-emerald-500/40 text-emerald-400'
    : 'bg-theme-secondary border-theme text-theme-primary hover:border-emerald-500/40';

  const ariaMovement = isUp ? ', odds rose' : isDown ? ', odds shortened' : '';

  return (
    <button
      type="button"
      onClick={isDisabled ? undefined : onClick}
      disabled={isDisabled}
      aria-pressed={selected}
      aria-label={`${label} ${formatOdds(quote.current, format)}${ariaMovement}${selected ? ', in bet slip' : ''}`}
      className={`min-h-[42px] rounded-xl border transition-all duration-200 flex items-center justify-between gap-1 ${
        compact ? 'px-2.5 py-1.5' : 'px-3 py-2 flex-col justify-center gap-0.5'
      } ${toneClass}`}
    >
      <span className={`${compact ? 'text-[11px]' : 'text-[10px]'} ${selected ? 'opacity-90' : 'opacity-75'} whitespace-nowrap`}>
        {label}
      </span>
      <span className="inline-flex items-center gap-1 tabular font-bold text-xs sm:text-sm whitespace-nowrap">
        {formatOdds(quote.current, format)}
        {isUp && <ArrowUp className={`w-3 h-3 ${selected ? 'text-white' : 'text-emerald-400'}`} aria-hidden="true" />}
        {isDown && <ArrowDown className={`w-3 h-3 ${selected ? 'text-white' : 'text-rose-400'}`} aria-hidden="true" />}
      </span>
    </button>
  );
};
