import type { Decision, ScoreSemantics } from "./api/types";

/** CLAUDE.md rule 5: raw scores are never presented as probabilities. */
export const SEMANTICS_LABEL: Record<ScoreSemantics, string> = {
  uncalibrated_similarity: "uncalibrated similarity (not a probability)",
  uncalibrated_distance: "uncalibrated distance (not a probability)",
  calibrated_probability: "calibrated probability",
};

/** Decision copy: text + glyph so meaning never depends on colour alone. */
export const DECISION_DISPLAY: Record<Decision, { icon: string; title: string; detail: string }> = {
  SUPPORTS: {
    icon: "✓",
    title: "Evidence supports common authorship",
    detail: "Writing style is consistent with a common author under the validated decision policy.",
  },
  INCONSISTENT: {
    icon: "✗",
    title: "Evidence inconsistent with common authorship",
    detail: "Writing style is not consistent with a common author under the validated decision policy.",
  },
  INCONCLUSIVE: {
    icon: "?",
    title: "Inconclusive",
    detail: "No decision is made. See the reason below.",
  },
};

/**
 * Readable text for QualityReport warning codes. Copied from
 * packages/core/textstyle_core/quality/report.py WARNING_TEXT (UI copy only; keep in sync).
 */
export const WARNING_TEXT: Record<string, string> = {
  very_few_messages: "Very few messages: the style estimate is uncertain.",
  too_few_tokens: "Very little text: the style estimate is uncertain.",
  too_few_windows: "Too few text windows for a stable comparison.",
  mostly_quotes: "Most messages contain quotes or forwards: authored content is uncertain.",
  different_platforms: "Messages come from different platforms: potential domain shift.",
  mostly_one_word_replies: "Most content is one-word replies: weak stylometric evidence.",
  multiple_languages: "Multiple languages detected: the model may be out of distribution.",
  repetitive_text: "Unusually repetitive or auto-generated text: reliability unclear.",
};

/** Known codes become readable text; unknown codes (or free text) are shown as sent. */
export function warningText(code: string): string {
  return Object.hasOwn(WARNING_TEXT, code) ? (WARNING_TEXT[code] ?? code) : code;
}

/**
 * Verbal scale of the ENFSI Guideline for Evaluative Reporting in Forensic Science (2015),
 * guidance note 4 (p. 17), checked against the guideline PDF on 2026-12-09. Bands by likelihood
 * ratio: 1 no support; 2–10 weak; 10–100 moderate; 100–1,000 moderately strong; 1,000–10,000
 * strong; 10,000–1,000,000 very strong; 1,000,000 and above extremely strong. Inverses (1/X)
 * express the same support for the alternative. The guideline does not name LRs between 1 and 2;
 * they are read as "no support" here (docs/notes/I1.md).
 */
export const VERBAL_SCALE_SOURCE = "ENFSI Guideline for Evaluative Reporting in Forensic Science (2015)";

export const STRENGTH_BANDS = [
  "weak",
  "moderate",
  "moderately strong",
  "strong",
  "very strong",
  "extremely strong",
] as const;
export type Strength = "no" | (typeof STRENGTH_BANDS)[number];

/** Lower edges in |log10 LR| of each band in STRENGTH_BANDS (LR 2, 10, 100, 1,000, 10^4, 10^6). */
const BAND_EDGES = [Math.log10(2), 1, 2, 3, 4, 6] as const;

export function strengthOf(log10Lr: number): Strength {
  const a = Math.abs(log10Lr);
  let band: Strength = "no";
  BAND_EDGES.forEach((edge, i) => {
    if (a >= edge) band = STRENGTH_BANDS[i] ?? band;
  });
  return band;
}

export interface LrRange {
  lower: number;
  upper: number;
}

/** The verbal strength for a log10 LR. Beyond the validated range (ELUB) the label is taken at
 * the bound, never at the extrapolated value; the value itself is never changed. */
export function verbalStrength(log10Lr: number, range?: LrRange | null): { label: Strength; atBound: boolean } {
  if (range && (log10Lr > range.upper || log10Lr < range.lower)) {
    return { label: strengthOf(log10Lr > range.upper ? range.upper : range.lower), atBound: true };
  }
  return { label: strengthOf(log10Lr), atBound: false };
}

/** ENFSI phrasing: "The findings provide <band> support for <proposition> rather than <alternative>." */
export function enfsiSentence(label: Strength, sameWriter: boolean, population: string): string {
  if (label === "no") return "The findings do not support one proposition over the other.";
  const same = "the same person wrote both sides";
  const diff = `a different person from ${population} wrote the questioned side`;
  return `The findings provide ${label} support for the proposition that ${sameWriter ? same : diff}, rather than that ${sameWriter ? diff : same}.`;
}

/** Plain wording for the R7 validation cells a case falls in (schema 1.4). */
export const CELL_AXIS: Record<string, string> = {
  register: "kind of writing",
  time_gap: "time gap",
  short_questioned: "short questioned sample",
  language: "language",
};
export const CELL_SHORTFALL: Record<string, string> = {
  too_few_validation_authors: "too few validation authors",
  error_rate_above_ceiling: "an error rate above the 10% ceiling",
  support_threshold_above_lr_bound: "its SUPPORTS threshold is above what the data support",
};
