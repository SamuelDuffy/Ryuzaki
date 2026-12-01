// Case history wording and the "comparison setup" export (F8).
// Both use only what the API returns for a saved case: ids, hashes, counts, times and the
// examiner's own choices. Never message text.
import type { CaseEvent, CaseResponse } from "./api/types";
import type { WsRules } from "./demo/caseWorkspace";
import { DECISION_DISPLAY } from "./semantics";

const plural = (n: number, one: string) => `${n.toLocaleString("en-GB")} ${one}${n === 1 ? "" : "s"}`;

const CHANGED: Record<string, string> = {
  name: "the case name",
  notes: "the notes",
  choices: "the known and questioned choice",
  retention_days: "how long the case is kept",
};

const PROPOSED: Record<string, string> = {
  compare_accounts: "The assistant proposed a comparison",
  list_accounts: "The assistant listed the accounts",
  propose_alias_merge: "The assistant suggested two names may be one person",
  refuse: "The assistant declined a request outside what Ryuzaki does",
  ask_clarification: "The assistant asked for more information",
};

/** The skeptical reviewer's warning ids (A7), in a few plain words each. */
const REVIEW_WARNING: Record<string, string> = {
  sides_linked: "sides linked as one person",
  same_file: "both sides from one conversation",
  register_mismatch: "different kinds of writing",
  time_gap: "long time between the sides",
  ai_era: "only one side after AI assistants",
  heavy_quote_removal: "much quoted text removed",
  shared_or_bot_name: "shared or bot-like account",
  name_pattern: "numbered account names",
  small_side: "close to the minimum size",
  side_has_links: "a side has linked accounts",
  register_unchecked: "kind of writing guessed from the format",
};

const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** Date and time of an event, in the examiner's time zone. */
export const eventTime = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

const job = (e: CaseEvent) => (e.job_id ? ` (job ${e.job_id.slice(0, 8)})` : "");

const MAPPING_SOURCE: Record<string, string> = {
  assistant: "suggested by the assistant, approved by the examiner",
  heuristic: "suggested by fixed rules, approved by the examiner",
  examiner: "chosen by the examiner",
};

/** F7b: the suggestion that was on screen before the mapping was approved (field paths only). */
function proposalShown(p: NonNullable<CaseEvent["mapping_proposal"]>, approved: Record<string, string>): string {
  const by = p.source === "assistant" ? "the assistant" : "fixed rules";
  if (!p.mapping) return `No suggestion from ${by} was available`;
  const suggested = Object.entries(p.mapping).filter(([, v]) => v != null);
  const same =
    suggested.length === Object.keys(approved).length && suggested.every(([k, v]) => approved[k] === v);
  return `A suggestion from ${by} was shown${same ? "" : ` and changed (it suggested ${suggested.map(([k, v]) => `${k} = ${v}`).join(", ")})`}`;
}

/** One plain sentence per event. Ids and counts only (and mapped field names, never values). */
export function describeEvent(e: CaseEvent): string {
  switch (e.event) {
    case "case_created":
      return e.retention_days != null && e.delete_after
        ? `Case saved, to be kept ${plural(e.retention_days, "day")} (until ${day(e.delete_after)})`
        : "Case saved";
    case "case_file_added":
      return `Added ${e.file_id ?? "a file"}${e.format ? ` (${e.format}` : ""}${
        e.format && e.file_bytes != null ? `, ${plural(e.file_bytes, "byte")})` : e.format ? ")" : ""
      }${e.mapping ? `, read with a field mapping (${MAPPING_SOURCE[e.mapping_source ?? ""] ?? "approved"}): ${Object.entries(e.mapping).map(([k, v]) => `${k} = ${v}`).join(", ")}` : ""}${
        e.mapping && e.mapping_proposal ? `. ${proposalShown(e.mapping_proposal, e.mapping)}` : ""
      }`;
    case "case_file_deleted":
      return `Removed ${e.file_id ?? "a file"} and its copy on this computer`;
    case "case_updated": {
      const parts = (e.changed ?? []).map((c) => CHANGED[c] ?? c);
      const what = parts.length ? parts.join(" and ") : "the case";
      const keep = e.retention_days != null ? `, now kept ${plural(e.retention_days, "day")}` : "";
      return `Changed ${what}${keep}`;
    }
    case "plan_proposed":
      return PROPOSED[e.tool ?? ""] ?? "The assistant answered a request";
    case "plan_approved":
      return e.questioned_file_id && e.known_file_id
        ? `You approved the assistant’s proposal: questioned writing in ${e.questioned_file_id}, known writing in ${e.known_file_id}`
        : "You approved the assistant’s proposal";
    case "plan_reviewed": {
      const what = e.reviewed === "proposal" ? "the assistant’s proposal" : "the question";
      const where =
        e.questioned_file_id && e.known_file_id
          ? ` (questioned writing in ${e.questioned_file_id}, known writing in ${e.known_file_id})`
          : "";
      const ids = e.warning_ids ?? [];
      return `The reviewer checked ${what}${where}: ${
        ids.length ? `${plural(ids.length, "warning")}, ${ids.map((i) => REVIEW_WARNING[i] ?? i).join("; ")}` : "no warnings"
      }`;
    }
    case "comparison_started": {
      const d = e.decision && e.decision in DECISION_DISPLAY ? DECISION_DISPLAY[e.decision as keyof typeof DECISION_DISPLAY].title : null;
      return `Comparison run${job(e)}${d ? `. Result: ${d.toLowerCase()}` : ""}`;
    }
    case "report_exported":
      return `Printable report opened${job(e)}`;
    case "comparison_deleted":
      return `Comparison report deleted${job(e)}`;
    default:
      return "Recorded event";
  }
}

/** The last comparison run from this case that has not been deleted, if any. */
export function latestJob(events: CaseEvent[]): string | null {
  const deleted = new Set(events.filter((e) => e.event === "comparison_deleted").map((e) => e.job_id));
  const started = events.filter((e) => e.event === "comparison_started" && e.job_id && !deleted.has(e.job_id));
  return started.at(-1)?.job_id ?? null;
}

export const SETUP_KIND = "ryuzaki-comparison-setup";

/**
 * What was compared and with which rules: case id, exhibits (hash, format, counts), the chosen
 * accounts, the rules' source and profile version, and the job id. No message text, no notes,
 * no file names.
 */
export function comparisonSetup(c: CaseResponse, rules: WsRules, jobId: string | null, exportedAt: Date) {
  return {
    kind: SETUP_KIND,
    version: 1,
    exported_at: exportedAt.toISOString(),
    case_id: c.case_id,
    exhibits: c.files.map((f) => ({
      file_id: f.file_id,
      sha256: f.preview.sha256,
      format: f.preview.format,
      parser_version: f.preview.parser_version,
      n_bytes: f.preview.n_bytes,
      n_messages: f.preview.n_messages,
      n_accounts: f.preview.speakers.length,
    })),
    known: c.choices.known ?? null,
    questioned: c.choices.questioned ?? null,
    rules: {
      source: rules.source === "profile" ? "deployed profile" : "built-in copy (service not running a calibrated profile)",
      model_profile: rules.profile,
      model_version: rules.version,
    },
    job_id: jobId,
  };
}
