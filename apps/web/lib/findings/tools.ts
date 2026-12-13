// Findings: "Tooling checks".
import { fact, type Finding } from "./fact";

const xc = fact("runs", "cross_compare_irc-b4edaf64", "results.json");
const sc = fact("runs", "search_cost-96cdcbe0", "timings.json");

export const tools: Record<string, Finding> = {
  XC: {
    text: "With {0} IRC writers compared all against all (known messages earlier, questioned later), the true writer came first for {1} of them and in the top 5 for {2}. Different writers still drew {3} false SUPPORTS per questioned account on average, so the page presents a list of leads, not a finding. All {4} pairs took {5} seconds on a laptop CPU.",
    facts: [
      xc("int", "n_nicks"),
      xc("pct", "rank", "top1", "value"),
      xc("pct", "rank", "top5", "value"),
      xc("dec2", "decisions", "false_supports_per_query_mean"),
      xc("int", "plan", "n_pairs"),
      xc("int", "timing", "all_vs_all_seconds"),
    ],
  },
  SC: {
    text: "Encoding is the cost, not comparing: LUAR read {0} messages a second on this laptop's CPU and {1} on its GPU, while comparing one account's vector against {2} stored vectors took {3} ms.",
    facts: [
      sc("int", "encode", 0, "messages_per_second"),
      sc("int", "encode", 1, "messages_per_second"),
      sc("int", "search", 3, "n_accounts"),
      sc("dec1", "search", 3, "median_ms"),
    ],
  },
};
