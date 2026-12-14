# Proposal: PDF Picks — a printable racecard that reads like English

## Why

The dashboard already holds everything a punter needs, and none of it survives
leaving the screen.

**The best content is behind a tap.** Every runner carries a published Form
Insight — real timeform prose, e.g.

> "85,000 gns War Front colt. Half-brother to smart Canadian 6.5f/1m winner El
> Tormenta and useful US 5f/6.5f winner Zero Tolerance. Dam Canadian 6.5f/1m
> winner. Confirmed the promise of his Kempton debut when a ready winner over
> C&D 3 weeks ago. Opening mark calls for more but he's open to progress."

On the board it is an expandable row. Nobody reads a card by tapping sixteen
rows, and nothing about it can be printed, marked up, or handed to someone at
the course.

**The form codes are noise.** `FORM: 3121/30`, `41`, `P5` — regulars decode
them from memory, newcomers see a serial number. The dashboard must keep them
(raw data belongs where it can be audited), but a document a customer pays for
should say "Last 6: 3rd, won, 2nd, won / 3rd, unplaced".

**There is no artefact.** A tip that can't be printed can't be checked against
what actually happened, and a service whose picks are only ever on a screen you
control isn't accountable to anybody.

## What changes

A new surface, **PDF Picks**, generates an A4 racecard from the live board and
saves it on desktop, phone or tablet:

1. **Meeting banner and KPI card** — meeting, race day, edition, NAP / Next
   Best / Best Exotic, all from the same snapshot as the board.
2. **Meeting overview** — one row per race: top selection, value danger,
   exotic play, angle, edge, win probability.
3. **Runner detail** — one table per race, repeatable header, and the columns a
   racecard needs: draw, runner, jockey/trainer, price, rating, **days**, form,
   verdict.
4. **Form Notes** — the published Form Insight, quoted as a verbatim extract of
   whole sentences, labelled with the source it really came from, under each
   race's table.
5. **Evidence and footer** — every printed figure names its source and its
   as-of date; "Page X of Y" on every page.

Alongside it, the surface is renamed from the internal working name **Closer
Box** to **PDF Picks**, because "closer box" is our word, not the punter's.

## What does not change

- The dashboard keeps the full untruncated note and the raw form code. Nothing
  is removed from any existing view.
- No bookmaker is named on the card.
- No result, venue, going, price or rating is inferred. Missing stays missing.
- The card is a document, not a bet: no stake, no ticket, no settlement claim.
- The tip jar keeps its current meaning. It is a donation towards infrastructure
  and it buys no access. The paid product, if it launches, is a separate
  entitlement decided server-side — not this change.

## Impact

- `strike-tips-hud` only: two new pure helpers, a renderer, a data mapper, the
  view, a route, a sidebar entry, and a beta flag.
- `jspdf` + `jspdf-autotable` are the only new dependencies. Both load on
  demand: the screen is 18 kB, the PDF engine is 440 kB and only arrives when
  someone presses Download.
- No backend, database, or credential changes, so nothing in `core_agent/`,
  `supabase/` or `strike-tips-hud/functions/` moves.
