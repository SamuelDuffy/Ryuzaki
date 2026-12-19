// BT05 (experimental): the historical cell-sector record check. Results are metadata about
// record exhibits only (site and sector as written, inventory periods); never a handset
// location and never an attribution to a person.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type SectorCheckRequest = S["SectorCheckRequest"];
export type CaseSectorsResponse = S["CaseSectorsResponse"];
export type SectorCheckRow = S["SectorCheckRow"];
export type SectorInventoryRow = S["SectorInventoryRow"];

export const sectorsApi = {
  check(caseId: string, body: SectorCheckRequest): Promise<CaseSectorsResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/sectors/check`, body);
  },
};
