// ER09: the case's evidence dependency graph (sources, derivatives, duplicates, shared inputs) and
// the examiner's declared derived-from links. Metadata only: labels, refs, digests and counts.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseDependencies = S["CaseDependenciesResponse"];
export type DependencyPayload = S["DependencyPayload"];
export type DependencyNode = S["DependencyNode"];
export type DependencyRelation = S["DependencyRelation"];
export type DependencyDeclaration = S["DependencyDeclaration"];
export type DependencyDeclarationRequest = S["DependencyDeclarationRequest"];
export type DerivedKind = DependencyDeclarationRequest["derived_kind"];
export type DeclarationBasis = DependencyDeclarationRequest["basis"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const dependenciesApi = {
  get(caseId: string): Promise<CaseDependencies> {
    return request("GET", path(caseId, "/dependencies"));
  },
  declare(caseId: string, body: DependencyDeclarationRequest): Promise<DependencyDeclaration> {
    return request("POST", path(caseId, "/dependencies/declarations"), body);
  },
  withdraw(caseId: string, declarationId: string): Promise<void> {
    return request("DELETE", path(caseId, `/dependencies/declarations/${encodeURIComponent(declarationId)}`));
  },
};
