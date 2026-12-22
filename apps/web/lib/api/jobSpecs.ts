// Gap 9: approved job specs (submitted and run by the local CLI, approved here) and the lab
// throughput summary. Role labels are recorded, not authenticated (single-user tool).
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type JobSpecs = S["JobSpecsResponse"];
export type JobSpecRow = S["JobSpecRow"];
export type JobSpecOut = S["JobSpecOut"];
export type Throughput = S["ThroughputResponse"];
export type StageLatency = S["StageLatency"];
export type FailureCount = S["FailureCount"];
export type CountRow = S["CountRow"];
export type ReviewQueueMetric = S["ReviewQueueMetric"];
export type Provenance = S["Provenance"];

export const jobSpecsApi = {
  list: (): Promise<JobSpecs> => request("GET", "/v1/lab/job-specs"),
  approve: (caseId: string, specId: string, scopeDigest: string): Promise<JobSpecOut> =>
    request(
      "POST",
      `/v1/cases/${encodeURIComponent(caseId)}/lab/job-specs/${encodeURIComponent(specId)}/approve`,
      { scope_digest: scopeDigest, actor_role: "lab_manager" },
    ),
  throughput: (): Promise<Throughput> => request("GET", "/v1/lab/throughput"),
};
