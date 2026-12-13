// Findings: "How the app's model was built".
import { fact, type Finding } from "./fact";

const r0Base = fact(
  "runs",
  "r0_val_baselines-9408a591-a64970ba",
  "metrics.json",
);
const r0Neural = fact(
  "runs",
  "r0_val_neural-1c1fdcc1-a64970ba",
  "metrics.json",
);
const x19 = fact(
  "runs",
  "x19_enron_redditfusion_trainCal-9e718012",
  "fusion.json",
);
const w3aPooled = fact(
  "runs",
  "w3a_nus_fusion_sized_q5-b0a8cc38",
  "fusion.json",
);
const w3aSliceMax = fact(
  "runs",
  "w3a_nus_fusion_q5_slicemax-cdee406a",
  "fusion.json",
);
const w4a = (id: string) => fact("analyses", `w4a_apply-${id}`, "report.json");
const w5 = fact("analyses", "w5_compare-irc-test-2a6e5234", "report.json");
const w5Apply = w4a("irc-test-a3a2bbf7");
const w6Apply = w4a("email_technical-test-ce1d5856");
const w6Cells = fact("analyses", "w6_sealed_cells-b4fe31ef", "report.json");

export const built: Record<string, Finding> = {
  R0: {
    text: "With 25 messages a side and different writers on the same subreddit as the hard cases, at 5% false matches a character n-gram baseline found {0} of same-writer pairs and LUAR found {1} ({2} validation writers). LUAR was very likely trained on these Reddit writers, so this is not evidence it generalises; the email study (X2) is the test that counts.",
    facts: [
      r0Base("dec3", "records", 70, "record", "value"),
      r0Neural("dec3", "records", 70, "record", "value"),
      r0Neural("int", "records", 70, "record", "n_authors"),
    ],
  },
  X19: {
    text: "Adding Enron's training writers to email calibration ({0} calibration writers) brought SUPPORTS back ({1} of {2} same-writer pairs at 25 known x 25 questioned), but also brought back false matches: {3} of {4} different-writer pairs at 10 known x 5 questioned. Not adopted. The fix is more email writers from a new, approved source.",
    facts: [
      x19("int", "calibration", "n_cal_authors"),
      x19("int", "evaluation_half", "25", "pos_SUPPORTS"),
      x19("int", "evaluation_half", "25", "n_pos"),
      x19("int", "evaluation_half", "10vs5", "neg_SUPPORTS"),
      x19("int", "evaluation_half", "10vs5", "n_neg"),
    ],
  },
  "W3-A": {
    text: "Scores became calibrated likelihood ratios with three answers (SUPPORTS, INCONSISTENT, INCONCLUSIVE), and fewer than 5 questioned messages is always INCONCLUSIVE. One threshold for every size let {0} of {1} different-writer SMS pairs through as SUPPORTS; using the strictest threshold across message-count cells cut that to {2} of {3}, at the cost of more INCONCLUSIVE answers. Adding stylometry to LUAR did not clearly beat LUAR alone on the primary metric, so LUAR alone stays.",
    facts: [
      w3aPooled("int", "evaluation_half", "all", "neg_SUPPORTS"),
      w3aPooled("int", "evaluation_half", "all", "n_neg"),
      w3aSliceMax("int", "evaluation_half", "all", "neg_SUPPORTS"),
      w3aSliceMax("int", "evaluation_half", "all", "n_neg"),
    ],
  },
  "W4-A": {
    text: "Run once on writers never seen before. Same-writer pairs found at 5% false matches: forum {0} (LUAR may have seen Reddit in training), email {1}, IRC {2}, SMS {3}. With the deployed thresholds, false SUPPORTS stayed under 5% in every genre and size as a point estimate; the highest, forum with 10 known and 5 questioned messages, was {4} with a confidence interval reaching {5}.",
    facts: [
      w4a("forum-test-a52797f6")("dec3", "primary", "tpr_at_fpr_0p05", "value"),
      w4a("email-test-c242a310")("dec3", "primary", "tpr_at_fpr_0p05", "value"),
      w4a("irc-test-58d0ea33")("dec3", "primary", "tpr_at_fpr_0p05", "value"),
      w4a("sms-test-2d36d0f3")("dec3", "primary", "tpr_at_fpr_0p05", "value"),
      w4a("forum-test-a52797f6")(
        "pct",
        "conditions",
        0,
        "this_run",
        "different_author",
        "supports",
        "value",
      ),
      w4a("forum-test-a52797f6")(
        "pct",
        "conditions",
        0,
        "this_run",
        "different_author",
        "supports",
        "ci_upper",
      ),
    ],
  },
  W5: {
    text: "On {0} fresh IRC writers, 100 known messages beat 25 beyond the confidence interval (10 questioned): {1} against {2} of same-writer pairs found, a difference of {3} (95% CI {4} to {5}). With its own calibration, the 100-known route says SUPPORTS for {6} of true pairs at {7} false SUPPORTS, against {8} at {9} with 25 known. It is used only when there are at least 10 questioned messages.",
    facts: [
      w5("int", "n_authors"),
      w5("dec3", "condition_a", "tpr"),
      w5("dec3", "condition_b", "tpr"),
      w5("dec3", "difference_a_minus_b"),
      w5("dec3", "ci95", 0),
      w5("dec3", "ci95", 1),
      w5Apply(
        "pct",
        "conditions",
        5,
        "this_run",
        "same_author",
        "supports",
        "value",
      ),
      w5Apply(
        "pct",
        "conditions",
        5,
        "this_run",
        "different_author",
        "supports",
        "value",
      ),
      w5Apply(
        "pct",
        "conditions",
        3,
        "this_run",
        "same_author",
        "supports",
        "value",
      ),
      w5Apply(
        "pct",
        "conditions",
        3,
        "this_run",
        "different_author",
        "supports",
        "value",
      ),
    ],
  },
  W6: {
    text: "Technical email from Apache mailing lists passed its sealed test and is in the app, only when both sides are declared technical email and there are at least 10 questioned messages. Same-writer pairs found at 5% false matches against writers on the same project: {0} (95% CI {1} to {2}; {3} people). Worst false SUPPORTS, 10 x 10 against the same project: {4}, with a confidence interval reaching {5}.",
    facts: [
      w6Apply("dec3", "primary", "tpr_at_fpr_0p05", "value"),
      w6Apply("dec3", "primary", "tpr_at_fpr_0p05", "ci", 0),
      w6Apply("dec3", "primary", "tpr_at_fpr_0p05", "ci", 1),
      w6Apply("int", "n_gated_authors"),
      w6Cells("pct", "cells", 2, "different_author", "false_supports", "value"),
      w6Cells(
        "pct",
        "cells",
        2,
        "different_author",
        "false_supports",
        "ci_upper",
      ),
    ],
  },
};
