// XCASE-PHONE: parsed phone numbers and device ids (parser ident-v1). The values are shown only
// on request (the API records the view); record exhibits need the examiner's identifier-column
// declaration first.
import type { ArtifactRef } from "./artifacts";
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type ArtifactIdentifiersResponse = S["ArtifactIdentifiersResponse"];
export type ParsedIdentifier = S["ParsedIdentifier"];
export type IdentifierColumnsDeclaration = S["IdentifierColumnsDeclaration"];
export type IdentifierColumnsState = S["IdentifierColumnsState"];
export type IdentifierColumnKind = S["IdentifierColumn"]["kind"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const identifiersApi = {
  parsed(caseId: string, ref: ArtifactRef): Promise<ArtifactIdentifiersResponse> {
    return request("POST", path(caseId, "/identifiers"), { ref });
  },
  columns(caseId: string, fileId: string): Promise<IdentifierColumnsState> {
    return request("GET", path(caseId, `/exhibits/${encodeURIComponent(fileId)}/identifier-columns`));
  },
  declare(caseId: string, fileId: string, decl: IdentifierColumnsDeclaration): Promise<IdentifierColumnsState> {
    return request("PUT", path(caseId, `/exhibits/${encodeURIComponent(fileId)}/identifier-columns`), decl);
  },
  clear(caseId: string, fileId: string): Promise<void> {
    return request("DELETE", path(caseId, `/exhibits/${encodeURIComponent(fileId)}/identifier-columns`));
  },
};
