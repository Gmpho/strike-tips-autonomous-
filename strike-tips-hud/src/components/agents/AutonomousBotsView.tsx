import React from 'react';
import { motion } from 'framer-motion';
import { Bot } from 'lucide-react';
import { CopyTradingFeed } from './CopyTradingFeed';
import { AutonomousMultis } from './AutonomousMultis';

export interface AutonomousBotsViewProps {
  onNavigateFootball?: () => void;
}

/** Autonomous copy-trading personas + multibet ticket builder. */
export const AutonomousBotsView: React.FC<AutonomousBotsViewProps> = ({ onNavigateFootball }) => (
  <motion.div
    initial={{ opacity: 0, y: 10 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ duration: 0.32, ease: [0.16, 1, 0.3, 1] }}
    className="flex flex-col gap-5"
  >
    <div className="flex items-center gap-3">
      <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-sky-500/20 via-emerald-500/15 to-transparent ring-1 ring-sky-400/30 shadow-[0_0_24px_-6px_rgba(56,189,248,0.45)] flex items-center justify-center shrink-0">
        <Bot className="w-5 h-5 text-sky-400" />
      </div>
      <div className="min-w-0">
        <h2 className="text-xl sm:text-2xl font-extrabold tracking-tight text-theme-primary leading-tight">
          Autonomous Copy-Trading Bots
        </h2>
        <p className="text-xs sm:text-[13px] text-theme-secondary opacity-80 mt-0.5">
          Gatekeeper personas and balanced soccer &amp; horse-racing multibet tickets.
        </p>
      </div>
    </div>

    <AutonomousMultis onCopied={onNavigateFootball} />
    <CopyTradingFeed onCopied={onNavigateFootball} />
  </motion.div>
);
