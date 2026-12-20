// AI-1: scoped investigation jobs (POST/GET /v1/cases/{id}/investigations). A job is pinned to
// the case snapshot and an exhibit set; its agent reads through read-only tools and writes lead
// drafts only. Every lead is a draft, not verified.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type InvestigationOut = S["InvestigationOut"];
export type InvestigationsResponse = S["InvestigationsResponse"];
export type InvestigationCreateRequest = S["InvestigationCreateRequest"];
export type InvestigationLeadsResponse = S["InvestigationLeadsResponse"];
/** v1 (`investigation-v1`) or v2 (`investigation-lead-v2`: typed claim, observed detail, offset). */
export type LeadDraft = S["LeadDraft"] | S["LeadDraftV2"];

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
  leads(caseId: string, jobId: string): Promise<InvestigationLeadsResponse> {
    return request("GET", `${path(caseId)}/${encodeURIComponent(jobId)}/leads`);
  },
};
