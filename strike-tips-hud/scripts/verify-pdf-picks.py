#!/usr/bin/env python3
"""Text-level verification of a rendered PDF Picks card.

`tests/pdf-picks.test.ts` proves the renderer produces a valid, paginated
PDF. This script proves what a reader actually sees: the section headings, the
"Page X of Y" footers, the honest gaps ("—" / "Not published"), and the absence of
anything the product promised never to print (bookmaker names, invented
confidence percentages, guaranteed-winner claims).

Usage:
    ./venv_linux/bin/python strike-tips-hud/scripts/verify-pdf-picks.py \
        /tmp/opencode/pdf-picks-fixture.pdf

Exit code is non-zero on any failure so it can gate a build later.
"""

from __future__ import annotations

import re
import sys

from pypdf import PdfReader

# Things that must appear. The overview/detail headings and the footer are the
# layout contract carried over from the ZakaEats reference document.
REQUIRED = [
    "STRIKE TIPS",
    "PDF PICKS",
    "Kenilworth",
    "2026-12-16",
    "Going Good",
    "Single Card",
    "NAP",
    "NEXT BEST",
    "BEST EXOTIC",
    "Meeting Overview",
    "RACE",
    "TOP SELECTION",
    "VALUE DANGER",
    "EXOTIC PLAY",
    "ANGLE",
    "EDGE",
    "WIN%",
    "Runner Detail",
    "JOCKEY / TRAINER",
    "PRICE",
    "RATING",
    "FORM",
    "DAYS",
    "VERDICT",
    "FORM NOTES",
    "Form Insight (extract)",
    "Evidence",
    "Play responsibly",
]

# Things that must never appear — the honesty rails.
FORBIDDEN_WORDS = [
    "guaranteed",
    "sure thing",
    "banker of the day",
    "cannot lose",
    "betway",
    "hollywoodbets",
    "tabgold",
    "supabets",
    "gold circle",
]

# The pasted draft hardcoded "HIGH (84%)". Any confidence must be computed from
# a real edge, so a hardcoded word-grade next to a percentage is a regression.
FORBIDDEN_PATTERNS = [
    (re.compile(r"\b(HIGH|MEDIUM|LOW)\s*\((?:100|[1-9]?\d)%\)"), "hardcoded confidence"),
    (re.compile(r"\bSP\b"), "SP presented as a price"),
]


def flatten(text: str) -> str:
    """PDF text arrives with per-glyph spacing; normalise before matching."""
    return re.sub(r"\s+", " ", text).strip()


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: verify-pdf-picks.py <file.pdf>")
        return 2

    path = sys.argv[1]
    reader = PdfReader(path)
    pages = [flatten((page.extract_text() or "")) for page in reader.pages]
    full = " ".join(pages)

    failures: list[str] = []

    for needle in REQUIRED:
        if needle.lower() not in full.lower():
            failures.append(f"missing required text: {needle!r}")

    for word in FORBIDDEN_WORDS:
        if word in full.lower():
            failures.append(f"forbidden word present: {word!r}")

    for pattern, label in FORBIDDEN_PATTERNS:
        hit = pattern.search(full)
        if hit:
            failures.append(f"{label}: {hit.group(0)!r}")

    total = len(pages)
    for index, page_text in enumerate(pages, start=1):
        expected = f"Page {index} of {total}"
        if expected not in page_text:
            failures.append(f"page {index}: footer {expected!r} not found")

    # Honest gaps must survive to the page.
    if "Not published" not in full:
        failures.append("no 'Not published' rendered — missing form is being filled in")
    if "\u2014" not in full:
        failures.append("no em dash rendered — null odds/ratings are being invented")

    # Form codes must be readable prose, with the published code kept for audit.
    if "Last 2: 4th, won (41)" not in full:
        failures.append("decoded form line missing — a raw code reached the page alone")

    if "closer box" in full.lower():
        failures.append("retired name 'Closer Box' still printed")

    print(f"file      : {path}")
    print(f"pages     : {total}")
    print(f"characters: {len(full)}")
    print(f"footer    : {'ok' if not any('footer' in f for f in failures) else 'FAILED'}")

    if failures:
        print("\nFAILED:")
        for item in failures:
            print(f"  - {item}")
        return 1

    print("\nAll text checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
