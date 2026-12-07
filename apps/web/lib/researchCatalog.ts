// Plain-language catalogue of the studies behind the research runs. Written from each study's
// note (path given); describes what was asked, never a result: every number on the research
// pages still comes from the run's own files. Matched against run ids by prefix, first match wins.

export type Study = {
  code: string;
  title: string;
  question: string;
  why: string;
  note: string;
  match: RegExp;
  group: Group;
};

export type Group = "built" | "stress" | "candidates" | "tools";
export const GROUPS: [Group, string, string][] = [
  ["built", "How the app's model was built", "Choosing the model, calibrating it per kind of writing, and the one-time sealed test."],
  ["stress", "Stress tests", "Where it struggles: other kinds of writing, little text, disguise, rewriting, communities."],
  ["candidates", "Newer candidates", "Bigger models tried against LUAR alone. None is in the app unless it wins clearly."],
  ["tools", "Tooling checks", "Speed and the Cross-compare page."],
];

export const STUDIES: Study[] = [
  {
    code: "R0",
    group: "built",
    title: "First benchmark on real data",
    question: "Four ways of comparing writing were scored on the same Reddit pairs: character patterns, writing-habit statistics, and two neural style models (LUAR, STAR).",
    why: "Picked the starting point; the neural model LUAR became the core of Ryuzaki.",
    note: "experiments/notes/R0.md",
    match: /^r0_/,
  },
  {
    code: "X1",
    group: "stress",
    title: "Forum-trained, tested on email",
    question: "Methods fitted on Reddit posts were tested on Enron office email, including strangers replying in the same thread, where shared topic makes them look alike.",
    why: "Checked whether one model can serve very different kinds of writing.",
    note: "experiments/notes/X1.md",
    match: /^x_reddit_to_enron_baselines/,
  },
  {
    code: "X2",
    group: "stress",
    title: "Neural style models on email",
    question: "The same email pairs as X1, scored by LUAR and STAR, neither of which was trained on email.",
    why: "Showed the neural models carry over to email better than the simple methods.",
    note: "experiments/notes/X2.md",
    match: /^x_reddit_to_enron_neural/,
  },
  {
    code: "X3",
    group: "stress",
    title: "Tuning to the community's own text",
    question: "Refit the simple methods on unlabelled text from the same office, to learn what is normal in that community before comparing two people in it.",
    why: "People in one workplace share habits, which can make strangers look alike.",
    note: "experiments/notes/X3.md",
    match: /^x3_/,
  },
  {
    code: "X4",
    group: "stress",
    title: "Scoring against a reference crowd",
    question: "Adjusted each LUAR score by how much each side resembles a crowd of other writers (score normalisation).",
    why: "A pair can look alike simply because both write in a common way.",
    note: "experiments/notes/X4.md",
    match: /^x4_/,
  },
  {
    code: "X5",
    group: "stress",
    title: "Very little questioned text",
    question: "Known writing of 10 or 25 messages against only 1, 3 or 5 questioned messages.",
    why: "Real cases often have only a handful of anonymous messages.",
    note: "experiments/notes/X5.md",
    match: /^x5_/,
  },
  {
    code: "X6",
    group: "stress",
    title: "Text messages",
    question: "LUAR and the simple methods on the NUS SMS corpus, with nothing trained on SMS.",
    why: "Text messages are short and informal, the hardest everyday case.",
    note: "experiments/notes/X6.md",
    match: /^w3a_nus_val-/,
  },
  {
    code: "X7",
    group: "stress",
    title: "Same person, different register",
    question: "Wikipedia editors' encyclopedia prose compared with their own talk-page discussion.",
    why: "If someone writes formally in one place and casually in another, do they still match?",
    note: "experiments/notes/X7.md",
    match: /^x7_/,
  },
  {
    code: "X8",
    group: "stress",
    title: "Disguised and imitated writing",
    question: "Writers who deliberately hid their style, or imitated a famous author, against their usual writing.",
    why: "Tests whether a deliberate disguise defeats the model, and whether imitation causes false matches.",
    note: "experiments/notes/X8.md",
    match: /^x8_/,
  },
  {
    code: "X10",
    group: "stress",
    title: "Machine-rewritten text",
    question: "Essays run through machine translation into another language and back, compared with the writer's own text.",
    why: "Rewriting tools can wash out a style; this measured how much.",
    note: "experiments/notes/X10.md",
    match: /^x10a_/,
  },
  {
    code: "X11",
    group: "stress",
    title: "Real group chat",
    question: "Ubuntu IRC chat logs from 2004 to 2019: many people talking at once in short lines.",
    why: "The first test on multi-party chat, close to Discord or Telegram cases.",
    note: "experiments/notes/X11.md",
    match: /^x11_/,
  },
  {
    code: "X12",
    group: "candidates",
    title: "A competition recipe",
    question: "Rebuilt a method from the PAN 2021 authorship contest (a learned comparison of writing-habit differences) and compared it with LUAR on four kinds of writing.",
    why: "Checked whether a well-known published approach beats the model we use.",
    note: "experiments/notes/X12.md",
    match: /^x12_|e1d/,
  },
  {
    code: "X19",
    group: "built",
    title: "More email writers for calibration",
    question: "Tried a different fitting arrangement so more Enron writers could be used to set the email thresholds.",
    why: "With few writers, the thresholds are too strict for email to ever say Supports.",
    note: "experiments/notes/X19.md",
    match: /^x19_/,
  },
  {
    code: "W3-A",
    group: "built",
    title: "Turning scores into answers",
    question: "For each kind of writing, converted LUAR's raw similarity into a likelihood ratio and chose where Supports and Inconsistent begin, using validation writers only. Variants tried combining LUAR with other methods.",
    why: "This is how the deployed model gets its calibrated answers and thresholds.",
    note: "experiments/notes/W3A.md",
    match: /^w3a_/,
  },
  {
    code: "W4-A",
    group: "built",
    title: "The sealed final test",
    question: "The frozen model applied once to writers held back from all development, per kind of writing.",
    why: "The honest, run-once measure of how well Ryuzaki works. The About page's figures come from here.",
    note: "docs/notes/W4-A.md",
    match: /^w4a_sealed/,
  },
  {
    code: "W5",
    group: "built",
    title: "More known text for chat",
    question: "Calibrated group chat separately for cases with 100 or more known messages, then a sealed test on chat writers never used before.",
    why: "Earlier work showed extra known chat text helps, but the app was throwing it away.",
    note: "docs/notes/W5.md",
    match: /^w5_/,
  },
  {
    code: "W6",
    group: "built",
    title: "Technical email",
    question: "Apache software mailing lists as a new calibration population for technical email, with its own sealed test.",
    why: "Business email had too few writers to calibrate; technical lists have many.",
    note: "docs/notes/W6.md",
    match: /^w6_/,
  },
  {
    code: "X23",
    group: "candidates",
    title: "A richer combined model",
    question: "LUAR combined with a second style model's features and a learned decision layer, against LUAR alone; developed on half the writers, confirmed on the other half.",
    why: "Tested whether a more complex model earns its place (it must win beyond its error bars).",
    note: "docs/notes/X23.txt",
    match: /^x23_/,
  },
  {
    code: "X24",
    group: "stress",
    title: "Habit statistics within a community",
    question: "Scaled the writing-habit statistics by how much they vary inside a community, not across everyone.",
    why: "Inside a tight community the habits that tell people apart vary less.",
    note: "experiments/notes/X24.md",
    match: /^x24_/,
  },
  {
    code: "X25",
    group: "candidates",
    title: "Tuning the combined model per genre",
    question: "Let each kind of writing get its own weights in the combined model, screened on development writers.",
    why: "One set of weights may not suit chat, SMS, forum and email alike.",
    note: "docs/notes/X25.txt",
    match: /^x25b?_(development|expanded|forum)/,
  },
  {
    code: "X25c",
    group: "candidates",
    title: "Forum check forward in time",
    question: "Thresholds fixed on one quarter of forum posts, then tested on the next quarter with new writers.",
    why: "A prospective test: the model is judged on data it could not have seen when settings were chosen.",
    note: "docs/notes/X25c.txt",
    match: /^x25c_/,
  },
  {
    code: "X25d",
    group: "candidates",
    title: "Reading longer messages",
    question: "LUAR reading up to 128 tokens per message instead of 32.",
    why: "Long messages were being cut short.",
    note: "docs/notes/X25-input-comparability.txt",
    match: /^x25d_/,
  },
  {
    code: "X26",
    group: "candidates",
    title: "Longer reading in the combined model",
    question: "The X23 combined model refitted with the longer-reading LUAR, plus thresholds fixed for technical email.",
    why: "Prepared a single frozen candidate for a later held-out test.",
    note: "docs/notes/X26.txt",
    match: /^x26_/,
  },
  {
    code: "XC",
    group: "tools",
    title: "Cross-compare check",
    question: "40 chat users each split into an earlier and a later file; how often does the right person rank first?",
    why: "Tests the Cross-compare page on real data.",
    note: "docs/notes/cross-compare.md",
    match: /^cross_compare_/,
  },
  {
    code: "SC",
    group: "tools",
    title: "Search cost",
    question: "How fast this computer reads accounts and searches stored style profiles.",
    why: "Sizes how big a cross-comparison can be.",
    note: "scripts/bench_search_cost.py",
    match: /^search_cost/,
  },
];

export function studyOf(runId: string): Study | null {
  return STUDIES.find((s) => s.match.test(runId)) ?? null;
}

/** How to read a run id, part by part. */
export const NAME_KEY: [string, string][] = [
  ["w3a, w4a, x11 …", "the study code (cards above)"],
  ["enron, reddit, nus, ubuntu, asf, rj, mac", "the data: office email, forum posts, text messages, IRC chat, technical email, disguise essays, Wikipedia"],
  ["train / val", "scores for the training writers / the validation writers; the sealed test writers appear only in “sealed” runs"],
  ["luar", "LUAR alone, the model the app uses"],
  ["fusion, E4", "LUAR combined with other methods"],
  ["e1d, difflr", "the PAN competition recipe (X12)"],
  ["q5", "only pairs with at least 5 questioned messages"],
  ["sized", "the calibration knows how much text each side had"],
  ["slicemax", "one threshold, the strictest across all text sizes"],
  ["auth", "error rates counted per writer, not per pair"],
  ["iso", "a different calibration curve (isotonic)"],
  ["k100, big", "large known samples (100+ messages)"],
  ["trailing codes", "fingerprints of the settings and of the exact pairs; two runs with the same last code scored identical pairs"],
];

/** The comparator ids that appear inside run results. */
export const COMPARATORS: [string, string][] = [
  ["E0", "character patterns (letter sequences)"],
  ["E1", "writing-habit statistics (punctuation, word length, …)"],
  ["E1d", "the PAN competition recipe"],
  ["E2", "LUAR, the neural style model the app uses"],
  ["E3", "STAR, a second neural style model"],
  ["E4", "LUAR plus writing-habit statistics, combined"],
];
