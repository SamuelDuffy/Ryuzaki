// Findings: "Stress tests". X7, X8 and X10 keep their per-condition numbers in analysis files the
// research API does not serve, so their findings carry no numbers and point to the note.
import { fact, type Finding } from "./fact";

const x1 = fact(
  "runs",
  "x_reddit_to_enron_baselines-7b2ff74d-6d570b02",
  "metrics.json",
);
const x2 = fact(
  "runs",
  "x_reddit_to_enron_neural-411cf305-6d570b02",
  "metrics.json",
);
const x3Reddit = fact(
  "runs",
  "x3_enron_adapt_redditfit-edd919a1-49daa169",
  "metrics.json",
);
const x3Enron = fact(
  "runs",
  "x3_enron_adapt_enronfit-3fa90c78-b3a5cb51",
  "metrics.json",
);
const x4 = fact("runs", "x4_enron_snorm-05e25f80-b3a5cb51", "metrics.json");
const x5 = fact(
  "runs",
  "x5_reddit_questioned-bb711d98-a18dab61",
  "metrics.json",
);
const x6 = fact("runs", "w3a_nus_val-cb82e57b-e8c5ee64", "metrics.json");
const x11 = fact("runs", "x11_ubuntu_val-d2804431-cb31e9ca", "metrics.json");
const x24 = fact("runs", "x24_reddit_val-c7392858-a64970ba", "metrics.json");
const rec = (i: number, field = "value") => ["records", i, "record", field];

export const stress: Record<string, Finding> = {
  X1: {
    text: "Fitted on Reddit only, the classic methods still worked on Enron email: ROC-AUC {0} for character n-grams and {1} for writing-habit statistics with 25 messages a side ({2} writers). Against people in the same email thread both fell to {3} and {4}. An early collapse on same-thread pairs turned out to be repeated signatures and was retracted.",
    facts: [
      x1("dec3", ...rec(79)),
      x1("dec3", ...rec(169)),
      x1("int", ...rec(79, "n_authors")),
      x1("dec3", ...rec(73)),
      x1("dec3", ...rec(163)),
    ],
  },
  X2: {
    text: "LUAR carried over from Reddit to work email it had not seen: against different people in the same thread, ROC-AUC {0} with 10 messages a side and {1} with 25, ahead of STAR ({2}, {3}) and both classic methods. So its Reddit score was not only memory.",
    facts: [
      x2("dec3", ...rec(43)),
      x2("dec3", ...rec(73)),
      x2("dec3", ...rec(133)),
      x2("dec3", ...rec(163)),
    ],
  },
  X3: {
    text: "Refitting the classic methods on the community's own email did not help: character n-grams fell from ROC-AUC {0} to {1} (10 messages a side), and habit statistics moved from {2} to {3}, inside the noise. About 40 Enron writers is too few to re-estimate thousands of weights. Negative result.",
    facts: [
      x3Reddit("dec3", ...rec(49)),
      x3Enron("dec3", ...rec(49)),
      x3Reddit("dec3", ...rec(139)),
      x3Enron("dec3", ...rec(139)),
    ],
  },
  X4: {
    text: "Scoring LUAR against a reference crowd (S-norm) showed no clear gain on email: same-thread ROC-AUC {0} plain against {1} normalised, and same-writer pairs found at 5% false matches {2} against {3}, with a paired difference that includes zero. LUAR is already near its ceiling here; plain LUAR stays.",
    facts: [
      x4("dec3", ...rec(43)),
      x4("dec3", ...rec(223)),
      x4("dec3", ...rec(46)),
      x4("dec3", ...rec(226)),
    ],
  },
  X5: {
    text: "The amount of questioned text dominates. Against the 10 known messages of writers on the same subreddit, LUAR found {0} of same-writer pairs at 5% false matches from 1 questioned message, {1} from 3 and {2} from 5 ({3} writers). Hence the rule: fewer than 5 questioned messages gives INCONCLUSIVE. Scoring against a large reference crowd helped most when the questioned text was short.",
    facts: [
      x5("dec3", ...rec(70)),
      x5("dec3", ...rec(100)),
      x5("dec3", ...rec(130)),
      x5("int", ...rec(70, "n_authors")),
    ],
  },
  X6: {
    text: "LUAR also carried over to text messages with nothing trained on SMS: ROC-AUC {0} from 10 known and 1 questioned message, {1} at 25 a side and {2} at 50 a side ({3} senders, random different-writer pairs). Each text is only a few words, so SMS needs more messages than email for the same evidence.",
    facts: [
      x6("dec3", ...rec(979)),
      x6("dec3", ...rec(1069)),
      x6("dec3", ...rec(1219)),
      x6("int", ...rec(1219, "n_authors")),
    ],
  },
  X7: {
    text: "Register beats identity. The same Wikipedia editor writing articles and writing on talk pages scored as less alike than two different editors writing in the same register, for every method, and more text did not help. With register held the same on both sides the author signal comes back, weakened. Numbers in the note.",
    facts: [],
  },
  X8: {
    text: "Deliberate disguise or imitation pushed every method, LUAR included, close to chance. Imitating a novelist moved writers away from everyone rather than toward any one person, so false matches did not rise. The risk is wrongly ruling the real author out, so a style mismatch is never read as exclusion when disguise is possible. Numbers in the note.",
    facts: [],
  },
  X10: {
    text: "Machine translation round trips weakened the author signal step by step, down to chance after two hops (English to German to Japanese and back). Different writers did not start to match each other; the true author was ruled out. AI rewriting of real text is in the same note. Numbers in the note.",
    facts: [],
  },
  X11: {
    text: "LUAR worked on real multi-party chat: ROC-AUC {0} and {1} of same-writer pairs found at 5% false matches with 25 lines a side, on {2} IRC nicks it had never seen. The classic methods are weak on short chat lines, and a single line is weak evidence for any method.",
    facts: [
      x11("dec3", ...rec(601)),
      x11("dec3", ...rec(604)),
      x11("int", ...rec(601, "n_authors")),
    ],
  },
  X24: {
    text: "Rescaling the writing-habit statistics by each community's own spread changed almost nothing: same-writer pairs found at 5% false matches against the same subreddit went from {0} to {1} at 25 messages a side ({2} writers), a difference whose interval includes zero. The plain statistics stay.",
    facts: [
      x24("dec3", ...rec(70)),
      x24("dec3", ...rec(160)),
      x24("int", ...rec(70, "n_authors")),
    ],
  },
};
