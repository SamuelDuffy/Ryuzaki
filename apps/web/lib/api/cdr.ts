// Gap 5: carrier CDR exports read with a documented profile (normalizer cdr-v1). A CDR exhibit is
// added through POST /exhibits (reader carrier_cdr_csv + declaration); the events route returns
// every row, normalized or excluded with its reasons and source row, reconciled across uploads.
// The API records the viewing (one event per exhibit) before it answers.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CdrProfile = S["CdrProfile"];
export type CdrEventsResponse = S["CdrEventsResponse"];
export type CdrEventRow = S["CdrEventRow"];
export type CdrConnection = S["CdrConnection"];
export type CdrOverlap = S["CdrOverlap"];
export type CdrExhibitSummary = S["CdrExhibitSummary"];
export type CdrDeclaration = { profile: CdrProfile["name"]; time_zone?: string | null };

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const cdrApi = {
  profiles(caseId: string): Promise<S["CdrProfilesResponse"]> {
    return request("GET", path(caseId, "/cdr/profiles"));
  },
  events(caseId: string, body: { file_ids?: string[]; snapshot_id?: string | null }): Promise<CdrEventsResponse> {
    return request("POST", path(caseId, "/cdr/events"), body);
  },
  add(caseId: string, file: File, decl: CdrDeclaration): Promise<S["ManifestExhibit"]> {
    const form = new FormData();
    form.append("file", file);
    form.append("reader", "carrier_cdr_csv");
    form.append("declaration", JSON.stringify(decl));
    return request("POST", path(caseId, "/exhibits"), form);
  },
};
