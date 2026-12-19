// RP08: the case's location points with their stated precision (POST /v1/cases/{id}/locations).
// The body holds the scope only; the API records the viewing (one event per exhibit) before it
// answers. Points are ordinary artifact refs (record or image), so each opens its source record.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseLocations = S["CaseLocationsResponse"];
export type LocationPoint = S["LocationPoint"];
export type LocationExhibit = S["LocationExhibit"];
export type LocationsQuery = S["CaseLocationsRequest"];

export const locationsApi = {
  read(caseId: string, q: LocationsQuery): Promise<CaseLocations> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/locations`, q);
  },
};
