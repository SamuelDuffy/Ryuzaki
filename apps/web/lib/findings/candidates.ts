// Findings: "Newer candidates".
import { fact, type Finding } from "./fact";

const x12Enron = fact(
  "runs",
  "x12_difflr_enron-23ba5ce7-7581a0c1",
  "metrics.json",
);
const x12Irc = fact(
  "runs",
  "x12_difflr_ubuntu-21d3cf1e-cb31e9ca",
  "metrics.json",
);
const x23 = fact("runs", "x23_additional_confirmation-7b4cc0db", "report.json");
const x25 = fact("runs", "x25b_expanded_screen-60a669b5", "report.json");
const x25c = fact("runs", "x25c_q3_confirmation-12fcbd77", "report.json");
const x25d = fact("runs", "x25d_luar_context_control-a6ca1ed3", "report.json");
const x26 = fact("runs", "x26_asf_confirmation-75f8dfd6", "report.json");
const rec = (i: number, field = "value") => ["records", i, "record", field];
const selected = "genre_interaction/distribution/0.1";
const q3 = (arm: string, rate: "tpr" | "fpr") => [
  "cells",
  "25/5",
  "all_positive",
  "arms",
  arm,
  "at_frozen_q2_threshold",
  rate,
  "value",
];
const asf = ["cells", "same_project"];

export const candidates: Record<string, Finding> = {
  X12: {
    text: "A competition recipe (differences in writing habits fed to a logistic regression) replaced the plain habit statistics as the classic method. Fitted on Reddit, it reached ROC-AUC {0} on Enron email against {1} for the plain statistics, and {2} against {3} on IRC chat. It does not help on SMS, where each message is a few words.",
    facts: [
      x12Enron("dec3", ...rec(541)),
      x12Enron("dec3", ...rec(271)),
      x12Irc("dec3", ...rec(481)),
      x12Irc("dec3", ...rec(241)),
    ],
  },
  X23: {
    text: "A combined model (LUAR plus newer style embeddings) beat LUAR on forum posts for {0} writers it had not been built on: {1} of same-writer pairs found at 5% false matches against {2}, a gain of {3} points (95% CI {4} to {5}). On IRC the gain was {6} points, with an interval that allows a loss. No universal replacement for LUAR.",
    facts: [
      x23("int", "results", "forum", "n_authors"),
      x23("pct", "results", "forum", "hdv_tpr", "value"),
      x23("pct", "results", "forum", "luar_tpr", "value"),
      x23("pp", "results", "forum", "paired_difference", "value"),
      x23("pp", "results", "forum", "paired_difference", "ci_lower"),
      x23("pp", "results", "forum", "paired_difference", "ci_upper"),
      x23("pp", "results", "irc", "paired_difference", "value"),
    ],
  },
  X25: {
    text: "Tuning the combined model per kind of writing, on development writers only, gained a mean {0} percentage points over LUAR on forum and {1} on IRC in same-writer pairs found at 5% false matches. SMS and email had too few hard different-writer pairs to judge, so they stay on LUAR. Development evidence only; X25c is the check forward in time.",
    facts: [
      x25("pp", "routes", selected, "forum", "mean"),
      x25("pp", "routes", selected, "irc", "mean"),
    ],
  },
  X25c: {
    text: "Thresholds were fixed on one quarter of Reddit and tested on accounts from the next. With 25 known and 5 questioned messages, LUAR found {0} of same-writer pairs at {1} false matches, the combined X23 model {2} at {3} and the per-genre X25 model {4} at {5}. Both gains over LUAR have intervals that include zero, so LUAR stays and forum research continues.",
    facts: [
      x25c("pct", ...q3("luar", "tpr")),
      x25c("pct", ...q3("luar", "fpr")),
      x25c("pct", ...q3("x23", "tpr")),
      x25c("pct", ...q3("x23", "fpr")),
      x25c("pct", ...q3("x25", "tpr")),
      x25c("pct", ...q3("x25", "fpr")),
    ],
  },
  X25d: {
    text: "Letting LUAR read 128 tokens of each message instead of 32 closed the gap: at the fixed threshold it found {0} points more of same-writer pairs (95% CI {1} to {2}), the same score at 5% false matches as the combined X23 model ({3}). Its false matches rose to {4}, above the 5% target, and this reuses already-seen accounts, so it is a lead, not a confirmation.",
    facts: [
      x25d("pp", "luar128_minus_reference", "luar", "fixed_tpr", "value"),
      x25d("pp", "luar128_minus_reference", "luar", "fixed_tpr", "ci_lower"),
      x25d("pp", "luar128_minus_reference", "luar", "fixed_tpr", "ci_upper"),
      x25d("pct", "point_estimates", "x23", "oracle", "value"),
      x25d(
        "pct",
        "point_estimates",
        "luar128",
        "at_frozen_q2_threshold",
        "fpr",
        "value",
      ),
    ],
  },
  X26: {
    text: "On new technical-email writers from Apache lists, the combined model rebuilt on 128-token LUAR found {0} of same-writer pairs at 5% false matches against {1} for 128-token LUAR alone and {2} for today's 32-token LUAR. The gain over 128-token LUAR, {3} points (95% CI {4} to {5}), includes zero. The longer reading, not the extra model, carries most of the gain.",
    facts: [
      x26("pct", ...asf, "arms", "x26", "oracle_tpr", "value"),
      x26("pct", ...asf, "arms", "luar128", "oracle_tpr", "value"),
      x26("pct", ...asf, "arms", "luar32", "oracle_tpr", "value"),
      x26("pp", ...asf, "paired_x26_minus_luar128", "oracle_tpr", "value"),
      x26("pp", ...asf, "paired_x26_minus_luar128", "oracle_tpr", "ci_lower"),
      x26("pp", ...asf, "paired_x26_minus_luar128", "oracle_tpr", "ci_upper"),
    ],
  },
};
