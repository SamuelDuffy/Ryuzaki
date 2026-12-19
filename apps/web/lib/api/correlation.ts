// XCASE: cross-case correlation. A case opts in to a named pool (case settings); a query for one
// artifact returns where its identifiers recur in the other pool cases. Identifiers and refs
// only, never message text. Every query is audited in both cases by the API.
import type { ArtifactRef } from "./artifacts";
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CorrelationPoolState = S["CorrelationPoolState"];
export type CorrelationResponse = S["CorrelationResponse"];
export type IdentifierCorrelation = S["IdentifierCorrelation"];
export type CorrelationHit = S["CorrelationHit"];
export type CorrelationIdentifier = S["CorrelationIdentifier"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const correlationApi = {
  pool(caseId: string): Promise<CorrelationPoolState> {
    return request("GET", path(caseId, "/correlation-pool"));
  },
  join(caseId: string, pool: string): Promise<CorrelationPoolState> {
    return request("PUT", path(caseId, "/correlation-pool"), { pool });
  },
  leave(caseId: string): Promise<void> {
    return request("DELETE", path(caseId, "/correlation-pool"));
  },
  correlate(caseId: string, ref: ArtifactRef): Promise<CorrelationResponse> {
    return request("POST", path(caseId, "/correlations"), { ref });
  },
};
