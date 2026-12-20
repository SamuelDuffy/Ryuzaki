// Case findings: the investigator's statements with their supporting source refs, rationale and
// uncertainty (examiner assertions, never computed). Saves carry the revision the investigator
// edited; a stale one is refused (409 finding_conflict). The report is canonical JSON, recorded
// in the case history; the case's retention policy may ask for an acknowledgement first.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseFinding = S["CaseFinding"];
export type CaseFindingIn = S["CaseFindingIn"];
export type CaseFindingOut = S["CaseFindingOut"];
export type FindingsReportResponse = S["FindingsReportResponse"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/findings${rest}`;

export const findingsApi = {
  list(caseId: string): Promise<S["CaseFindingsResponse"]> {
    return request("GET", path(caseId));
  },
  create(caseId: string, body: CaseFindingIn): Promise<CaseFindingOut> {
    return request("POST", path(caseId), body);
  },
  save(caseId: string, findingId: string, baseRevision: number, finding: CaseFindingIn): Promise<CaseFindingOut> {
    return request("PUT", path(caseId, `/${findingId}`), { base_revision: baseRevision, finding });
  },
  remove(caseId: string, findingId: string, baseRevision: number): Promise<void> {
    return request("DELETE", path(caseId, `/${findingId}?base_revision=${baseRevision}`));
  },
  /** The selected findings as the API's canonical JSON bytes (a blob, so the saved file matches
   *  `document_sha256`). */
  report(caseId: string, findingIds: string[], retentionAck = false): Promise<Blob> {
    return request("POST", path(caseId, `/report${retentionAck ? "?retention_ack=true" : ""}`), { finding_ids: findingIds }, true);
  },
};

/** The editable part of a kept finding (what a save sends back). */
export function entriesOf(f: CaseFinding): CaseFindingIn {
  return {
    statement: f.statement,
    rationale: f.rationale,
    uncertainty: f.uncertainty,
    open_questions: f.open_questions ?? "",
    refs: f.refs,
    from_lead_review: f.from_lead_review ?? null,
  };
}
