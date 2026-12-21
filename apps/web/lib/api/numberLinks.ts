// Gap 11: reviewed number-to-alias links (number-link-v1). A proposal cites CDR rows and names one
// account of one message exhibit; it is not an assertion until the examiner confirms it. Revoking
// keeps both identities and the history, drops the link from exports and correlation, and marks
// earlier exports that held it invalidated. The API records the viewing before it answers.
import type { ArtifactRef } from "./artifacts";
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type NumberLink = S["NumberLink"];
export type NumberLinksResponse = S["NumberLinksResponse"];
export type NumberLinkExport = S["NumberLinkExport"];
export type NumberLinkExportResponse = S["NumberLinkExportResponse"];
export type NumberLinkRationale = S["NumberLinkRationale"];
export type RevokeReason = NonNullable<S["NumberLinkDecideRequest"]["reason"]>;
export type ProposeBody = {
  alias: { file_id: string; account: string };
  sources: ArtifactRef[];
  number: string;
  scope: { valid_from?: string | null; valid_to?: string | null };
  rationale: { basis: NumberLinkRationale["basis"]; confidence: NumberLinkRationale["confidence"]; note?: string | null };
};

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const numberLinksApi = {
  list(caseId: string): Promise<NumberLinksResponse> {
    return request("GET", path(caseId, "/number-links"));
  },
  propose(caseId: string, body: ProposeBody): Promise<NumberLink> {
    return request("POST", path(caseId, "/number-links"), body);
  },
  decide(caseId: string, linkId: string, body: { op: "confirm" | "reject" | "revoke"; reason?: RevokeReason; note?: string | null }): Promise<NumberLink> {
    return request("POST", path(caseId, `/number-links/${linkId}/decisions`), body);
  },
  exportDoc(caseId: string, linkIds: string[] = []): Promise<NumberLinkExportResponse> {
    return request("POST", path(caseId, "/number-links/export"), { link_ids: linkIds });
  },
};
