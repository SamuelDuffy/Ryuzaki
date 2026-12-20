// ER08 (experimental, descriptive only): matched conversation windows for one dyad, and the
// read-only research view of Codex's pilot results. Refs, ids and flags in the query only.
import { request } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type CaseAccommodationResponse = Schemas["CaseAccommodationResponse"];
export type CaseAccommodationDyadResponse =
  Schemas["CaseAccommodationDyadResponse"];
export type AccommodationResearchResponse =
  Schemas["AccommodationResearchResponse"];
export type DyadSummary = Schemas["DyadSummary"];

function caseGet<T>(
  caseId: string,
  path: string,
  params: Record<string, string | string[] | boolean | undefined>,
): Promise<T> {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === "" || v === false) continue;
    if (Array.isArray(v)) for (const x of v) p.append(k, x);
    else p.set(k, String(v));
  }
  const qs = p.toString();
  return request(
    "GET",
    `/v1/cases/${encodeURIComponent(caseId)}/${path}${qs ? `?${qs}` : ""}`,
  );
}

export const accommodationApi = {
  dyads(
    caseId: string,
    q: { fileIds: string[]; includeAssumed: boolean; snapshotId?: string },
  ): Promise<CaseAccommodationResponse> {
    return caseGet(caseId, "accommodation", {
      file_id: q.fileIds,
      include_assumed: q.includeAssumed,
      snapshot_id: q.snapshotId,
    });
  },
  dyad(
    caseId: string,
    q: {
      snapshotId: string;
      focal: string;
      partner: string;
      fileIds: string[];
      includeAssumed: boolean;
      language?: string;
    },
  ): Promise<CaseAccommodationDyadResponse> {
    return caseGet(caseId, "accommodation/dyad", {
      snapshot_id: q.snapshotId,
      focal_account_ref: q.focal,
      partner_account_ref: q.partner,
      file_id: q.fileIds,
      include_assumed: q.includeAssumed,
      language: q.language,
    });
  },
  research(): Promise<AccommodationResearchResponse> {
    return request("GET", "/v1/research/accommodation");
  },
};
