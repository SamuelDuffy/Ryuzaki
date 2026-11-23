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
const WARNING_TEXT: Record<string, string> = {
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
  return Object.prototype.hasOwnProperty.call(WARNING_TEXT, code) ? WARNING_TEXT[code] : code;
}
