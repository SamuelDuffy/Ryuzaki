// Gap 10 (experimental): tower and BSSID keys of record exhibits looked up in the one offline
// reference installed on this computer. A reference area is where the REFERENCE places a tower
// or access point, within its stated precision; never a device position. Nothing is fetched
// online: every call goes to the local API.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type ReferenceStatus = S["ReferenceStatus"];
export type ReferenceProvenance = S["ReferenceProvenance"];
export type ReferenceRecord = S["ReferenceRecord"];
export type ReferenceRecordReplay = S["ReferenceRecordReplay"];
export type RadioLookupRequest = S["RadioLookupRequest"];
export type CaseRadioLookup = S["CaseRadioLookupResponse"];
export type LookupRow = S["LookupRow"];
export type LookupDeclaration = S["LookupDeclaration"];

export const radioReferenceApi = {
  status(): Promise<ReferenceStatus> {
    return request("GET", "/v1/radio-reference");
  },
  replay(line: number, p: Pick<ReferenceProvenance, "revision" | "data_sha256">): Promise<ReferenceRecordReplay> {
    const q = new URLSearchParams({ revision: p.revision, data_sha256: p.data_sha256 });
    return request("GET", `/v1/radio-reference/records/${line}?${q.toString()}`);
  },
  lookup(caseId: string, body: RadioLookupRequest): Promise<CaseRadioLookup> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/radio-reference/lookup`, body);
  },
};
