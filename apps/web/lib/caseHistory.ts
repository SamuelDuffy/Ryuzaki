// Case history wording and the "comparison setup" export (F8).
// Both use only what the API returns for a saved case: ids, hashes, counts, times and the
// examiner's own choices. Never message text.
import type { CaseEvent, CaseResponse } from "./api/types";
import type { WsRules } from "./caseWorkspace";
import { BASIS_TEXT } from "./aliases";
import { DECISION_DISPLAY } from "./semantics";

const MENTION_ACTION: Record<string, string> = {
  add: "marked",
  confirm: "confirmed",
  retype: "retyped",
  adjust: "adjusted the span of",
  dismiss: "dismissed",
  link: "linked",
  unlink: "unlinked",
  undo: "undid a change to",
};

const plural = (n: number, one: string) => `${n.toLocaleString("en-GB")} ${one}${n === 1 ? "" : "s"}`;
const matches = (n: number) => `${n.toLocaleString("en-GB")} ${n === 1 ? "match" : "matches"}`;

const CHANGED: Record<string, string> = {
  name: "the case name",
  notes: "the notes",
  choices: "the known and questioned choice",
  retention_days: "how long the case is kept",
};

type PooledRefs = CaseEvent["pooled_known"];

/** F6b: ". Known writing included 1 linked account (E3), your assumption". */
function pooledText(side: string, refs: PooledRefs): string {
  if (!refs?.length) return "";
  const where = refs.map((r) => r.file_id ?? "an exhibit").join(", ");
  return `. ${side.charAt(0).toUpperCase()}${side.slice(1)} writing included ${plural(refs.length, "linked account")} (${where}), your assumption`;
}

/** RP10: a redacted copy made, approved or revoked (ids only; never what was redacted). */
function redactedText(e: CaseEvent): string {
  const of = e.file_id ? ` of an item in ${e.file_id}` : "";
  if (e.event === "derivative_approved") return `Approved a redacted copy${of} after its leakage checks passed`;
  if (e.event === "derivative_revoked") return `Revoked a redacted copy${of}; its file was deleted`;
  return `Made a redacted copy${of}`;
}

function noteLength(n: number | null | undefined): string {
  if (n == null) return "";
  return n === 0 ? ", now empty" : `, ${plural(n, "character")}`;
}

const PROPOSED: Record<string, string> = {
  compare_accounts: "The assistant proposed a comparison",
  list_accounts: "The assistant listed the accounts",
  propose_alias_merge: "The assistant suggested two names may be one person",
  refuse: "The assistant declined a request outside what Ryuzaki does",
  ask_clarification: "The assistant asked for more information",
};

/** Removal reasons (F7a), in the plain words of the removed-text section, lower case. */
const REMOVED_REASON: Record<string, string> = {
  system: "system notices",
  bot: "bot messages",
  quote: "quote-only messages",
  forward: "forwarded messages",
  empty: "empty messages",
  media: "media placeholders",
  quoted_lines: "quoted lines",
  quoted_reply: "quoted earlier emails",
  forwarded_part: "forwarded email text",
  signature: "signatures",
};

const list = (xs: string[]) =>
  xs.length <= 1 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;

/** RP05 review actions, as the history names them. */
const REVIEW_ACTION: Record<string, string> = {
  reviewed: "Marked reviewed",
  needs_follow_up: "Marked for follow-up",
  not_relevant: "Marked not relevant",
  unreviewed: "Marked unreviewed",
  tag: "Tagged",
  untag: "Removed a tag",
  bookmark: "Bookmarked",
  unbookmark: "Removed bookmarks",
};

/** One review operation: what was done, to how many, and how many were not saved. */
function reviewOpText(e: CaseEvent): string {
  const what = REVIEW_ACTION[e.action ?? ""] ?? "Reviewed";
  const asked = e.n_requested ?? 0;
  const done = e.n_applied ?? 0;
  let tail = "";
  if (e.n_conflict) tail = ` (${e.n_conflict} changed in another tab, not saved)`;
  else if (asked > done) tail = ` (${asked - done} not applied)`;
  return `${what}: ${done} of ${plural(asked, "item")}${tail}`;
}

/** The skeptical reviewer's warning ids (A7), in a few plain words each. */
const REVIEW_WARNING: Record<string, string> = {
  sides_linked: "sides linked as one person",
  same_file: "both sides from the same file",
  register_mismatch: "different kinds of writing",
  time_gap: "long time between the sides",
  ai_era: "only one side after AI assistants",
  dates_unknown: "dates unknown on a side",
  heavy_quote_removal: "much quoted text removed",
  shared_or_bot_name: "shared or bot-like account",
  name_pattern: "numbered account names",
  small_side: "close to the minimum size",
  side_has_links: "a side has linked accounts",
  register_unchecked: "kind of writing guessed from the format",
};

/** The automatic checks' warnings in plain words, or "no warnings". */
const warningsText = (ids: string[]) =>
  ids.length ? `${plural(ids.length, "warning")}, ${ids.map((i) => REVIEW_WARNING[i] ?? i).join("; ")}` : "no warnings";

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

const words = (s: string) => s.replaceAll("_", " ");
const role = (r: string | null | undefined) => words(r ?? "examiner");
const RETENTION_OUTCOME: Record<string, string> = {
  refused: "refused",
  ack_required: "held for acknowledgement",
  acknowledged: "went ahead after a warning was acknowledged",
};

/** One plain sentence per event. Ids and counts only (and mapped field names, never values). */
const LEAD_REOPENED: Record<string, string> = {
  cited_artifact_changed: "a cited original changed",
  draft_changed: "the draft changed",
  snapshot_changed: "the case's exhibits changed",
};

export function describeEvent(e: CaseEvent): string {
  switch (e.event) {
    case "case_created":
      return e.retention_days != null && e.delete_after
        ? `Case saved, to be kept ${plural(e.retention_days, "day")} (until ${day(e.delete_after)})`
        : "Case saved";
    case "case_file_added":
      return `Added ${e.file_id ?? "a file"}${e.format ? ` (${e.format}` : ""}${
        e.format ? `${e.file_bytes != null ? `, ${plural(e.file_bytes, "byte")}` : ""})` : ""
      }${e.mapping ? `, read with a field mapping (${MAPPING_SOURCE[e.mapping_source ?? ""] ?? "approved"}): ${Object.entries(e.mapping).map(([k, v]) => `${k} = ${v}`).join(", ")}` : ""}${
        e.mapping && e.mapping_proposal ? `. ${proposalShown(e.mapping_proposal, e.mapping)}` : ""
      }${e.reader ? ` (${e.artifact_kind ?? "exhibit"}, read as ${e.reader})` : ""}`;
    case "case_device_log_added":
      return `Added ${e.file_id ?? "a file"} (device log)`;
    case "case_clock_declaration_saved":
      return `Saved clock declaration version ${e.declaration_version ?? "?"} for ${e.file_id ?? "a device log"} (experimental)`;
    // BT03: examiner records on a recording (ids and closed-list reasons only).
    case "audio_mark_saved":
      return `Marked a possible discontinuity in ${e.file_id ?? "a recording"} (${(e.reason_code ?? "").replaceAll("_", " ")})`;
    case "audio_mark_deleted":
      return `Removed a possible-discontinuity mark from ${e.file_id ?? "a recording"}`;
    case "audio_conditions_saved":
      return `Declared recording conditions version ${e.declaration_version ?? "?"} for ${e.file_id ?? "a recording"}`;
    // RP02 intake: ids, digests, sizes, types and fixed codes only (never a file name).
    case "intake_batch_opened":
      return `Intake batch opened for ${plural(e.n_items ?? 0, "file")}`;
    case "intake_item_stored":
      return `Intake ${e.intake_item_id ?? "item"} received (${[e.detected_type, e.file_bytes != null ? plural(e.file_bytes, "byte") : null].filter(Boolean).join(", ")})`;
    case "intake_item_failed":
      return `Intake ${e.intake_item_id ?? "item"} failed: ${(e.failure_code ?? "error").replaceAll("_", " ")}`;
    case "intake_item_duplicate":
      return `Intake ${e.intake_item_id ?? "item"} is a duplicate of ${e.duplicate_of ?? "another file"}`;
    case "intake_batch_cancelled":
      return e.intake_item_id
        ? `Intake ${e.intake_item_id} cancelled`
        : `Intake batch cancelled (${plural(e.n_items ?? 0, "file")} not added)`;
    case "intake_batch_abandoned":
      return `Intake batch abandoned after a day idle (${plural(e.n_items ?? 0, "file")} not added)`;
    // Reserved for the review platform lanes (RP04 search, RP05 review), which give them their
    // own sentences.
    // RP04: a search is kept as its hash and length (never the query); derivatives by id and kind.
    case "search_run":
      return `Searched the case (query ${(e.query_sha256 ?? "").slice(0, 12) || "hash not recorded"}, ${plural(e.query_length ?? 0, "character")}): ${plural(e.n_hits ?? 0, "match")}`;
    case "search_saved":
      return `Saved a search (query ${(e.query_sha256 ?? "").slice(0, 12) || "hash not recorded"})`;
    case "derivative_added":
      if (e.derivative_kind === "redacted") return redactedText(e);
      return e.derivative_kind === "preview" ? `Made a preview of an image${e.file_id ? ` in ${e.file_id}` : ""}` : `Added ${e.derivative_kind === "text_ocr" ? "an OCR text" : "a derived copy"} for ${e.file_id ?? "an exhibit"}, not yet approved`;
    case "derivative_approved":
      if (e.derivative_kind === "redacted") return redactedText(e);
      return `Approved ${e.derivative_kind === "text_ocr" ? "the OCR text" : "a derived copy"} of ${e.file_id ?? "an exhibit"} for search`;
    case "derivative_revoked":
      if (e.derivative_kind === "redacted") return redactedText(e);
      return `Revoked ${e.derivative_kind === "text_ocr" ? "the OCR text" : "a derived copy"} of ${e.file_id ?? "an exhibit"}`;
    // ER04: counts and revision only; the hypotheses' text stays with the case.
    case "hypotheses_saved":
      return `You saved hypotheses (save ${e.matrix_revision ?? 1}: ${(e.n_hypotheses ?? 0).toLocaleString("en-GB")} ${e.n_hypotheses === 1 ? "hypothesis" : "hypotheses"}, ${plural(e.n_observations ?? 0, "observation")}, ${plural(e.n_tests ?? 0, "test")}, ${plural(e.n_sources ?? 0, "source")})`;
    case "hypotheses_deleted":
      return "You deleted a set of hypotheses";
    // Findings: id, revision and reference count only; the statement stays with the case.
    case "finding_saved":
      return `You ${e.finding_revision && e.finding_revision > 1 ? `edited a finding (save ${e.finding_revision})` : "recorded a finding"} with ${plural(e.n_sources ?? 0, "reference")}`;
    case "finding_deleted":
      return "You deleted a finding";
    case "findings_report_exported":
      return `Downloaded a findings report: ${plural(e.n_items ?? 0, "finding")}, no message text (document ${(e.export_sha256 ?? "").slice(0, 12)})`;
    case "acquisitions_saved":
      return `You declared acquisition inputs (save ${e.plan_revision ?? 1}: ${plural(e.n_candidates ?? 0, "candidate")}, ${(e.n_authorized ?? 0).toLocaleString("en-GB")} authorized)`;
    case "acquisitions_deleted":
      return "You deleted a set of acquisition inputs";
    // ER02: counts, rule and decision only; reasons and edits stay with the case.
    case "objections_reviewed":
      return `You ran the objection review (${plural(e.n_objections ?? 0, "objection")} proposed, ${(e.n_new ?? 0).toLocaleString("en-GB")} new)`;
    case "objection_decided":
      return `You ${e.objection_state ?? "decided"} an objection (${(e.objection_rule ?? "rule").replace(/_/g, " ")})`;
    // RP05: review operations and notes (ids and counts; never a tag or note text).
    case "review_bulk_applied":
      return reviewOpText(e);
    case "review_note_saved":
      return e.note_revision && e.note_revision > 1 ? "Edited a review note" : "Added a review note";
    case "review_note_deleted":
      return "Deleted a review note";
    // ER09: the derived exhibit is named; the source and basis code stay in the trail.
    case "dependency_declared":
      return `You declared ${e.file_id ?? "an exhibit"} derived from another exhibit`;
    case "dependency_withdrawn":
      return `You withdrew a derived-from link for ${e.file_id ?? "an exhibit"}`;
    // Phase 10: ids, codes and directions stay in the trail; no account or key is named here.
    case "cross_platform_spec_declared":
      return `You declared a cross-platform specification (known ${e.file_id ?? "an exhibit"})`;
    case "cross_platform_spec_withdrawn":
      return "You withdrew a cross-platform specification";
    case "cross_platform_enrollment_added":
      return "You added an entry to the cross-platform enrollment record";
    case "cross_platform_enrollment_withdrawn":
      return "You withdrew an entry from the cross-platform enrollment record";
    case "reconstruction_decided":
      return "You made a conversation reconstruction decision";
    case "reconstruction_withdrawn":
      return "You withdrew a conversation reconstruction decision";
    case "fragility_run_saved":
      return "Fragility run saved";
    // AI-3: lead verification (ids, rounds and counts; the draft and rationale stay with the case).
    case "lead_review_queued":
      return `Drafted lead ${e.lead_id ?? ""} queued for review (${plural(e.n_cited ?? 0, "cited original")})`;
    case "lead_review_started":
      return `You began reviewing lead ${e.lead_id ?? ""} (round ${e.lead_round ?? 1})`;
    case "lead_interpretation_revealed":
      return `You opened every cited original of lead ${e.lead_id ?? ""}, then showed its interpretation`;
    case "lead_review_decided":
      return `You marked lead ${e.lead_id ?? ""} ${e.lead_decision ?? "decided"}`;
    case "lead_promoted":
      return `You promoted lead ${e.lead_id ?? ""} to a reviewed finding`;
    case "lead_review_invalidated":
      return `Lead ${e.lead_id ?? ""} reopened (round ${e.lead_round ?? ""}): ${LEAD_REOPENED[e.invalidation_reason ?? ""] ?? "the case's exhibits changed"}`;
    case "investigation_job_created":
      return "Investigation job created";
    case "investigation_job_run":
      return "Investigation job run (drafts, not verified)";
    case "investigation_notes_authorized":
      return "You authorized an investigation job to read notes, to reconcile its frozen evidence pass";
    case "investigation_notes_reconciled":
      return "An investigation job's frozen evidence pass was reconciled with the authorized notes";
    // XCASE: the pool's name and the identifiers stay out of the trail (hash and counts only).
    case "correlation_pool_joined":
      return "You added this case to a correlation pool";
    case "correlation_pool_left":
      return "You took this case out of its correlation pool";
    case "correlation_queried":
      return `Searched ${plural(e.n_cases ?? 0, "other case")} in the pool for ${e.file_id ?? "an exhibit"}'s identifiers: ${matches(e.n_matches ?? 0)}, ${plural(e.n_collisions ?? 0, "collision")}`;
    case "correlation_searched":
      return `Searched from case ${(e.peer_case_id ?? "").slice(0, 8) || "in the pool"} (correlation pool): ${matches(e.n_matches ?? 0)}, ${plural(e.n_collisions ?? 0, "collision")} here`;
    // XCASE-PHONE: declaration hash only, never column names.
    case "identifier_columns_declared":
      return `You declared the identifier columns of ${e.file_id ?? "a record exhibit"}`;
    case "identifier_columns_cleared":
      return `You withdrew the identifier columns of ${e.file_id ?? "a record exhibit"}`;
    // Gap 11: number-to-alias links (ids and codes; the number, the alias and notes stay out).
    case "number_link_proposed":
      return `You proposed a number-to-alias link ${(e.number_link_id ?? "").slice(0, 8)} for an account in ${e.a_file_id ?? "an exhibit"} (${plural(e.n_items ?? 0, "call record")} cited; not an assertion)`;
    case "number_link_confirmed":
      return `You confirmed number-to-alias link ${(e.number_link_id ?? "").slice(0, 8)}: now your assertion`;
    case "number_link_rejected":
      return `You rejected proposed number-to-alias link ${(e.number_link_id ?? "").slice(0, 8)}`;
    case "number_link_revoked":
      return `You revoked number-to-alias link ${(e.number_link_id ?? "").slice(0, 8)}${e.number_link_reason ? ` (${words(e.number_link_reason)})` : ""}; earlier exports holding it are invalidated`;
    // Optional 11: mention reviews and entities (ids only; never a value or a label).
    case "entity_mention_reviewed":
      return `You ${MENTION_ACTION[e.action ?? ""] ?? "reviewed"} a mention in ${e.file_id ?? "an exhibit"}`;
    case "entity_saved":
      return "You made an entity";
    // Lab slice: ids, states, role labels and codes (the request's text stays with the request).
    case "lab_request_submitted":
      return `Examination request ${e.lab_request_id ?? ""} registered by the ${role(e.actor_role)} (${e.priority ?? "normal"} priority, ${plural(e.n_exhibits ?? 0, "exhibit")})`;
    case "lab_request_updated":
      return `Examination request ${e.lab_request_id ?? ""} changed by the ${role(e.actor_role)}: ${(e.changed ?? []).map(words).join(", ")}`;
    case "lab_request_transitioned":
      return `Examination request ${e.lab_request_id ?? ""} moved from ${words(e.from_state ?? "new")} to ${words(e.to_state ?? "")} by the ${role(e.actor_role)}${e.reason_code ? ` (${words(e.reason_code)})` : ""}`;
    case "lab_run_started":
      return `Processing run ${e.lab_run_id ?? ""} started for request ${e.lab_request_id ?? ""} (${plural(e.n_items ?? 0, "input")})`;
    case "lab_run_retried":
      return `Processing run ${e.lab_run_id ?? ""} retried (attempt ${e.attempt ?? 2}, ${plural(e.n_items ?? 0, "item")})`;
    case "lab_run_cancelled":
      return `Processing run ${e.lab_run_id ?? ""} cancelled`;
    case "retention_declared":
      return `Retention policy revision ${e.policy_revision ?? 1} declared by the ${role(e.actor_role)} (export: ${e.export_rule ?? "allow"}, sharing: ${e.share_rule ?? "allow"}${e.retain_until ? `, retain until ${e.retain_until}` : ""})`;
    case "retention_enforced":
      return `${e.retention_action === "share" ? "Sharing" : "Export"} ${RETENTION_OUTCOME[e.retention_outcome ?? ""] ?? "checked"} under retention policy revision ${e.policy_revision ?? 1}${e.retention_rule === "retention_period_ended" ? " (retention period ended)" : ""}`;
    // LE01 custody (ids, codes and role labels; parties and locations stay out of the trail).
    case "custody_item_registered":
      return `Custody item ${e.custody_item_id ?? ""} registered by the ${role(e.actor_role)} (${plural(e.n_exhibits ?? 0, "exhibit")} linked)`;
    case "custody_transferred":
      return `Custody of ${e.custody_item_id ?? ""} transferred (${(e.reason_code ?? "").replaceAll("_", " ")}), recorded by the ${role(e.actor_role)}`;
    case "custody_received":
      return `Receipt of ${e.custody_item_id ?? ""} acknowledged (transfer ${e.acknowledges_event_id ?? ""}) by the ${role(e.actor_role)}`;
    case "custody_relinked":
      return `Custody item ${e.custody_item_id ?? ""} relinked (${plural(e.n_exhibits ?? 0, "exhibit")}, ${plural(e.n_requests ?? 0, "request")})`;
    case "custody_corrected":
      return `Custody entry ${e.supersedes_event_id ?? ""} of ${e.custody_item_id ?? ""} corrected by the ${role(e.actor_role)} (the original is kept)`;
    // LE03 holds, expiry, purge and restore.
    case "legal_hold_placed":
      return `Legal hold ${e.hold_id ?? ""} placed by the ${role(e.actor_role)} (${(e.hold_basis ?? "").replaceAll("_", " ")})`;
    case "legal_hold_released":
      return `Legal hold ${e.hold_id ?? ""} released by the ${role(e.actor_role)} (${(e.release_reason ?? "").replaceAll("_", " ")})`;
    case "deletion_blocked":
      return `Deletion refused under ${plural(e.n_holds ?? 1, "legal hold")} (${(e.deletion_kind ?? "").replaceAll("_", " ")}${e.file_id ? ` of ${e.file_id}` : ""})`;
    case "retention_expiry_deferred":
      return "Retention period ended: the case is kept until an explicit purge";
    case "case_purged":
      return `Case purged by the ${role(e.actor_role)} after review of its scope (${plural(e.n_items ?? 0, "file")})`;
    case "case_restore_refused":
      return `Restore refused: ${e.n_missing ?? 0} missing, ${e.n_changed ?? 0} changed, ${e.n_unexpected ?? 0} unexpected files`;
    case "case_restored":
      return `Case restored by the ${role(e.actor_role)}: every file matched its purge manifest`;
    case "purged_case_destroyed":
      return `Purged case destroyed by the ${role(e.actor_role)}`;
    // file-triage: hash sets (id, use and count; never the set's name).
    case "hash_set_imported":
      return `Imported a ${e.hash_set_disposition === "known_good" ? "known-good" : "flag"} hash set (${e.n_hashes ?? 0} hashes)`;
    case "hash_set_removed":
      return `Removed a ${e.hash_set_disposition === "known_good" ? "known-good" : "flag"} hash set`;
    case "case_file_deleted":
      return `Removed ${e.file_id ?? "a file"} and its copy on this computer`;
    case "case_updated": {
      const parts = (e.changed ?? []).map((c) => CHANGED[c] ?? c);
      const what = parts.length ? parts.join(" and ") : "the case";
      const keep = e.retention_days != null ? `, now kept ${plural(e.retention_days, "day")}` : "";
      return `Changed ${what}${keep}`;
    }
    case "note_saved": {
      // Revision and length only: the notes' text is kept with the case, not in the trail.
      const which = e.note_revision != null ? ` (save ${e.note_revision.toLocaleString("en-GB")})` : "";
      const len = noteLength(e.note_length);
      return `You saved the case notes${which}${len}`;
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
      return `Automatic checks ran on ${what}${where}: ${warningsText(e.warning_ids ?? [])}`;
    }
    case "comparison_started": {
      const d = e.decision && e.decision in DECISION_DISPLAY ? DECISION_DISPLAY[e.decision as keyof typeof DECISION_DISPLAY].title : null;
      const checks =
        e.warning_ids == null
          ? ""
          : `. Automatic checks shown before it${e.review_phrasing === "assistant" ? " (worded by the assistant)" : ""}: ${warningsText(e.warning_ids)}`;
      return `Comparison run${job(e)}${d ? `. Result: ${d.toLowerCase()}` : ""}${checks}${pooledText("known", e.pooled_known)}${pooledText("questioned", e.pooled_questioned)}`;
    }
    case "content_viewed": {
      const where = e.file_id ? ` in ${e.file_id}` : "";
      const n = e.n_shown ?? 0;
      if (e.derivative_kind === "redacted") return `Viewed a redacted copy of an item${where}`;
      if (e.kind === "account_messages") return `Viewed ${plural(n, "message")} of one account${where}`;
      if (e.kind === "chat_messages") return `Viewed ${plural(n, "message")} of the whole chat${where}`;
      if (e.kind === "artifact_locations") return `Viewed ${plural(n, "location point")} on the map${where}`;
      if (e.kind === "evidence_message")
        return `Opened one message from the evidence list${where}${e.row_index != null ? `, row ${e.row_index}` : ""}`;
      if (e.kind === "search_context") return `Opened the matches of a search in context${where}`;
      if (e.kind === "artifact_record") return `Opened a record${where}`;
      if (e.kind === "artifact_audio") return `Played the original recording${where}`;
      if (e.kind === "artifact_audio_overview") return `Viewed a waveform overview of a recording${where}`;
      if (e.kind === "artifact_cdr") return `Viewed ${plural(n, "carrier call record")} (numbers, times, cells)${where}`;
      if (e.kind === "number_links") return `Viewed ${plural(n, "number-to-alias link")} (numbers and account names)`;
      if (e.kind === "artifact_identifiers") return `Viewed ${plural(n, "parsed identifier")} (phone numbers, device ids)${where}`;
      if (e.kind === "artifact_image") return e.derivative_kind === "preview" ? `Viewed the preview of an image${where}` : `Viewed an image${where}`;
      const reasons = (e.reasons ?? []).map((r) => REMOVED_REASON[r] ?? r);
      return `Viewed ${plural(n, "removed example")}${reasons.length ? ` (${list(reasons)})` : ""}${where}`;
    }
    case "accounts_linked":
    case "accounts_unlinked": {
      const how = e.link_source === "suggestion" ? " from a name suggestion" : "";
      const where = e.a_file_id && e.b_file_id ? ` (in ${e.a_file_id} and ${e.b_file_id})` : "";
      // The basis code only: the examiner's note is kept with the case, not in the trail.
      const basis = e.link_basis ? `Basis: ${BASIS_TEXT[e.link_basis]}` : "Basis not recorded";
      return e.event === "accounts_linked"
        ? `You linked two accounts as one person${how}${where}. ${basis}`
        : `You unlinked two accounts${where}`;
    }
    // F10: the tag text stays with the case; the trail holds it as SHA-256 only.
    case "file_tagged":
      return `You added a tag to ${e.file_id ?? "a file"}`;
    case "file_untagged":
      return `You removed a tag from ${e.file_id ?? "a file"}`;
    case "report_exported":
      return `Printable report opened${job(e)}`;
    case "comparison_deleted":
      return `Comparison report deleted${job(e)}`;
    case "comparison_specified":
      return `Comparison specified (${e.questioned_file_id ?? "?"} against ${e.known_file_id ?? "?"}${e.spec_id ? `, spec ${e.spec_id.slice(0, 8)}` : ""})${e.screening_id ? ", from an exploratory Cross-compare screen" : ""}`;
    case "case_exported":
      if (e.derivative_kind === "redacted")
        return `Exported an approved redacted copy${e.file_id ? ` of an item in ${e.file_id}` : ""}${e.export_sha256 ? ` (document ${e.export_sha256.slice(0, 12)})` : ""}`;
      if (e.export_kind === "number_links")
        return `Exported ${plural(e.n_items ?? 0, "confirmed number-to-alias link")}, no message text${e.export_sha256 ? ` (document ${e.export_sha256.slice(0, 12)})` : ""}`;
      if (e.export_kind === "entities")
        return `Exported ${plural(e.n_items ?? 0, "mention")}, ${e.contains_message_text ? "with their values (message text)" : "no values"}${e.export_sha256 ? ` (document ${e.export_sha256.slice(0, 12)})` : ""}`;
      return `Exported ${plural(e.n_items ?? 0, "selected result")}, no message text${e.export_sha256 ? ` (document ${e.export_sha256.slice(0, 12)})` : ""}`;
    // ER07 review sessions: stage numbers shown from 1.
    case "review_session_started":
      return `Review session started with ${plural(e.n_stages ?? 0, "stage")} declared${e.declaration_sha256 ? ` (plan ${e.declaration_sha256.slice(0, 12)})` : ""}`;
    case "review_stage_released":
      return `Review stage ${(e.stage_index ?? 0) + 1} released: exhibits ${e.released_file_ids?.length ? e.released_file_ids.join(", ") : "none"}${e.released_context?.length ? `, ${plural(e.released_context.length, "context item")}` : ""}`;
    case "review_decision_recorded":
      return `Decision recorded on review stage ${(e.stage_index ?? 0) + 1} (${plural(e.statement_length ?? 0, "character")}${e.access_sha256 ? `, access record ${e.access_sha256.slice(0, 12)}` : ""})`;
    case "review_session_ended":
      return e.end_reason === "completed" ? "Review session completed" : `Review session ended early at stage ${(e.stage_index ?? 0) + 1}`;
    case "exhibit_package_created":
      return `Exhibit package of ${plural(e.n_items ?? 0, "item")}${e.n_originals ? `, ${plural(e.n_originals, "original")}` : ""}${
        e.n_previews ? `, ${plural(e.n_previews, "preview")}` : ""
      }${e.n_redacted ? `, ${e.n_redacted} redacted ${e.n_redacted === 1 ? "copy" : "copies"}` : ""}, ${e.contains_message_text ? "holds message text in its originals" : "no message text"}${e.export_sha256 ? ` (manifest ${e.export_sha256.slice(0, 12)})` : ""}`;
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
export function comparisonSetup(
  c: CaseResponse,
  rules: WsRules,
  jobId: string | null,
  /** The latest comparison's `comparison_started` event: which linked accounts it pooled. */
  started?: CaseEvent | null,
) {
  // F6b: exhibits and basis codes of the linked accounts pooled into each side of that job.
  const pool = (refs: PooledRefs) =>
    refs?.length ? refs.map((r) => ({ file_id: r.file_id ?? null, link_basis: r.link_basis ?? null })) : null;
  return {
    kind: SETUP_KIND,
    version: 1,
    exported_at: new Date().toISOString(),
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
    pooled: {
      known: pool(started?.pooled_known),
      questioned: pool(started?.pooled_questioned),
      note: "Linked accounts pooled into a side by the examiner (their assumption that the accounts are one person; not established by Ryuzaki). null = that side used one account.",
    },
  };
}
