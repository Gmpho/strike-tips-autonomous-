// Compress a published Form Insight down to what fits on a racecard page —
// without writing a single new word.
//
// The full note stays on the dashboard. The PDF gets an EXTRACT: whole
// sentences, in their original order, never a mid-clause cut. An extract can
// be shorter than the source, but it can never say something the source didn't
// say, which is why this is rule-based rather than an LLM rewrite.
//
// Typical input (bookmaker TimeForm note):
//   "85,000 gns War Front colt. Half-brother to smart Canadian 6.5f/1m winner
//    El Tormenta and useful US 5f/6.5f winner Zero Tolerance. Dam Canadian
//    6.5f/1m winner. Confirmed the promise of his Kempton debut when a ready
//    winner over C&D 3 weeks ago. Opening mark calls for more but he's open to
//    progress."
//
// Typical output:
//   "Half-brother to smart Canadian 6.5f/1m winner El Tormenta and useful US
//    5f/6.5f winner Zero Tolerance. Confirmed the promise of his Kempton debut
//    when a ready winner over C&D 3 weeks ago. Opening mark calls for more but
//    he's open to progress."

/** How many sentences the PDF will show by default. */
export const DEFAULT_MAX_SENTENCES = 3;

export interface FormInsightExtract {
  /** Verbatim sentence extract. Empty when the source had no text. */
  text: string;
  /** Sentences in the source. */
  sentences: number;
  /** Sentences kept in `text`. */
  kept: number;
  /** True when some sentences were dropped (the label should say "extract"). */
  truncated: boolean;
}

type Category = 'run' | 'pedigree' | 'outlook' | 'other';

interface ScoredSentence {
  index: number;
  text: string;
  category: Category;
  score: number;
}

// A sentence break is punctuation followed by whitespace and a capital/number.
// Decimals ("6.5f") and "C&D" never match, so they survive intact.
const SENTENCE_BREAK = /(?<=[.!?])\s+(?=[A-Z0-9"'(\u2018\u201C])/;

const RUN_WORDS =
  'debut|C&D|course and distance|ago|last time|last start|return(?:ed|ing)?|step(?:s|ped)? up|first run|second run|three weeks|two weeks';
const PEDIGREE_WORDS =
  'half-brother|half-sister|full-brother|full-sister|brother to|sister to|dam|sire|colt|filly|gelding|out of|gns|guineas|yearling|foal';
const OUTLOOK_WORDS =
  'open to progress|progress|more to come|calls for|should|may|can improve|opening mark|mark|potential|scope|handicap|better|step up';

// Non-global on purpose: a `/g` regex carries `lastIndex` between `.test()`
// calls, which silently skips every second sentence.
const RUN_TEST = new RegExp(`\\b(${RUN_WORDS})\\b`, 'i');
const PEDIGREE_TEST = new RegExp(`\\b(${PEDIGREE_WORDS})\\b`, 'i');
const OUTLOOK_TEST = new RegExp(`\\b(${OUTLOOK_WORDS})\\b`, 'i');
const SALES_SIGNALS = /\b\d{2,3},\d{3}\s*gns\b/i;

function countMatches(text: string, pattern: RegExp): number {
  const matches = text.match(pattern);
  return matches ? matches.length : 0;
}

/**
 * Classify a sentence by its dominant job.
 *
 * Pedigree is checked before run form because a sentence like "Dam Canadian
 * 6.5f/1m winner" is about the dam, not about this horse's last start. Only a
 * sentence with an explicit recency marker ("debut", "ago", "C&D") counts as
 * run form.
 */
function classify(text: string): Category {
  if (RUN_TEST.test(text)) return 'run';
  if (PEDIGREE_TEST.test(text)) return 'pedigree';
  if (OUTLOOK_TEST.test(text)) return 'outlook';
  return 'other';
}

function scoreOf(text: string, category: Category): number {
  const informative =
    countMatches(text, /\b(won|winner|debut|C&D|course and distance|ago)\b/gi) * 2 +
    countMatches(text, /\b(half-brother|half-sister|dam|sire|out of|colt|filly|gelding)\b/gi);

  const base = category === 'other' ? 0 : 1;
  const salesPenalty = SALES_SIGNALS.test(text) ? 1 : 0;

  return base + informative - salesPenalty;
}

/** Split into sentences, re-joining fragments that began mid-abbreviation. */
function splitSentences(source: string): string[] {
  const parts = source
    .replace(/\s+/g, ' ')
    .trim()
    .split(SENTENCE_BREAK)
    .map((part) => part.trim())
    .filter(Boolean);

  const merged: string[] = [];
  for (const part of parts) {
    const previous = merged[merged.length - 1];
    // "U.S. winner ..." splits into "U." + "S. winner" — glue lowercase starts
    // back onto the previous fragment rather than emitting a fragment.
    if (previous && /^[a-z]/.test(part)) {
      merged[merged.length - 1] = `${previous} ${part}`;
    } else {
      merged.push(part);
    }
  }
  return merged;
}

/**
 * A cached LLM blurb must never print the prompt that produced it. Keep the
 * obvious prompt-leak shapes out of every extract; a clean field note is
 * already stored alongside web-grounded swarms and is the fallback.
 */
export function looksLikePromptLeak(value: string | null | undefined): boolean {
  const text = String(value ?? '').trim();
  if (!text) return false;
  return (
    /^(we need to produce|build one concise|horse racing analyst|output 1-2 sentences)/i.test(text) ||
    /the text includes details:/i.test(text) ||
    /\bhorse:\s*.+\|\s*track:/i.test(text) ||
    /^horse:\s/i.test(text)
  );
}

/**
 * Extract the most useful sentences from a Form Insight.
 *
 * Priority: the latest-run sentence, then the pedigree, then the outlook — one
 * of each, then filled up by score. Output keeps the source order so the note
 * still reads like a paragraph, not a list.
 */
export function summariseFormInsight(
  source: string | null | undefined,
  maxSentences: number = DEFAULT_MAX_SENTENCES,
): FormInsightExtract {
  const text = String(source ?? '').trim();
  if (!text || looksLikePromptLeak(text)) {
    return { text: '', sentences: 0, kept: 0, truncated: false };
  }
  if (maxSentences <= 0) return { text: '', sentences: 0, kept: 0, truncated: true };

  const sentences = splitSentences(text);
  if (sentences.length <= maxSentences) {
    return {
      text,
      sentences: sentences.length,
      kept: sentences.length,
      truncated: false,
    };
  }

  const scored: ScoredSentence[] = sentences.map((sentence, index) => {
    const category = classify(sentence);
    return { index, text: sentence, category, score: scoreOf(sentence, category) };
  });

  const chosen = new Set<number>();
  const byScore = (a: ScoredSentence, b: ScoredSentence) => b.score - a.score || a.index - b.index;

  // One sentence per job first — a card that shows three run-form lines and no
  // pedigree has wasted the space.
  for (const category of ['run', 'pedigree', 'outlook'] as Category[]) {
    if (chosen.size >= maxSentences) break;
    const best = scored
      .filter((s) => s.category === category && !chosen.has(s.index))
      .sort(byScore)[0];
    if (best) chosen.add(best.index);
  }

  // Top up with whatever scores best so short cards still get their money's
  // worth (e.g. a note made entirely of run form).
  if (chosen.size < maxSentences) {
    for (const sentence of [...scored].sort(byScore)) {
      if (chosen.size >= maxSentences) break;
      chosen.add(sentence.index);
    }
  }

  const kept = [...chosen].sort((a, b) => a - b);
  const extract = kept.map((index) => sentences[index]).join(' ');

  return {
    text: extract,
    sentences: sentences.length,
    kept: extract ? kept.length : 0,
    truncated: extract ? kept.length < sentences.length : false,
  };
}
