# 🚀 Strike Tips on Modal

Production deployment guide for the Strike Tips backend on Modal's serverless
platform. (December 2026 — v2.3 architecture.)

> **Status:** Modal **is** the production backend. The old v2.0 note claiming
> Modal was deprecated is obsolete — Docker is only the local/self-hosted
> option. The frontend is hosted on Cloudflare Pages
> (`https://strike-tips-hud.pages.dev`).

---

## 📋 Quick Deploy

### 1. Install Modal and authenticate

```bash
pip install modal
modal setup
```

### 2. Configure secrets

Secrets already used by `core_agent/core/modal_app.py`:

| Secret | Purpose |
|--------|---------|
| `strike-tips-secrets` | Telegram token/chat ID, Gemini/Groq API keys, app secrets |
| `strike-tips-api-key` | Machine/API-key auth (`STRIKE_TIPS_API_KEY`) |
| `strike-tips-search` | Search provider keys (Brave/Tavily/etc.) |
| `supabase-strike-tips` | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, publishable key |
| `cloudflare-kv` | Cloudflare KV bridge credentials |
| `cloudflare-mcp` | Used by `run_odds_monitor` for MCP/telemetry bridge |
| `strike-cf-kv` | Used by `run_odds_monitor` for snapshot KV writes |

Create/update with the Modal CLI (or `modal secret create`); never commit secret
values. The Supabase service-role key stays on Modal only — see
[`SUPABASE_LEDGER_AUTH.md`](SUPABASE_LEDGER_AUTH.md).

### 3. Deploy from the repository root

```bash
modal deploy -m core_agent.core.modal_app
```

Optional companion (standalone Ollama cloud):

```bash
modal deploy -m core_agent.core.ollama_cloud
```

There is no `deploy_modal.py` helper in the current tree — use the `modal`
CLI commands above.

---

## ⏰ Schedules & Manual Triggers

Modal's free tier allows **5 cron schedules**, all currently used:

| Function | Schedule (Africa/Johannesburg) | Purpose |
|----------|-------------------------------|---------|
| `daily_scan` | `0 5 * * *` | Daily scan + autonomous Swarm Podcast |
| `value_scan` | `30 9 * * *` | Live-odds value scan + idempotent podcast retry |
| `usa_scan` | `15 18,0 * * *` | USA evening (18:15) + late-night (00:15) analysis wave |
| `run_odds_monitor` | `*/5 * * * *` | Odds sync (05:00–23:00 SAST), league backfill/settlement, heartbeat |
| `serve_api` | always-on ASGI (scales to zero) | FastAPI, `/v1/*`, Telegram webhook |

Manual-only on Modal (schedules disabled for the 5-cron limit):

- `europe_scan` — UK/IRE wave
- `reconcile_ledger` — JSON vs Postgres ledger check
- `keep_warm` — ping `/v1/health`
- `daily_spend_report` — spend summary
- `register_webhook` — set Telegram webhook

Manual triggers:

```bash
# One-off scan
modal run core_agent.core.modal_app::run_scan

# Register Telegram webhook
modal run core_agent.core.modal_app::register_webhook

# Ledger reconcile (requires RECONCILE_USER_ID)
modal run core_agent.core.modal_app::reconcile_ledger
```

Health check:

```bash
curl -s https://gmpho--strike-tips-racing-serve-api.modal.run/api/health
# {"status":"ok"}
```

---

## 💾 Volumes

| Volume | Mount | Contents |
|--------|-------|----------|
| `strike-tips-data` | `/app/data` | `market_snapshot_latest.json`, ATR snapshots, `league_picks.jsonl`, `confirmed_results.jsonl`, `settled_winners.jsonl`, `podcasts.json`, `pdf_cache/`, ledger JSON |
| `strike-tips-browser` | `/app/browser` | ATR Chromium profile — isolated so open browser files never block a data-volume reload |

Volume commits are required before other containers see new writes (e.g. after
league settlement). See [`LEAGUE_SETTLEMENT.md`](LEAGUE_SETTLEMENT.md).

---

## 🎙️ Podcast, League & PDF Picks on Modal

- **Swarm Podcast:** `core_agent/routes/podcast.py` +
  `core_agent/services/podcast_service.py`; daily autonomous episode is built
  by `daily_scan`/`value_scan` and stored in `/app/data/podcasts.json` (latest
  30). Pages Functions in `strike-tips-hud/functions/api/podcast/` handle
  `/synthesize-line` TTS and provider fallback.
- **Predictor League:** `/api/league/*` routes read/write
  `/app/data/league_picks.jsonl`; `run_odds_monitor` piggybacks
  `backfill_missing_results(..., 14, 2)` and `settle_open_picks(...)` each
  cycle.
- **PDF Picks:** browser builds the A4 racecard client-side; Modal serves
  `/api/racing/pdf-enrichment` (cache-only Winning Form + Computaform) and
  `/api/racing/exotics`.

### Offtrackbetting egress caveat (Dec-2026)

Modal egress receives **HTTP 403** from `json.offtrackbetting.com` and
`www.offtrackbetting.com/results/` (even with `curl_cffi` impersonation); the
live API returns empty `{}` for past dates. Host-network OTB fetches work, and
the Dec-2026 recovery ingested 18 UK cards through `POST
/api/league/ingest-results` (final production state: 997 picks, 0 pending).
Future automatic OTB fetching from Modal requires an alternate results source or
an accepted-egress proxy (e.g. Cloudflare Worker). Details:
[`LEAGUE_SETTLEMENT.md`](LEAGUE_SETTLEMENT.md).

---

## 💰 Cost Estimation (Free Tier)

Modal's free tier includes:
- **$30/month credit**
- **Scheduled jobs** (cron, 5 max)
- **Web endpoints**
- **Volumes**

| Component | Daily Cost | Monthly Cost |
|-----------|------------|--------------|
| Scans + odds monitor + API (scale-to-zero) | ~$0.02 | ~$0.60 |
| Gemini/Groq free tiers | Free | Free |
| Telegram notifications | Free | Free |
| **Total** | **~$0.02** | **~$0.60** |

✅ Well within the $30/month credit.

---

## 🛠️ Updating & Monitoring

```bash
# Redeploy after code changes
modal deploy -m core_agent.core.modal_app

# App status / history
modal app list
modal app history strike-tips-racing

# Logs
modal app logs strike-tips-racing --follow

# Stop all containers (forces fresh containers immediately)
modal app stop strike-tips-racing -y
```

---

## 🚨 Troubleshooting

### "Secret not found"
Create the missing secret via `modal secret create` using the names above.

### "Deployment failed"
Check `modal app logs strike-tips-racing` and verify the Dockerfile builds
locally/remotely; then redeploy.

### "No AI analysis"
Verify at least one provider key (`GEMINI_API_KEY` / `GROQ_API_KEY`) is present
in `strike-tips-secrets`, and check `OLLAMA_HOST` reaches the Ollama cloud app.

### League picks stay pending
1. Check Modal logs for `League results backfill:` / `League settle pass:`.
2. If the meeting is UK/IE/HK/USA, OTB may be returning 403 from Modal egress —
   fetch from the host and ingest via `POST /api/league/ingest-results`.
3. Picks without provable evidence expire honestly after 7 days (`expired`).

---

**🏇 Deployed on Modal — Bet Smart!**
