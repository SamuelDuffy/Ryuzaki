// Gap 13: local Sigma and YARA rule matching. Read-only rule profiles of a case
// (GET/POST/DELETE /v1/cases/{id}/rule-profiles) and a run of one over chosen exhibits
// (GET .../rule-profiles/{profile_id}/matches). A match is an examiner-review candidate with
// byte offsets, never a finding. Ids, codes, counts and offsets only: no record values.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type RuleProfilesResponse = S["RuleProfilesResponse"];
export type RuleProfileInfo = S["RuleProfileInfo"];
export type RuleInfo = S["RuleInfo"];
export type RuleEngineStatus = S["RuleEngineStatus"];
export type RuleRunResponse = S["RuleRunResponse"];
export type RuleRunResult = S["RuleRunResult"];
export type RuleTarget = S["RuleTarget"];
export type RuleCandidate = S["RuleCandidate"];
export type MatchCitation = S["MatchCitation"];
export type RuleOutcome = S["RuleOutcome"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/rule-profiles${rest}`;

export const ruleMatchApi = {
  list(caseId: string): Promise<RuleProfilesResponse> {
    return request("GET", path(caseId));
  },
  importProfile(caseId: string, file: File): Promise<RuleProfileInfo> {
    const form = new FormData();
    form.append("file", file);
    return request("POST", path(caseId), form);
  },
  remove(caseId: string, profileId: string): Promise<void> {
    return request("DELETE", path(caseId, `/${encodeURIComponent(profileId)}`));
  },
  run(caseId: string, profileId: string, fileIds: string[], snapshotId?: string): Promise<RuleRunResponse> {
    const q = new URLSearchParams();
    fileIds.forEach((f) => q.append("file_id", f));
    if (snapshotId) q.set("snapshot_id", snapshotId);
    return request("GET", path(caseId, `/${encodeURIComponent(profileId)}/matches?${q.toString()}`));
  },
};

/** Plain words for the codes the API returns (codes stay visible in the inspector). */
export const REFUSAL_TEXT: Record<string, string> = {
  missing_id: "No rule id",
  invalid_id: "Rule id is not a UUID",
  duplicate_id: "Duplicate rule id",
  missing_title: "No title",
  invalid_status: "Unknown declared status",
  declared_unsupported: "Declared unsupported by its author",
  logsource_mismatch: "Another log source",
  invalid_detection: "Detection not understood",
  keywords: "Keyword search (not supported)",
  unknown_field: "Field not in the log schema",
  unsupported_modifier: "Modifier not supported",
  unsupported_value: "Value type not supported",
  unsupported_condition: "Condition not supported",
  unknown_selection: "Condition names a missing selection",
  too_complex: "Too complex",
  rule_too_long: "Rule too long",
  module_import: "Imports a module (not allowed)",
  include: "Includes a file (not allowed)",
  syntax_error: "Does not compile",
  rule_count: "Not exactly one rule",
};

export const TARGET_STATUS_TEXT: Record<RuleTarget["status"], string> = {
  scanned: "Scanned",
  unsupported_format: "Unsupported format",
  resource_limit: "Resource limit",
  timeout: "Timed out",
  not_read: "Not read",
  engine_error: "Engine error",
};

export const TARGET_REASON_TEXT: Record<string, string> = {
  not_utf8: "not UTF-8",
  malformed_record: "a line is not a JSON object",
  nested_value: "a value is nested",
  unknown_field: "a field outside the schema",
  missing_required_field: "EventID or UtcTime missing",
  no_records: "no records",
  target_bytes: "exhibit larger than the profile allows",
  total_bytes: "run byte budget reached",
  line_bytes: "a line is too long",
  records: "too many records",
  evaluations: "records × rules over budget",
  timeout: "engine timeout",
  source_unavailable: "bytes not in the case or changed",
  engine_error: "the engine failed",
};

export const OUTCOME_TEXT: Record<RuleOutcome["outcome"], string> = { match: "Match", no_match: "No match", not_evaluated: "Not evaluated" };
