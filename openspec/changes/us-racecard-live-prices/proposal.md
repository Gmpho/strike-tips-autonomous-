# Proposal: USA racecard prices — stop inventing a market

Fri 11 Dec 2026. Tonight's 18:15 SAST USA wave reported 22 value bets, every
one at **5.0**, including two "STRONG VALUE" tickets at +30% and +21.7% edge.
None of those prices exist. Three defects stack up to produce them:

1. **The TAB fields sheet never parses on prod PDFs.** `_races_from_tab_fields_pdf`
   extracts with `page.get_text()` (unsorted). On the live
   `GULFSTREAM PARK(USA)@2026.12.11.pdf` that yields **0 races**; the same file
   sorted (`get_text(sort=True)`) or read with pypdf yields **9 races / 40 of
   ~65 runners priced** (2.8, 3.0, 3.5, 11.0 …). The parse fails silently and
   the scan falls through to the snapshot path.
2. **The snapshot path fabricates a price.** `_races_from_market_snapshot`
   rewrites every `SP`/0 runner to `odds = 5.0`. Betway returns `SP` for every
   USA runner until betting opens, so the whole field becomes a flat 20%
   market and the model dutifully reports a "+30% edge" against it.
3. **Nothing downstream can tell forecast from live.** TAB prices and Betway
   `SP` reach the card indistinguishable, and the report prints
   `Gulfstream_Park` with no reason for a missing meeting.

Separately, the one live US price source we already integrate —
racing-odds.com — is dead code: `_parse_race_detail` only accepts fractional
odds (`\d+/\d+`) while the site now serves **decimal**, and only on the
`a.ro-racecard__best[data-bookie]` markup, so it returns zero horses. It still
costs one `/daily` sweep plus one detail page per race per cycle, which is
exactly the request pattern that earns a 403 and a 6h backoff. Meanwhile the
same site carries real US prices from ~2h before the off and lists **Woodbine**
(which `/us-racecards` and `/racecards` both omit) under
`/racecourse/<slug>`.

## What ships

**Phase 1 — make USA prices real.**
- Extract the sheet with `sort=True`, and fall back to pypdf when the parse
  still returns nothing; log which extractor worked and which failed.
- Delete the `5.0` placeholder. An unpriced runner keeps `0.0` and the race is
  stamped `prices_available: false`; no price means no edge, no flag, no
  "STRONG VALUE" ticket — a form-only summary instead.
- Stamp provenance: TAB sheet prices carry `price_source: "tab_forecast"` and
  the HUD/report label them "forecast", never as a live book price.
- Report hygiene: title-case meeting names, and state the reason when a
  meeting has no card (no sheet / sheet parsed 0 / no field).

**Phase 2 — racing-odds as a bounded live US price feed.**
- Rewrite `_parse_race_detail` for decimal/fractional/`evs` and the current
  markup, reading `a.ro-racecard__best` (best price per runner,
  `data-bookie` + `↓/↑ BEST` mover tag).
- Replace the `/daily` sweep with per-meeting discovery
  (`/racecourse/<slug>` → today's off-times), so Woodbine, Mountaineer,
  Charles Town and Turfway are covered by the same path.
- Only fetch detail pages for races inside the price window (`~2.5h → off`),
  max 8 per pass, ≥2s apart, cached per (meeting, date, off), and never again
  after the off. Keep the existing CF-challenge detection and 6h backoff.
- `_merge_ro_into` writes `odds` **only where the card has no real price**,
  tagged `price_source: "racing-odds"`. It never overwrites Betway/TAB.

USA stays analysis-only: no stakes, no ledger rows.

## Out of scope

Staking rules, the ledger, settlement, `modal_app.py` crons, and the
`racing-odds` market-movers page (UK/IRE only — duplicates ATR; US movement
already comes from `market_events.diff_snapshot`).

## Acceptance

- Today's Gulfstream + Belmont sheets parse to 9 races each with prices, using
  the exact production extractor.
- A USA scan produces no `5.0` price and no edge on an unpriced runner.
- The HUD shows "forecast" for TAB prices, live prices once racing-odds has
  them, and "no prices yet" otherwise.
- Request volume to racing-odds stays bounded (≤8 detail pages per pass,
  ≥2s spacing) with the 403 backoff intact.
- `core_agent/tests/` green, coverage only grows.
