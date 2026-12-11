# Design: USA racecard prices

## Why the placeholder had to die first

`_races_from_market_snapshot` set `odds = 5.0` for any runner whose price was
`SP`, 0 or missing. That single line turns "we have no market" into "the
market says every horse is a 20% chance", and the analyst model is asked for
an edge against it. Result: 22 "value bets" at 5.0, two of them at +30% and
+21.7%, on races where no book had priced a runner.

`0.0` is the honest encoding of "no price": `_apply_live_odds` already drops
selections without a live price, so the downstream machinery keeps working —
it just stops manufacturing edges. Races whose entire field is unpriced are
additionally stamped `prices_available: false` so the report can say so
instead of printing a blank odds column.

## Forecast ≠ live

TAB's fields sheet carries the meeting's **forecast** (`Fcst`) prices — a
morning-line style estimate, not a bookmaker's live market. They are good
enough to reason about a field (and are the only number any source has for
most of the USA day), but they must never be presented as a price you could
take. So values get `price_source`:

| source | meaning | HUD label |
|---|---|---|
| `betway` / `betfair` / `sportybet` | live book price | the number |
| `tab_forecast` | TAB fields-sheet forecast | "forecast" |
| `racing-odds` | live comparison-site price | the number |
| *(none)* | no price exists | "no prices yet" |

`price_source` is per runner. `_merge_ro_into` therefore only fills runners
whose `price_source` is absent/`tab_forecast`, and never overwrites a Betway
price — the same additive rule the other fill sources already follow.

## PDF extraction

`page.get_text()` returns text in content-stream order. The US fields sheets
draw their table column-by-column, so unsorted extraction interleaves
neighbouring rows and `parse_fields_sheet` finds no race header. Sorted
extraction (`get_text("text", sort=True)`) restores reading order; pypdf is a
second, independent implementation.

Order of attempts (each logged):

1. PyMuPDF `sort=True`
2. pypdf `extract_text()` (only when 1 yields 0 races)
3. give up with an explicit `[TAB-PDF] <meeting>: extraction produced 0 races`

The pypdf import is lazy and optional: the prod image ships PyMuPDF, so the
fallback costs nothing when step 1 works.

## racing-odds discovery and budget

The site is a price comparison front end with three useful surfaces:

- `/racecourse/<slug>` — one page per meeting, listing **today's** off-times as
  `/daily/<slug>/<date>/<HH-MM>` links (15 for Woodbine, 9 for Gulfstream).
  This is the only surface that lists Woodbine: `/us-racecards` omits it.
- `/daily/<slug>/<date>/<HH-MM>` — one race, per-runner best price per book.
- `/us-racecards` — meeting index; not needed once slugs are mapped.

Measured 11 Dec 2026 (UTC 19:19): Gulfstream 19:47 → 7/7 runners priced,
20:18 → 6/6, 20:49 → 6/6, 21:19 → 6/6 (2h out). Tomorrow's 17:20 → 0/10.
So prices exist **on race day, from ~2h before the off**; before that every
cell reads `SP`.

Budget: 1 meeting page per meeting in the card (≤ ~14 for a full US night),
then at most 8 detail pages per pass for races inside the window, ≥2s apart,
cached by `(slug, date, off)` so a race is fetched once and only re-read if it
is inside the final 30 minutes. A finished race is never re-fetched. The
existing `_blocked_until` 6h backoff and CF-challenge detection stay exactly as
they are — no new scrape surface, no new hostname.

## Matching

`_merge_ro_into` already matches on `(ISO date, normalised course, HH:MM)`.
racing-odds publishes **UTC** off times (Gulfstream 17:20 UTC = 19:20 SAST),
which is the same frame as Betway's `t`, so no shift is applied. Course names
differ only by suffix (`gulfstream` vs `Gulfstream Park`), so the comparator
drops `park`/`racecourse`/`downs` before comparing, and a startswith match is
accepted as a last resort (BETWAY "Gulfstream Park" ↔ RO "Gulfstream").

## Failure behaviour

Every racing-odds path is additive and non-fatal: no prices → the card keeps
whatever Betway/TAB provided. The parser never raises into the monitor cycle.

## Files

- `core_agent/skills/parsers/racing_odds_api.py` — parser rewrite, meeting
  discovery, windowing, spacing, cache.
- `core_agent/core/adaptive_odds_monitor.py` — `_merge_ro_into` writes `odds`
  additively with `price_source`.
- `core_agent/core/strike_tips.py` — PDF extraction order, placeholder removal,
  `prices_available`, forecast provenance, report hygiene.
- `core_agent/skills/parsers/tab_fields_pdf.py` — expose which columns were
  priced (no behaviour change unless a runner price is absent).
- Tests: `test_racecard_price_sources.py`, `test_racing_odds_parser.py`,
  `test_tab_fields_extraction.py`.
