import React from 'react';
import { motion } from 'framer-motion';
import { Bot } from 'lucide-react';
import { CopyTradingFeed } from './CopyTradingFeed';
import { AutonomousMultis } from './AutonomousMultis';

export interface AutonomousBotsViewProps {
  onNavigateFootball?: () => void;
}

/** Paid Features page: autonomous copy-trading personas + Betway-ready multis.
 *  Lives next to Football / Football Stats under Paid Features (beta-gated by
 *  the same football flag as the other paid surfaces). */
export const AutonomousBotsView: React.FC<AutonomousBotsViewProps> = ({ onNavigateFootball }) => (
  <motion.div
    initial={{ opacity: 0, scale: 0.98, y: 10 }}
    animate={{ opacity: 1, scale: 1, y: 0 }}
    transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
    className="flex flex-col gap-4"
  >
    <div className="flex items-center gap-2 flex-wrap">
      <Bot className="w-5 h-5 text-sky-400 shrink-0" />
      <h2 className="text-lg sm:text-xl font-bold tracking-tight text-theme-primary">
        Autonomous Copy-Trading Bots
      </h2>
      <span className="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300 border border-sky-500/30">
        Paid Features
      </span>
    </div>
    <p className="text-xs text-theme-secondary opacity-75 -mt-2">
      Gatekeeper personas below, plus autonomous soccer and horse-racing multis packed into
      balanced Betway tickets.
    </p>

    <AutonomousMultis onCopied={onNavigateFootball} />
    <CopyTradingFeed onCopied={onNavigateFootball} />
  </motion.div>
);
