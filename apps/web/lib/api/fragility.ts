// ER03: evidence fragility runs (POST/GET /v1/cases/{id}/fragility). A run re-runs one
// supported analysis under perturbations declared before it starts; it is descriptive.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type FragilityRun = S["FragilityRun"];
export type FragilityRunOut = S["FragilityRunOut"];
export type FragilityRunsResponse = S["FragilityRunsResponse"];
export type FragilityRunRequest = S["FragilityRunRequest"];
export type AnalysisOutcome = S["AnalysisOutcome"];
export type PerturbationOutcome = S["PerturbationOutcome"];
export type Perturbation = PerturbationOutcome["perturbation"];

const path = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}/fragility`;

export const fragilityApi = {
  list(caseId: string): Promise<FragilityRunsResponse> {
    return request("GET", path(caseId));
  },
  run(caseId: string, body: FragilityRunRequest): Promise<FragilityRunOut> {
    return request("POST", path(caseId), body);
  },
};
