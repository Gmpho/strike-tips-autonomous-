import React from 'react';
import { motion } from 'framer-motion';
import { MessageSquare } from 'lucide-react';
import { AIChat } from './AIChat';

export interface AgentDashboardProps {
  onNavigateFootball?: () => void;
}

/** AI Agents workspace. The Autonomous Copy-Trading Bots moved to Paid
 *  Features (`/autonomous-bots`, next to Football / Football Stats); this
 *  view now hosts AI Chat only. The `/agents` route id stays valid so older
 *  links keep resolving to chat. */
export const AgentDashboard: React.FC<AgentDashboardProps> = () => (
  <motion.div
    initial={{ opacity: 0, scale: 0.98, y: 10 }}
    animate={{ opacity: 1, scale: 1, y: 0 }}
    transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
    className="flex flex-col space-y-4 min-h-[550px]"
  >
    <div className="flex items-center gap-2">
      <MessageSquare className="w-4 h-4 text-purple-400" />
      <h2 className="text-sm font-bold tracking-tight text-theme-primary">AI Chat</h2>
      <span className="text-[10px] text-theme-secondary opacity-70">
        Copy bots live under Paid Features → Autonomous Bots
      </span>
    </div>
    <div className="flex-1 h-[calc(100vh-200px)] min-h-[500px]">
      <AIChat />
    </div>
  </motion.div>
);
