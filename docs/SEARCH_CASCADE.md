# Free-Tier Web Search Cascade (Sep-2026)

> Privacy: no API keys, key values, or sheet IDs in this file.

## Why
Brave search needs money. Edge chat and the agent research loop had no
working web search. Tavily (1000 free credits/mo) + Exa (~1400/mo) now
carry both, with DDGS + page fetch as the free floor.

## How it works
- **Edge** (`web_search_racing` MCP tool): Tavily → Exa → Brave(legacy).
  Monthly spend tracked in KV (`search:budget:YYYY-MM`); exhausted
  providers are skipped, never billed.
- **Backend** (`search_racing` in `core_agent/skills/search_service.py`):
  Tavily → Exa → DDGS → SA-site fallback. File-backed monthly meters
  (`data/search_budget.json`), 40/day shared cap, 6h identical-query
  cache — loops cost zero while chat agents keep credits.
- **HUD chat** (`functions/api/chat.ts` + keyless `functions/api/search.ts`
  proxy): the Search toggle grounds every model class — Gemini, Groq, and
  browser-local WebLLM — with cascade results; the Google `googleSearch`
  grounding tool is retired from chat. Pages secret chain:
  `MCP_API_KEY` → `STRIKE_TIPS_API_KEY` → `BACKEND_API_KEY`.
- Any model benefits (tool layer, not model layer): edge chat
  (Gemini/Groq auto-router, Ollama), `search_racing_data` specialist
  tool, settlement/grounding lookups.

## Secrets map
| Key | Local `.env` | Modal secret | Pages secret | Worker secret |
|---|---|---|---|---|
| `TAVILY_API_KEY` | yes (gitignored) | `strike-tips-search` | yes | yes |
| `EXA_API_KEY` | yes (gitignored) | `strike-tips-search` | yes | yes |

Rotate via dashboards on exposure; re-run the three secret commands;
no code change needed.

## Verification (all live Sep-2026)
- Direct API 200s for both providers; edge MCP returns
  `provider: tavily` with results; backend tests green
  (`test_search_providers.py`: cascade order, budget skip, cache hit,
  daily cap).

## Query Simplification & Zero-Key RSS Fallback (Dec-2026)
- Added pure-Python helpers in `core_agent/skills/search_service.py`:
  - `simplify_search_query(query, max_tokens=7)` — strips URLs, parentheticals, ISO dates, trailing `'s`, stop words, and month names, keeping domain-priority racing/football terms first.
  - `parse_rss_items(xml_text, limit=5)` — safe stdlib `xml.etree.ElementTree` parser that strips HTML markup and drops `_blocked` domains.
  - `_rss_search(query, limit=5)` — tries **Bing Web RSS** (`bing.com/search?format=rss`) then **Google News UK RSS** (`news.google.com/rss/search?hl=en-GB&gl=GB&ceid=GB:en`) when Tavily, Exa, and DDGS return no results (before the SA direct-fetch fallback), reporting `"bing_rss"` / `"google_news_rss"` honestly.
- Unit tests added in `core_agent/tests/test_search_rss_fallback.py` (4/4 passing via host stub; run full suite in Docker before merge).

