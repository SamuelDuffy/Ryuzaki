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
