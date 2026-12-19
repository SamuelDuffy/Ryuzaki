// ER04: the case's competing hypothesis matrices (examiner assertions, never computed).
// Saves carry the revision the examiner edited; a stale one is refused (409 hypotheses_conflict).
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type HypothesisMatrix = S["HypothesisMatrix"];
export type HypothesisMatrixIn = S["HypothesisMatrixIn"];
export type HypothesisMatrixOut = S["HypothesisMatrixOut"];
export type HypothesisSourceStatus = S["HypothesisSourceStatus"];
export type Observation = S["Observation"];
export type MissingTest = S["MissingTest"];
export type Expectation = S["HypothesisExpectation"]["expectation"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/hypotheses${rest}`;

export const hypothesesApi = {
  list(caseId: string): Promise<S["HypothesisMatricesResponse"]> {
    return request("GET", path(caseId));
  },
  create(caseId: string, body: HypothesisMatrixIn): Promise<HypothesisMatrixOut> {
    return request("POST", path(caseId), body);
  },
  save(caseId: string, matrixId: string, baseRevision: number, matrix: HypothesisMatrixIn): Promise<HypothesisMatrixOut> {
    return request("PUT", path(caseId, `/${matrixId}`), { base_revision: baseRevision, matrix });
  },
  remove(caseId: string, matrixId: string, baseRevision: number): Promise<void> {
    return request("DELETE", path(caseId, `/${matrixId}?base_revision=${baseRevision}`));
  },
};

/** A matrix's editable entries, every list present. */
export type HypothesisDraft = Required<HypothesisMatrixIn>;

/** The editable part of a kept matrix (what a save sends back). */
export function entriesOf(m: HypothesisMatrix): HypothesisDraft {
  return {
    question: m.question,
    hypotheses: m.hypotheses,
    observations: m.observations,
    tests: m.tests,
    uncertainties: m.uncertainties,
  };
}
