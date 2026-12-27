# Strike Tips - Architecture Documentation (v2.3 - December 2026)

## System Overview

Strike Tips is built on a modular skill-based architecture inspired by agent systems. Each skill is self-contained and can operate independently.

```mermaid
%%{
  init: {
    'theme': 'base',
    'themeVariables': {
      'primaryColor': '#1E3A5F',
      'primaryTextColor': '#FFF',
      'primaryBorderColor': '#2563EB',
      'lineColor': '#94A3B8',
      'secondaryColor': '#0F172A',
      'tertiaryColor': '#1E293B'
    }
  }
}%%
graph TB
    subgraph TITLE["🏇 STRIKE TIPS SYSTEM v2.3 — core_agent/"]
        direction LR
    end
    style TITLE fill:#1E3A5F,stroke:#2563EB,stroke-width:3px,color:#FFD700,font-size:16px

    %% ─── FRONTEND ───
    subgraph FE["🎨 Frontend Layer"]
        HUD["Web HUD<br/>(Vite + React 19 + Three.js)<br/>Cloudflare Pages"]
    end
    style FE fill:#1E3A5F,stroke:#3B82F6,stroke-width:2px,color:#DBEAFE

    %% ─── BACKEND ───
    subgraph BE["⚙️ Backend — FastAPI (Port 8000)"]
        SB["🧠 Strike Brain<br/>(Singleton)"]
        MP["🤖 ModelPipeline"]
        INTENT["⚡ IntentClassifier<br/>(Regex ~0ms)"]
        ORCH["🔀 UnifiedOrchestrator"]
        POD["🎙️ Swarm Podcast<br/>(PodcastService)"]
        SB --- MP
        MP --- INTENT
        MP --- ORCH
        MP --- POD
    end
    style BE fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#D1FAE5

    %% ─── SKILL LAYER ───
    subgraph SKILLS["🧩 Domain Skills"]
        RA["🏇 Race Analysis<br/>• Value Engine<br/>• Kelly Staking<br/>• Form Analysis"]
        BGOV["💰 Bankroll Governor<br/>• Max 5% Rule<br/>• Daily Loss Limits<br/>• P&L Tracking"]
        LEAGUE["🏆 Predictor League<br/>• Scoring / Rollups<br/>• Picks & Lock Window<br/>• Settlement"]
        NOTIF["📱 Notifications<br/>• Daily Tips<br/>• Bet Alerts<br/>• Results"]
    end
    style SKILLS fill:#4C1D95,stroke:#8B5CF6,stroke-width:2px,color:#EDE9FE
    ORCH --> RA & BGOV & LEAGUE & NOTIF

    %% ─── FALLBACK CHAIN ───
    subgraph FALLBACK["⬇️ LLM Fallback Chain"]
        GROQ["Groq Cloud<br/>llama-3.3-70b"]
        GEMINI["Gemini Chain<br/>2.0-flash→2.5-flash→2.5-pro"]
        LOCAL["Ollama Local<br/>racing_llama, racing_qwen<br/>func_gemma, lfm_racing, ds_racing"]
    end
    style FALLBACK fill:#312E81,stroke:#6366F1,stroke-width:2px,color:#E0E7FF
    ORCH -.- GROQ --> GEMINI --> LOCAL

    %% ─── MEMORY ───
    subgraph MEMORY["💾 Memory Systems"]
        CHROMA["ChromaDB<br/>(Cloud / Local)"]
        HONCHO["Honcho<br/>(User Memory + Dreams)"]
        EMBED["Embedding: Ollama→Gemini→Default"]
    end
    style MEMORY fill:#164E63,stroke:#06B6D4,stroke-width:2px,color:#CFFAFE
    INTENT -.-> CHROMA & HONCHO
    CHROMA --- EMBED

    %% ─── DATA LAYER ───
    subgraph DATA["🗄️ Data Ingestion"]
        TAB["📄 TAB4Racing<br/>(Racecards)"]
        PARSER["🔧 Adaptive Parser<br/>(Self-Healing)"]
        ODMON["👁️ Live Odds Monitor<br/>(Playwright)"]
        PDF["📑 PDF Harvester<br/>(Form Guides)"]
        FEED["📊 Results Feeds<br/>Raceform / OTB / ATR"]
    end
    style DATA fill:#1F2937,stroke:#6B7280,stroke-width:2px,color:#F3F4F6
    SB --> TAB & PARSER & ODMON & PDF
    LEAGUE --> FEED

    %% ─── BACKGROUND ───
    subgraph BG["⏰ Background Processes"]
        HEART["💓 Heartbeat<br/>(Every 5 min)"]
        DREAM["💭 Dream Engine<br/>(Simulation)"]
        SEARCH["🔍 Web Search<br/>(DuckDuckGo)"]
        LEARN["📊 Learning Engine<br/>(Bayesian)"]
        RESULT["✅ Result Tracker<br/>(Auto-Settle)"]
        PODCRON["🎙️ Daily Podcast<br/>(05:00 + 09:30 SAST)"]
    end
    style BG fill:#374151,stroke:#9CA3AF,stroke-width:2px,color:#F9FAFB
    HEART --> DREAM --> SEARCH
    ORCH --> LEARN & RESULT
    POD --> PODCRON

    %% ─── EXTERNAL ───
    subgraph EXT["🌐 External Services"]
        TELE["Telegram Bot"]
        DDG["DuckDuckGo API"]
    end
    style EXT fill:#1F2937,stroke:#6B7280,stroke-width:1px,color:#D1D5DB
    NOTIF --> TELE
    SEARCH --> DDG

    %% ─── CONNECTIONS ───
    HUD --> SB
    TELE -.-> ORCH
```

---

## Docker 3-Container Architecture

```mermaid
%%{
  init: {
    'theme': 'base',
    'themeVariables': {
      'primaryColor': '#1E3A5F',
      'primaryTextColor': '#FFF',
      'primaryBorderColor': '#2563EB',
      'lineColor': '#94A3B8'
    }
  }
}%%
graph LR
    subgraph DOCKER["🐳 Docker Compose — 3-Container Architecture"]
        direction LR

        subgraph BOT["Strike Bot 🖥️"]
            direction TB
            API["FastAPI Server<br/>Port: 8000"]
            SWAGGER["📘 Swagger: /docs"]
            AGENT["/api/agent"]
            BETTING["/api/betting"]
            BOT_APPS["/api/betting/history<br/>/api/betting/account-summary"]
        end
        style BOT fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#D1FAE5

        subgraph OLLAMA["Ollama 🤖"]
            direction TB
            LLM_LOCAL["Local LLMs<br/>Port: 11434"]
            M1["racing_llama"]
            M2["racing_qwen"]
            M3["func_gemma"]
            M4["lfm_racing"]
            M5["ds_racing"]
        end
        style OLLAMA fill:#4C1D95,stroke:#8B5CF6,stroke-width:2px,color:#EDE9FE

        subgraph MONITOR["Odds Monitor 👁️"]
            direction TB
            SCRAPER["Playwright Scraper"]
            CPU["CPU: 0.8 core"]
            RAM["RAM: 1.5 GB"]
        end
        style MONITOR fill:#78350F,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7
    end
    style DOCKER fill:#0F172A,stroke:#475569,stroke-width:2px,color:#E2E8F0

    BOT <--> OLLAMA
    BOT <--> MONITOR
    BOT --- SHARED["📁 Shared Volume: /app"]
    OLLAMA --- GPU["🎮 WSL2 Intel GPU"]
    MONITOR --- NET["🌐 Bridge Network"]
```

---

## Skill Architecture

### Race Analysis Skill

```
core_agent/skills/race_analysis/
├── __init__.py
├── analyzer.py          # Core value bet engine
└── form_analyzer.py     # Form-based probability estimation

Key Classes:
- RaceAnalyzer: Main analysis engine
- ValueBet: Value bet data structure
- FormAnalyzer: Form parsing and rating
```

**Value Bet Algorithm:**

```python
1. Calculate Implied Probability = 1 / Decimal Odds
2. Get Estimated Probability from form analysis
3. Calculate Edge = Estimated - Implied
4. If Edge >= 5%:
   a. Calculate Kelly Stake = (bp - q) / b
   b. Apply Half-Kelly for safety
   c. Cap at 5% of bankroll
   d. Return ValueBet
```

### Bankroll Governor Skill

```
core_agent/skills/bankroll_manager/
├── __init__.py
└── governor.py          # Bankroll discipline enforcement

Key Classes:
- BankrollGovernor: Main controller
- BetRecord: Individual bet tracking
- DailyStats: Daily aggregation
```

**Discipline Rules:**

```python
HARD_LIMITS = {
    "max_bet_percent": 5.0,      # Never >5% on single bet
    "daily_loss_limit": 20.0,    # Stop after 20% loss
    "max_drawdown": 50.0,        # Stop if down 50% from peak
    "min_edge": 5.0,             # Only bet with 5%+ edge
}
```

### Model Pipeline (AI Agents)

```
core_agent/agent/
├── context.py            # ContextBuilder (snapshot + memory grounding)
├── loop.py               # Telegram / chat routing
├── runner.py             # Streaming response runner
├── session.py            # Session state
└── providers/            # TaskRouter + Groq / Gemini / Ollama adapters
```

**Model Specialties:**

| Model | Role | Specialty | Fallback |
|-------|------|-----------|----------|
| `racing_llama` | Router | Fast reads, synthesis | → `racing_qwen` |
| `racing_qwen` | Fast reads | Balance, odds, status | → `local:llama3.2:1b` |
| `func_gemma` | Write ops | Record, update bets | → Groq cloud |
| `lfm_racing` | Deep analysis | Race evaluation, daily scan | → Gemini cloud |
| `ds_racing` | Reasoning | Probability edge calc | → `kimi-k2.5:cloud` |

---

## Data Flow

### Daily Scan Flow

```mermaid
%%{
  init: {
    'theme': 'base',
    'themeVariables': {
      'primaryColor': '#1E3A5F',
      'primaryTextColor': '#FFF',
      'primaryBorderColor': '#2563EB',
      'lineColor': '#94A3B8'
    }
  }
}%%
graph LR
    classDef scheduler fill:#1E3A5F,stroke:#3B82F6,stroke-width:2px,color:#DBEAFE
    classDef scraper fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#D1FAE5
    classDef analyzer fill:#4C1D95,stroke:#8B5CF6,stroke-width:2px,color:#EDE9FE
    classDef notify fill:#78350F,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7
    classDef parse fill:#1F2937,stroke:#6B7280,stroke-width:2px,color:#F3F4F6

    SCHED["Scheduler<br/>(05:00 & 09:30 SAST)"]
    SCRAPER["Scraper<br/>(TAB4Racing / Betway)"]
    ANALYZER["Analyzer<br/>(Value Engine)"]
    TG["Telegram<br/>(Notify)"]
    PARSE["HTML Parse"]
    FORM["Form Analysis"]

    SCHED --> SCRAPER --> ANALYZER --> TG
    SCRAPER --> PARSE
    ANALYZER --> FORM
    class SCHED scheduler
    class SCRAPER scraper
    class ANALYZER analyzer
    class TG notify
    class PARSE parse
    class FORM parse
```

> Modal schedules (Africa/Johannesburg): `daily_scan` 05:00, `value_scan`
> 09:30, `usa_scan` 18:15 & 00:15, `run_odds_monitor` every 5 minutes (also
> carries the league backfill/settlement tick). `europe_scan` is manual-only.
> The autonomous Swarm Podcast is generated from `daily_scan` and `value_scan`
> (idempotent per UTC day).

### Bet Placement Flow

```mermaid
%%{
  init: {
    'theme': 'base',
    'themeVariables': {
      'primaryColor': '#1E3A5F',
      'primaryTextColor': '#FFF',
      'primaryBorderColor': '#2563EB',
      'lineColor': '#94A3B8'
    }
  }
}%%
graph LR
    classDef user fill:#1E3A5F,stroke:#3B82F6,stroke-width:2px,color:#DBEAFE
    classDef gov fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#D1FAE5
    classDef validate fill:#4C1D95,stroke:#8B5CF6,stroke-width:2px,color:#EDE9FE
    classDef record fill:#164E63,stroke:#06B6D4,stroke-width:2px,color:#CFFAFE
    classDef confirm fill:#78350F,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7

    USER["User Input"]
    GOV["Governor Check"]
    VALIDATE["Validate Rules"]
    RECORD["Record Bet"]
    CONFIRM["Telegram Confirm"]

    USER --> GOV --> VALIDATE --> RECORD
    VALIDATE --> CONFIRM
    class USER user
    class GOV gov
    class VALIDATE validate
    class RECORD record
    class CONFIRM confirm
```

### AI Pipeline Flow

```mermaid
%%{
  init: {
    'theme': 'base',
    'themeVariables': {
      'primaryColor': '#1E3A5F',
      'primaryTextColor': '#FFF',
      'primaryBorderColor': '#2563EB',
      'lineColor': '#94A3B8'
    }
  }
}%%
graph TD
    classDef query fill:#1E3A5F,stroke:#3B82F6,stroke-width:2px,color:#DBEAFE
    classDef intent fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#D1FAE5
    classDef tool fill:#4C1D95,stroke:#8B5CF6,stroke-width:2px,color:#EDE9FE
    classDef response fill:#78350F,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7
    classDef fallback fill:#164E63,stroke:#06B6D4,stroke-width:2px,color:#CFFAFE

    USER["User Message<br/>'balance?'"]
    INTENT["Intent Classifier<br/>(~0ms)"]
    TOOLS["Direct Tools<br/>(Python)"]
    RESP["Response Synthesis"]
    FALLBACK["Fallback LLM<br/>(Ollama)"]
    MEMORY["Memory Grounding<br/>(ChromaDB + Honcho)"]

    USER --> INTENT --> TOOLS --> RESP
    TOOLS --> FALLBACK
    TOOLS --> MEMORY
    class USER query
    class INTENT intent
    class TOOLS tool
    class RESP response
    class FALLBACK fallback
    class MEMORY fallback
```

### League Picks, Results & Settlement Flow

```mermaid
graph LR
    classDef user fill:#1E3A5F,stroke:#3B82F6,stroke-width:2px,color:#DBEAFE
    classDef feed fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#D1FAE5
    classDef store fill:#164E63,stroke:#06B6D4,stroke-width:2px,color:#CFFAFE
    classDef board fill:#4C1D95,stroke:#8B5CF6,stroke-width:2px,color:#EDE9FE
    classDef warn fill:#78350F,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7

    PUNTER["Punter (Supabase JWT)<br/>PicksView.tsx"]
    API["POST /api/league/picks<br/>one pick/race · locks off−5min"]
    PICKLOG["data/league_picks.jsonl"]
    BACKFILL["run_odds_monitor cron<br/>backfill_missing_results(14d, 2)"]
    FEEDS["Raceform (SA)<br/>OTB (UK/IE/HK/USA)<br/>ATR card evidence"]
    CONFIRMED["confirmed_results.jsonl<br/>(append-only, idempotent)"]
    SETTLE["settle_open_picks()<br/>score top 4 · non-runner void<br/>expire unprovable after 7d"]
    BOARD["/api/league/board<br/>LeaderboardView.tsx"]
    OTB["OTB caveat: Modal egress 403<br/>host fetch + operator ingest"]

    PUNTER --> API --> PICKLOG
    BACKFILL --> FEEDS --> CONFIRMED --> SETTLE
    SETTLE --> PICKLOG --> BOARD
    FEEDS -. "automatic fetch blocked" .-> OTB
    class PUNTER user
    class API user
    class PICKLOG store
    class CONFIRMED store
    class BACKFILL feed
    class FEEDS feed
    class SETTLE feed
    class BOARD board
    class OTB warn
```

Key rules (full detail in [`LEAGUE_SETTLEMENT.md`](LEAGUE_SETTLEMENT.md)):

- **No guessed results.** Only confirmed official cards settle picks; a
  winner-only archive can confirm a win but never a loss; a partial card that
  cannot prove the top 4 leaves the pick pending.
- **Honest expiry.** Picks with missing or unprovable evidence expire as
  `expired` (`void=true`, 0 points) after `PICK_EXPIRY_DAYS = 7`.
- **Race identity.** Settlement resolves by numbered/off-time card agreement;
  a numbered card that holds the picked horse is trusted even when a stored
  off time collides with another race (Wolverhampton R5–R9 Dec-2026).
- **Volume freshness.** The scheduled tick reads the latest volume copy,
  writes atomically and commits only when something settled.

### Swarm Podcast, PDF Picks & Leaderboard Surfaces

```
SwarmPodcastView.tsx ──► /api/podcast/{episodes,generate,context}
        │  (Pages Function: /api/podcast/synthesize-line, generate fallback)
        ▼
podcast_service.py ── Gemini 3.8 Flash / Gemma 4 / Groq scripts
        │              Gemini 3.1 Flash TTS → Groq Orpheus fallback
        ▼
data/podcasts.json (Modal volume, latest 30)

PdfPicksView.tsx ──► /api/racing/pdf-enrichment (cache-only Winning Form)
        │              /api/racing/exotics (latest plays)
        ▼
jsPDF A4 racecard built client-side (download / Web Share)

LeaderboardView.tsx ──► /api/league/board
        │                /api/league/tipster/{slug}
        │                /api/league/formula
        ▼
Human board vs System board (never mixed) · 5-tip qualification
7-day inactivity decay · Record/Players/Meetings/Formula tabs
```

- **Podcast:** autonomous daily episode (SA+UK+USA; UK+USA on SA dark days)
  triggered from `daily_scan` and `value_scan`; engine selector in UI;
  line-by-line TTS with device-voice fallback; local-storage episode cache.
- **PDF Picks:** beta-gated (`pdfPicks`, env `VITE_BETA_PDF_PICKS`, `?beta=1/0`),
  null values print `—`, sources named honestly, no bookmaker names.
- **Leaderboard:** public; `MIN_TIPS_TO_QUALIFY = 5`, `DECAY_DAYS = 7`,
  top-4 scoring (1st = field size + SP bonus, then ½/¼/⅛), points only.

### Football Live Stack (Live)

```
Betway ZA feeds (feeds-za2.betwayafrica.com)
  -> Cloudflare Worker /api/fetch-football-feed?u=<base64url>
     (host allowlist, azure:southafricanorth/JNB, D1 football_za_cache + football_za_emop,
      hourly cron via SELF binding + stale on-demand refresh, STALE-D1 fallback)
  -> core_agent/skills/football/sources.py (fetch_all_fixtures / standings / results / team-form)
       + Betway Global /gb/api/sports/content/* fallback (real odds)
       + ESPN public APIs (standings/results/match center/form/fixture fallback)
       = merged fixtures (keep bookmaker prices, honest null odds)

core_agent/routes/football.py (/api/football/*, mounted; routes enforce own auth)
  -> public reads: fixtures, results, standings, match-center, event-markets, team-form, free-pick, entitlement
  -> paid JWT+entitlement: evaluate (Dixon-Coles + Half-Kelly), alerts/check
  -> Paystack webhook: HMAC-SHA512, fail-closed, upserts premium_entitlements
  -> agents feed/copy/run (copy_agents.py: 5 personas, 3-12% gate, 0.20-0.25 Kelly x cap, 8% slate cap,
     auto-lock/auto-settle, JSON store + Supabase mirror; store read errors -> HTTP 503)

strike-tips-hud (Pages, direct /api/* to Modal except explicit CF/MCP paths)
  /football        FootballView      Today/Value/Alerts + ticker + MatchCenter + BetSlip
  /football-stats  FootballStatsView Enhanced Stats + Live Football Alerts controls
  /autonomous-bots AutonomousBotsView CopyTradingFeed + AutonomousMultis (Betway-ready text / HUD slip)

Live alerts (browser): baseline seed -> goal score increase / odds move >=0.05 (1|X|2|O2.5|U2.5|BTTS Y/N)
  -> playFootballGoalTone() reuses StrikeTips value-bet chime
  -> playFootballOddsShiftTone() reuses StrikeTips alert chime
  -> 90s FootballStats watcher only when toggle enabled + tab visible; prefs st_football_alerts_prefs_v1
```

- **No automatic Betway bet placement.** Copy actions produce Betway-formatted ticket text or HUD Bet Slip legs only.
- **Honest empty states:** half-time splits / referee discipline wait for a verified real source; unpriced odds stay `null`.

---

## Configuration System

### Centralized Model Config

```python
# core_agent/config/model_config.py
class ModelConfig:
    """Production model assignments (December 2026)"""

    # Ollama host + embedder (ChromaDB; falls back to Gemini when down)
    OLLAMA_BASE_URL = os.getenv("OLLAMA_HOST", "https://gmpho--strike-tips-ollama-cloud-ollama.modal.run")
    EMBEDDER = os.getenv("MODEL_EMBEDDER", "embeddinggemma:300m")

    # Gemini cloud chain
    PARALLEL = "gemini-2.5-flash"
    CLOUD_FALLBACK = "gemini-2.5-flash"
    GEMINI_CHAIN = ["gemini-2.5-flash", "gemini-2.0-flash"]

    # Groq (live-verified IDs; Llama/DeepSeek retired)
    ORCHESTRATOR = "openai/gpt-oss-120b"   # tool calling + reasoning
    GROQ_FAST = "openai/gpt-oss-20b"       # fast reads
    GROQ_REASONER = "openai/gpt-oss-120b"  # edge math

    # Podcast model IDs live in podcast_service.py + Pages Function:
    # gemini-3.8-flash (fallback gemini-2.5-flash), gemma-4-31b-it,
    # openai/gpt-oss-120b, TTS gemini-3.1-flash-tts-preview + Groq Orpheus
```

### Bankroll Configuration

```python
# core_agent/config/settings.py
@dataclass
class BankrollConfig:
    total_bankroll: float = 1000.0
    max_bet_percent: float = 5.0
    daily_loss_limit: float = 20.0
    min_edge_threshold: float = 5.0
    kelly_fraction: float = 0.5
```

### Track Configuration

```python
TRACKS = {
    "turffontein": {
        "name": "Turffontein Racecourse",
        "location": "Johannesburg",
        "surface": "grass",
        "tab_code": "TUR",
        "racing_days": ["Saturday"],
        "url": "https://www.tab4racing.com/racecards/turffontein"
    },
    # ... more tracks
}
```

---

## Storage

### File Structure

```
data/
├── bankroll_state.json       # Current bankroll, peak, P&L
├── bet_history.json          # All bets (open and settled)
├── parser_config.json        # Selector success rates
├── market_snapshot_latest.json # Live odds snapshot
├── daily_scan_YYYY-MM-DD.json # Historical scan results
├── league_picks.jsonl        # Predictor League user picks (pending/settled/void)
├── confirmed_results.jsonl   # Official confirmed cards (Raceform / Offtrackbetting / operator)
├── settled_winners.jsonl     # Winner-only archive written by result_tracker
├── atr_results_snapshot.json # Rolling ATR results card (fallback evidence)
├── exotics_latest.json       # Latest computed exotic plays (PDF Picks reads this)
├── podcasts.json             # Saved Swarm Podcast episodes (newest 30)
├── pdf_cache/                # Computaform + cached Winning Form enrichment
└── otb_results_cache.json    # Offtrackbetting card cache (7-day keep)
```

> Ledger future: Supabase Postgres mirrors this JSON state (Oct-2026 —
> see `docs/SUPABASE_LEDGER_AUTH.md`). JSON remains the live source of truth
> until the dual-write cutover; the import gate reconciles row census + settled
> P&L (real and paper) before any read flips.

### Bet Record Schema

```json
{
  "bet_id": "20240309120045_SPE",
  "timestamp": "2024-03-09T12:00:45",
  "date": "2024-03-09",
  "track": "Turffontein",
  "race_number": 3,
  "horse": "Speedy Gonzales",
  "odds": 6.5,
  "stake": 50.0,
  "potential_return": 325.0,
  "status": "PENDING",
  "edge_percent": 15.2,
  "confidence": "STRONG_VALUE"
}
```

---

## Security Considerations

### Credentials
- Stored in `.env` (gitignored)
- Never committed to repository
- Loaded via environment variables

### Data Protection
- User data stored locally + optionally in ChromaDB Cloud
- ChromaDB Cloud for persistent memory (requires CHROMA_API_KEY)
- Embedding models: Ollama local (embeddinggemma:300m) → Gemini cloud fallback → ChromaDB default
- External calls include Telegram, AI providers (Gemini/Groq/Ollama), ChromaDB Cloud,
  racing data sources (Betway, TAB4Racing, ATR, Raceform, Offtrackbetting) and Supabase auth/ledger

### Betting Safety
- Hard-coded limits (5% max, 20% daily loss)
- Cannot be overridden via config
- Requires code change to modify

---

## Extensibility

### Adding New Data Sources

```python
# core_agent/skills/parsers/new_source.py
class NewSourceScraper:
    def scrape_racecard(self, track: str) -> List[ScrapedRace]:
        # Implementation
        pass

# In core_agent/core/strike_tips.py
from core_agent.skills.parsers.new_source import NewSourceScraper

class StrikeTips:
    def __init__(self):
        self.scrapers = [
            TAB4RacingScraper(),
            NewSourceScraper(),  # Add here
        ]
```

### Adding New AI Models

```python
# In .env
MODEL_NEW_MODEL=my-custom-model

# In core_agent/config/model_config.py
NEW_MODEL = os.getenv("MODEL_NEW_MODEL", "default")

# Usage in code
from core_agent.config.model_config import ModelConfig
model = ModelConfig.NEW_MODEL
```

---

## Performance

### Caching Strategy
- Racecards cached per session
- Form data cached per day
- Bankroll state persisted immediately

### Rate Limiting
- Scraper: 1 request per second
- Telegram: Respect API limits
- LLM calls: Timeout at 60s

### Docker Resource Limits

| Container | CPU | Memory |
|-----------|-----|--------|
| strike-bot | 1.0 | 2.0G |
| ollama | 1.5 | 2.5G |
| odds-monitor | 0.8 | 1.5G |

---

## Error Handling

### Scraper Errors
```python
try:
    races = scraper.scrape_racecard(track)
except Exception as e:
    logger.error(f"Scraper failed: {e}")
    if telegram:
        telegram.send_error_notification(str(e), context="Scraping")
```

### LLM Fallback
```python
# Try local Ollama first
response = await self._call_ollama(model, prompt)
if not response:
    # Fall back to Groq
    response = await self._call_groq(prompt)
if not response:
    # Fall back to Gemini
    response = await self._call_gemini(prompt)
```

## Observability (Sep-2026)

See [OBSERVABILITY.md](OBSERVABILITY.md): correlation IDs per scan/settle/chat flow
(`scan-`/`settle-`/`chat-`, trailing token on Telegram messages), JSON logs on
Modal containers, and honest log levels (routine fallbacks at info/debug, 429s
and money-path failures at warning).

---

## Development Guidelines

### Adding a New Skill

1. Create directory: `core_agent/skills/new_skill/`
2. Implement core class
3. Add `__init__.py` exports
4. Write tests
5. Update documentation

### Code Style
- Black formatter (88 char line length)
- Type hints required
- Docstrings for all public methods
- Unit tests for core logic
- Docker paths use `/app/` prefix

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 1.0 | March 2024 | Initial release |
| 2.0 | April 2026 | Refactored to core_agent/, removed Pydantic AI, added Docker 3-container setup |
| 2.2 | July 2026 | Added WebGPU context hydration (/api/agent/context), Bayesian Prior Decays (Option A), DSI Kelly Sizing checks, and FastMCP dreaming tools |
| 2.3 | December 2026 | Added Predictor League (picks, public leaderboard, scoring/rollups, honest settlement + 7-day expiry), Raceform/Offtrackbetting results feed with modal egress 403 caveat, Swarm Podcast (autonomous daily episodes + TTS), PDF Picks (enriched client-side racecards), USA scan cron and Cloudflare Pages hosting |

---

*Architecture Version: 2.3*
*Last Updated: December 2026*
