// AI-1: scoped investigation jobs (POST/GET /v1/cases/{id}/investigations). A job is pinned to
// the case snapshot and an exhibit set; its agent reads through read-only tools and writes lead
// drafts only. Every lead is a draft, not verified.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type InvestigationOut = S["InvestigationOut"];
export type InvestigationsResponse = S["InvestigationsResponse"];
export type InvestigationCreateRequest = S["InvestigationCreateRequest"];
export type AgentKind = InvestigationCreateRequest["agent_kind"] & string;
/** The local model agent as the service's Settings configure it, and what a job would pin. */
export type ModelAgentAvailability = S["ModelAgentAvailability"];
export type InvestigationLeadsResponse = S["InvestigationLeadsResponse"];
/** v1 (`investigation-v1`) or v2 (`investigation-lead-v2`: typed claim, observed detail, offset). */
export type LeadDraft = S["LeadDraft"] | S["LeadDraftV2"];
/** A lead without its interpretation (ids, status, claim kind, cited count, review state). */
export type LeadSummary = S["LeadSummary"];
export type LeadSummariesResponse = S["LeadSummariesResponse"];
/** Evidence-first notes review: the frozen evidence pass, the notes authorization and the
 *  reconciliation. Ids, refs, states and digests only: never note text or a lead's prose. */
export type NotesReview = S["InvestigationNotesReviewOut"];
export type NotesAuthorizationIn = S["NotesAuthorizationIn"];
export type NoteSource = S["NotesAuthorizationIn"]["sources"][number];
export type ReconciliationRow = S["ReconciliationRow"];
export type PriorRecordRef = S["PriorRecordRef"];

const path = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}/investigations`;

export const investigationsApi = {
  list(caseId: string): Promise<InvestigationsResponse> {
    return request("GET", path(caseId));
  },
  create(caseId: string, body: InvestigationCreateRequest): Promise<InvestigationOut> {
    return request("POST", path(caseId), body);
  },
  run(caseId: string, jobId: string): Promise<InvestigationOut> {
    return request("POST", `${path(caseId)}/${encodeURIComponent(jobId)}/run`);
  },
  /** @deprecated Returns every draft's prose to the browser. Use `leadSummaries`. Kept for one release. */
  leads(caseId: string, jobId: string): Promise<InvestigationLeadsResponse> {
    return request("GET", `${path(caseId)}/${encodeURIComponent(jobId)}/leads`);
  },
  /** The job's leads with no interpretation (originals first outside the review pane). */
  leadSummaries(caseId: string, jobId: string): Promise<LeadSummariesResponse> {
    return request("GET", `${path(caseId)}/${encodeURIComponent(jobId)}/lead-summaries`);
  },
  notesReview(caseId: string, jobId: string): Promise<NotesReview> {
    return request("GET", `${path(caseId)}/${encodeURIComponent(jobId)}/notes-review`);
  },
  /** The examiner's explicit, recorded permission for the second pass to read notes. */
  authorizeNotes(caseId: string, jobId: string, body: NotesAuthorizationIn): Promise<NotesReview> {
    return request("PUT", `${path(caseId)}/${encodeURIComponent(jobId)}/notes-authorization`, body);
  },
  /** Run the second pass once: compare the frozen evidence pass with the authorized notes. */
  reconcile(caseId: string, jobId: string): Promise<NotesReview> {
    return request("POST", `${path(caseId)}/${encodeURIComponent(jobId)}/reconcile`);
  },
};
