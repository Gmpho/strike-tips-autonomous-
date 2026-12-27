import * as React from 'react';
import { useEffect, useState, Suspense } from 'react';
import { useHUD } from './hooks/useHUD';
import { useTelegram } from './hooks/useTelegram';
import { usePWA } from './hooks/usePWA';
import { useSupabaseSession } from './hooks/useSupabaseSession';
import { usePromoActions } from './hooks/usePromoActions';
import { eligibleCampaigns } from './lib/campaigns';
import { regionOf, regionRank } from './lib/regions';
import { PUBLIC_VIEWS, viewFromPath } from './lib/routes';
import { PromoCarousel } from './components/promos/PromoCarousel';
import { LandingPage } from './components/landing/LandingPage';
import { GuestBanner } from './components/landing/GuestBanner';
import { UpdateToast } from './components/UpdateToast';
import { apiFetch } from './lib/api-fetch';
import type { RaceEvent, Runner } from './types';
import { Sidebar } from './components/sidebar/Sidebar.tsx';
import { WebGLErrorBoundary } from './components/visualizer/WebGLErrorBoundary';
import { Header } from './components/layout/Header';
import { FeedStaleBanner } from './components/layout/FeedStaleBanner';
import { Footer } from './components/layout/Footer';
import { BottomNav } from './components/layout/BottomNav';
import { RaceCard } from './components/RaceCard.tsx';
import { motion, AnimatePresence } from 'framer-motion';
import { X } from 'lucide-react';

// Lazy-loaded view components — split into separate chunks
const AmbientCanvas = React.lazy(() => import('./components/visualizer/AmbientCanvas').then(m => ({ default: m.AmbientCanvas })));
const AgentDashboard = React.lazy(() => import('./components/AgentDashboard').then(m => ({ default: m.AgentDashboard })));
const AutonomousBotsView = React.lazy(() => import('./components/agents/AutonomousBotsView').then(m => ({ default: m.AutonomousBotsView })));
const BankrollView = React.lazy(() => import('./components/sidebar/BankrollView').then(m => ({ default: m.BankrollView })));
const LogsView = React.lazy(() => import('./components/sidebar/LogsView').then(m => ({ default: m.LogsView })));
const SettingsView = React.lazy(() => import('./components/sidebar/SettingsView').then(m => ({ default: m.SettingsView })));
const AnalyticsView = React.lazy(() => import('./components/sidebar/AnalyticsView').then(m => ({ default: m.AnalyticsView })));
const HealingView = React.lazy(() => import('./components/sidebar/HealingView').then(m => ({ default: m.HealingView })));
const SystemVitalsView = React.lazy(() => import('./components/sidebar/SystemVitalsView').then(m => ({ default: m.SystemVitalsView })));
const DreamingView = React.lazy(() => import('./components/sidebar/DreamingView').then(m => ({ default: m.DreamingView })));
const MarketMoversView = React.lazy(() => import('./components/sidebar/MarketMoversView').then(m => ({ default: m.MarketMoversView })));
const PredictorView = React.lazy(() => import('./components/sidebar/PredictorView').then(m => ({ default: m.PredictorView })));
const LeaderboardView = React.lazy(() => import('./components/league/LeaderboardView').then(m => ({ default: m.LeaderboardView })));
const PicksView = React.lazy(() => import('./components/league/PicksView').then(m => ({ default: m.PicksView })));
const ProfileView = React.lazy(() => import('./components/league/ProfileView').then(m => ({ default: m.ProfileView })));
const ResultsView = React.lazy(() => import('./components/sidebar/ResultsView').then(m => ({ default: m.ResultsView })));
const NewsView = React.lazy(() => import('./components/sidebar/NewsView').then(m => ({ default: m.NewsView })));
const TelemetryView = React.lazy(() => import('./components/sidebar/TelemetryView').then(m => ({ default: m.TelemetryView })));
const AIChat = React.lazy(() => import('./components/AIChat').then(m => ({ default: m.AIChat })));
const RaceSimulatorView = React.lazy(() => import('./components/sidebar/RaceSimulatorView').then(m => ({ default: m.RaceSimulatorView })));
const SwarmPodcastView = React.lazy(() => import('./components/SwarmPodcastView').then(m => ({ default: m.SwarmPodcastView })));
const ExoticsView = React.lazy(() => import('./components/ExoticsView').then(m => ({ default: m.ExoticsView })));
const PdfPicksView = React.lazy(() => import('./components/pdf-picks/PdfPicksView').then(m => ({ default: m.PdfPicksView })));
const FootballView = React.lazy(() => import('./components/football/FootballView').then(m => ({ default: m.FootballView })));
const FootballStatsView = React.lazy(() => import('./components/football/FootballStatsView').then(m => ({ default: m.FootballStatsView })));
const HowToBetPage = React.lazy(() => import('./components/pages/HowToBetPage').then(m => ({ default: m.HowToBetPage })));
const FAQPage = React.lazy(() => import('./components/pages/FAQPage').then(m => ({ default: m.FAQPage })));
const BettingRulesPage = React.lazy(() => import('./components/pages/BettingRulesPage').then(m => ({ default: m.BettingRulesPage })));
const TermsPage = React.lazy(() => import('./components/pages/TermsPage').then(m => ({ default: m.TermsPage })));
const PrivacyPage = React.lazy(() => import('./components/pages/PrivacyPage').then(m => ({ default: m.PrivacyPage })));
const DisclaimerPage = React.lazy(() => import('./components/pages/DisclaimerPage').then(m => ({ default: m.DisclaimerPage })));
const ResponsiblePage = React.lazy(() => import('./components/pages/ResponsiblePage').then(m => ({ default: m.ResponsiblePage })));
const ContactPage = React.lazy(() => import('./components/pages/ContactPage').then(m => ({ default: m.ContactPage })));
const SupportPage = React.lazy(() => import('./components/pages/SupportPage').then(m => ({ default: m.SupportPage })));

const ViewFallback = () => (
  <div className="flex-1 flex items-center justify-center min-h-[300px]">
    <div className="w-8 h-8 border-2 border-purple-500/20 border-t-purple-500 rounded-full animate-spin" />
  </div>
);

// Route ids, aliases and path resolution live in lib/routes.ts so a rename
// can be tested against the URLs people actually have saved.
function getViewFromPath(): string {
  const saved = typeof localStorage !== 'undefined' ? localStorage.getItem('strike_active_view') : null;
  return viewFromPath(window.location.pathname, saved);
}

export const App: React.FC = () => {
  const [activeView, setActiveView] = useState(() => getViewFromPath());

  // Sync URL with activeView
  useEffect(() => {
    const handlePopState = () => setActiveView(getViewFromPath());
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, []);

  const navigate = (view: string) => {
    setActiveView(view);
    window.history.pushState(null, '', `/${view}`);
    localStorage.setItem('strike_active_view', view);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  // Races used to "disappear" from the dashboard as the global card grew:
  // only the first 18 insertion-ordered events were rendered. Default to the
  // full card (the same set /picks shows) and let users opt into a quick view.
  const [showAllRaces, setShowAllRaces] = useState(true);
  const [pendingRaceEvent, setPendingRaceEvent] = useState<RaceEvent | null>(null);
  const [pendingRunner, setPendingRunner] = useState<Runner | undefined>(undefined);

  // The three.js ambient canvas is decorative and heavy (~840KB). Mount it only on
  // capable desktops, and defer it until after LCP so it never blocks first paint.
  const canUseAmbient = typeof window !== 'undefined' &&
    window.innerWidth >= 1024 &&
    !('ontouchstart' in window) &&
    !((navigator.maxTouchPoints ?? 0) > 0);
  const [ambientMounted, setAmbientMounted] = useState(false);

  useEffect(() => {
    if (!canUseAmbient) return;
    const t = window.setTimeout(() => setAmbientMounted(true), 1800);
    return () => window.clearTimeout(t);
  }, [canUseAmbient]);

  const state = useHUD();
  useTelegram();
  const { hasUpdate, updateSW } = usePWA();
  // Google-auth gate (Oct-2026): logged-out users see the landing page.
  // Inactive when Supabase keys are absent, so existing deploys keep working.
  const { configured: authOn, loading: authLoading, session } = useSupabaseSession();
  // NOTE: every hook must stay above the logged-out early return below —
  // hooks after a conditional return crash React (#300) for logged-out users.
  const promoAction = usePromoActions(navigate);
  const { isInstallable, isInstalled } = usePWA();

  // Load backend configuration at startup to sync sound prompts state to localStorage
  useEffect(() => {
    apiFetch('/api/config')
      .then(r => r.ok ? r.json() : null)
      .then(data => {
        if (data && data.soundEnabled !== undefined) {
          localStorage.setItem('strike_sound_enabled', String(data.soundEnabled));
        }
        if (data && data.valueBetAlerts !== undefined) {
          localStorage.setItem('strike_value_bet_alerts', String(data.valueBetAlerts));
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    localStorage.setItem('strike_active_view', activeView);
  }, [activeView]);

  useEffect(() => {
    if (state.systemHealth.cpu > 60) {
      document.body.classList.add('low-power');
    } else {
      document.body.classList.remove('low-power');
    }
  }, [state.systemHealth.cpu]);

  const handleMobileNav = (view: string) => {
    navigate(view);
    setIsMobileMenuOpen(false);
  };

  if (authOn && !authLoading && !session && !PUBLIC_VIEWS.includes(activeView)) {
    return <LandingPage />;
  }
  const isGuest = authOn && !authLoading && !session;

  const renderView = () => {
    const hasCachedData = Object.keys(state.events).length > 0 || (state.bankroll?.balance != null && state.bankroll.balance > 0);

    if (!hasCachedData && activeView === 'dashboard') {
      // We have already received an authoritative snapshot (lastSyncTs set)
      // and it holds zero races. Showing the skeleton forever made a real
      // empty board look like a stuck boot; say so plainly instead.
      if (state.lastSyncTs > 0) {
        return (
          <div key="empty-state" className="flex flex-col items-center justify-center gap-2 min-h-[50vh] w-full text-center">
            <p className="text-sm font-black uppercase tracking-widest text-theme-primary">
              No races on the card right now
            </p>
            <p className="text-[10px] text-slate-500 font-bold uppercase tracking-widest">
              Last checked {new Date(state.lastSyncTs).toLocaleTimeString()} — the odds monitor refreshes every 5 minutes
            </p>
          </div>
        );
      }
      return (
        <div key="loading-state" className="flex flex-col gap-4 min-h-[50vh] w-full">
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5 sm:gap-4 md:gap-6 w-full">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="hud-card p-5 sm:p-6 rounded-2xl sm:rounded-3xl border border-theme bg-theme-panel" aria-hidden="true">
                <div className="w-2/3 h-4 rounded-full bg-white/5 animate-pulse mb-5" />
                <div className="w-full h-28 rounded-2xl bg-white/5 animate-pulse mb-5" />
                <div className="w-1/3 h-4 rounded-full bg-white/5 animate-pulse" />
              </div>
            ))}
          </div>
          <p className="text-[9px] text-slate-500 font-black uppercase tracking-widest animate-pulse text-center mt-4">
            Initializing Neural Link...
          </p>
        </div>
      );
    }

    // Region order mirrors the meeting source: South Africa first (home
    // punter), then UK & Ireland, then the rest. Within a region, soonest off
    // first so a meeting starting now (Turffontein) is not buried under
    // courses that only race later.
    const offMinutes = (t: string) => {
      const [h, m] = String(t || '').split(':').map(Number);
      return Number.isFinite(h) && Number.isFinite(m) ? h * 60 + m : 24 * 60;
    };
    const events = Object.values(state.events).sort((a, b) => {
      const byRegion = regionRank(regionOf(a.course)) - regionRank(regionOf(b.course));
      if (byRegion) return byRegion;
      const byOff = offMinutes(a.t) - offMinutes(b.t);
      if (byOff) return byOff;
      const byCourse = String(a.course || '').localeCompare(String(b.course || ''));
      return byCourse || (Number(a.raceNumber || 0) - Number(b.raceNumber || 0));
    });
    const MAX_VISIBLE_CARDS = 18;
    // Quick view slices the region-ordered card, so on a full SA + UK afternoon
    // the first 18 cards are never USA — a Gulfstream card could not be reached
    // at all. USA stays visible in quick view (Dec-2026).
    const visibleEvents = showAllRaces
      ? events
      : [
          ...events.slice(0, MAX_VISIBLE_CARDS),
          ...events.slice(MAX_VISIBLE_CARDS).filter((e) => regionOf(e.course) === 'USA'),
        ];

    switch (activeView) {
      case 'dashboard':
        return (
          <div className="flex flex-col gap-4 w-full">
            <PromoCarousel
              campaigns={eligibleCampaigns({
                loggedIn: !!session,
                telegramLinked: (() => { try { const v = localStorage.getItem('strike_telegram_linked'); return v === '1' ? true : v === '0' ? false : null; } catch { return null; } })(),
                pwa: isInstalled ? 'installed' : isInstallable ? 'installable' : 'browser',
                view: 'dashboard',
              })}
              onAction={promoAction}
            />
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5 sm:gap-4 md:gap-6 w-full">
              {visibleEvents.map((event, idx) => (
                <RaceCard
                  key={event.id}
                  event={event as RaceEvent}
                  idx={idx}
                  onExecutePosition={(ev) => {
                    setPendingRunner(undefined);
                    setPendingRaceEvent(ev);
                    navigate('chat');
                  }}
                  onExecuteRunner={(ev, runner) => {
                    setPendingRunner(runner);
                    setPendingRaceEvent(ev);
                    navigate('chat');
                  }}
                  onSimulateRace={(ev) => {
                    setPendingRaceEvent(ev);
                    navigate('simulator');
                  }}
                />
              ))}
            </div>
            {events.length > MAX_VISIBLE_CARDS && (
              <button
                onClick={() => setShowAllRaces(v => !v)}
                className="mx-auto py-3 px-8 bg-purple-500/10 border border-purple-500/30 hover:bg-purple-500/20 rounded-2xl text-purple-300 hover:text-white transition-all text-xs font-black uppercase tracking-wider mt-4"
              >
                {showAllRaces ? `Quick view (${MAX_VISIBLE_CARDS})` : `Show All ${events.length} Races`}
              </button>
            )}
          </div>
        );
      case 'agents':
        return <Suspense key="agents-view" fallback={<ViewFallback />}><AgentDashboard /></Suspense>;
      case 'chat':
        return <Suspense key="chat-view" fallback={<ViewFallback />}><AIChat initialRaceEvent={pendingRaceEvent ?? undefined} initialRunner={pendingRunner} /></Suspense>;
      case 'podcast':
      case 'tts':
        return <Suspense key="podcast-view" fallback={<ViewFallback />}><SwarmPodcastView /></Suspense>;
      case 'exotics':
        return <Suspense key="exotics-view" fallback={<ViewFallback />}><ExoticsView /></Suspense>;
      case 'pdf-picks':
        return <Suspense key="pdf-picks-view" fallback={<ViewFallback />}><PdfPicksView /></Suspense>;
      case 'football':
        return (
          <Suspense key="football-view" fallback={<ViewFallback />}>
            <FootballView onOpenStats={() => navigate('football-stats')} />
          </Suspense>
        );
      case 'football-stats':
        return (
          <Suspense key="football-stats-view" fallback={<ViewFallback />}>
            <FootballStatsView onOpenLiveMatches={() => navigate('football')} />
          </Suspense>
        );
      case 'autonomous-bots':
        return (
          <Suspense key="autonomous-bots-view" fallback={<ViewFallback />}>
            <AutonomousBotsView onNavigateFootball={() => navigate('football')} />
          </Suspense>
        );
      case 'bankroll':
        return <Suspense key="bankroll-view" fallback={<ViewFallback />}><BankrollView /></Suspense>;
      case 'analytics':
        return <Suspense key="analytics-view" fallback={<ViewFallback />}><AnalyticsView /></Suspense>;
      case 'logs':
        return <Suspense key="logs-view" fallback={<ViewFallback />}><LogsView /></Suspense>;
      case 'settings':
        return <Suspense key="settings-view" fallback={<ViewFallback />}><SettingsView /></Suspense>;
      case 'healing':
        return <Suspense key="healing-view" fallback={<ViewFallback />}><HealingView /></Suspense>;
      case 'vitals':
        return <Suspense key="vitals-view" fallback={<ViewFallback />}><SystemVitalsView /></Suspense>;
      case 'news':
        return <Suspense key="news-view" fallback={<ViewFallback />}><NewsView /></Suspense>;
      case 'telemetry':
        return <Suspense key="telemetry-view" fallback={<ViewFallback />}><TelemetryView /></Suspense>;
      case 'dreaming':
        return <Suspense key="dreaming-view" fallback={<ViewFallback />}><DreamingView /></Suspense>;
      case 'market-movers':
        return <Suspense key="market-movers-view" fallback={<ViewFallback />}><MarketMoversView /></Suspense>;
      case 'predictor':
        return <Suspense key="predictor-view" fallback={<ViewFallback />}><PredictorView /></Suspense>;
      case 'results':
        return <Suspense key="results-view" fallback={<ViewFallback />}><ResultsView /></Suspense>;
      case 'leaderboard':
        return <Suspense key="leaderboard-view" fallback={<ViewFallback />}><LeaderboardView /></Suspense>;
      case 'picks':
        return <Suspense key="picks-view" fallback={<ViewFallback />}><PicksView /></Suspense>;
      case 'profile':
        return <Suspense key="profile-view" fallback={<ViewFallback />}><ProfileView /></Suspense>;
      case 'simulator':
        return (
          <Suspense key="simulator-view" fallback={<ViewFallback />}>
            <RaceSimulatorView initialRaceEvent={pendingRaceEvent ?? undefined} onNavigate={navigate} />
          </Suspense>
        );
      case 'privacy':
        return <Suspense key="privacy-view" fallback={<ViewFallback />}><PrivacyPage /></Suspense>;
      case 'terms':
        return <Suspense key="terms-view" fallback={<ViewFallback />}><TermsPage /></Suspense>;
      case 'disclaimer':
        return <Suspense key="disclaimer-view" fallback={<ViewFallback />}><DisclaimerPage /></Suspense>;
      case 'how-to-bet':
        return <Suspense key="how-to-bet-view" fallback={<ViewFallback />}><HowToBetPage /></Suspense>;
      case 'faq':
        return <Suspense key="faq-view" fallback={<ViewFallback />}><FAQPage /></Suspense>;
      case 'betting-rules':
        return <Suspense key="betting-rules-view" fallback={<ViewFallback />}><BettingRulesPage /></Suspense>;
      case 'responsible':
        return <Suspense key="responsible-view" fallback={<ViewFallback />}><ResponsiblePage /></Suspense>;
      case 'contact':
        return <Suspense key="contact-view" fallback={<ViewFallback />}><ContactPage /></Suspense>;
      case 'support':
        return <Suspense key="support-view" fallback={<ViewFallback />}><SupportPage /></Suspense>;
      default:
        return <div key="default-view" className="text-theme-primary p-6 sm:p-12">Select a module</div>;
    }
  };

  return (
    <div className="min-h-screen min-h-[100dvh] w-full max-w-full overflow-x-hidden bg-theme-primary text-theme-primary selection:bg-purple-500/30 relative flex flex-col">
      {/* Ambient Background Layer (Fixed) */}
      <div className="fixed inset-0 z-0 pointer-events-none">
        <WebGLErrorBoundary>
          <Suspense fallback={<div className="absolute inset-0 z-0 pointer-events-none"
            style={{background: 'radial-gradient(ellipse at center, rgba(168,85,247,0.08) 0%, transparent 70%)'}} />}>
            {ambientMounted && <AmbientCanvas />}
          </Suspense>
        </WebGLErrorBoundary>
      </div>

      {/* Mobile menu overlay */}
      <AnimatePresence>
        {isMobileMenuOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="fixed inset-0 z-50 bg-black/70 backdrop-blur-md md:hidden"
            onClick={() => setIsMobileMenuOpen(false)}
          >
            <motion.aside
              initial={{ x: -320 }}
              animate={{ x: 0 }}
              exit={{ x: -320 }}
              transition={{ type: "spring", damping: 25, stiffness: 300 }}
              className="w-72 max-w-[80vw] h-full bg-theme-panel border-r border-theme overflow-y-auto custom-scrollbar"
              onClick={e => e.stopPropagation()}
            >
              <div className="flex justify-between items-center p-4 border-b border-theme">
                <span className="text-xs font-black text-purple-400 uppercase tracking-widest">Navigation</span>
                <button
                  onClick={() => setIsMobileMenuOpen(false)}
                  aria-label="Close menu"
                  className="p-2 rounded-lg bg-theme-secondary hover:bg-purple-500/10 text-theme-secondary hover:text-purple-400 transition-all border border-theme"
                >
                  <X size={18} />
                </button>
              </div>
              <Sidebar
                activeView={activeView}
                setActiveView={handleMobileNav}
                isCollapsed={false}
                onToggle={() => setIsMobileMenuOpen(false)}
              />
            </motion.aside>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="flex flex-col md:flex-row flex-1 w-full max-w-full min-h-0">
        {/* Desktop sidebar */}
        <aside className="hidden md:block shrink-0">
          <div className={`${isSidebarCollapsed ? 'w-0 overflow-hidden opacity-0 px-0' : 'w-64'} h-screen sticky top-0 shrink-0 border-r border-theme bg-theme-panel transition-all duration-300 ease-in-out z-30`}>
            <Sidebar
              activeView={activeView}
              setActiveView={navigate}
              isCollapsed={isSidebarCollapsed}
              onToggle={() => setIsSidebarCollapsed(!isSidebarCollapsed)}
            />
          </div>
        </aside>

        <main className="flex-1 min-w-0 relative z-10 flex flex-col w-full max-w-full">
          {/* Header */}
          <div className="sticky top-0 z-20 px-3 sm:px-6 md:px-8 lg:px-12 pt-3 sm:pt-4 md:pt-6 pb-2.5 sm:pb-3 md:pb-4 bg-theme-panel/95 backdrop-blur-xl border-b border-theme w-full shadow-xs">
            <Header
              onToggleSidebar={() => setIsMobileMenuOpen(true)}
              isSidebarCollapsed={isSidebarCollapsed}
              onNavigate={navigate}
            />
          </div>

          {/* Main Content Area: Responsive padding with safe bottom space for mobile navigation dock */}
          <div className="px-3 sm:px-6 md:px-8 lg:px-12 py-4 sm:py-6 md:py-8 pb-24 md:pb-8 flex-1 flex flex-col min-h-0 w-full max-w-full">
            <div className="w-full flex-1 flex flex-col min-h-0 max-w-7xl mx-auto">
              {isGuest && <GuestBanner />}
              <FeedStaleBanner />
              <AnimatePresence>
                <motion.div
                  key={activeView}
                  className="flex-1 flex flex-col min-h-0 w-full"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  transition={{ duration: 0.12 }}
                >
                  {renderView()}
                </motion.div>
              </AnimatePresence>
            </div>
          </div>

          {/* Footer */}
          <Footer />
        </main>
      </div>

      {/* Mobile Bottom Navigation Dock */}
      <BottomNav
        activeView={activeView}
        setActiveView={navigate}
        onOpenMenu={() => setIsMobileMenuOpen(true)}
        liveRacesCount={Object.keys(state.events).length}
      />

      <UpdateToast visible={hasUpdate} onUpdate={updateSW} />
    </div>
  );
};
