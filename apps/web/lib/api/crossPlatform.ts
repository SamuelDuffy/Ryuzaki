// Phase 10: cross-platform eligibility. Ordered specifications (known side, questioned side, each
// with its platform), their eligibility diagnostics and the enrollment record. EXPERIMENTAL; no
// score, likelihood ratio or answer exists in any of these shapes. Refs, codes and counts only.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CrossPlatformOverview = S["CrossPlatformOverview"];
export type CrossPlatformSpec = S["CrossPlatformSpec"];
export type CrossPlatformSpecRequest = S["CrossPlatformSpecRequest"];
export type SpecSide = S["SpecSide"];
export type Platform = SpecSide["platform"];
export type WritingRegister = SpecSide["writing_register"];
export type CrossPlatformEligibility = S["CrossPlatformEligibilityResponse"];
export type EligibilityDiagnostic = S["EligibilityDiagnostic"];
export type EnrollmentRecord = S["EnrollmentRecord"];
export type EnrollmentSpecimen = S["EnrollmentSpecimen"];
export type EnrollmentSpecimenRequest = S["EnrollmentSpecimenRequest"];
export type EnrollmentUnit = S["EnrollmentUnit"];
export type EnrollmentCell = S["EnrollmentCell"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}/cross-platform${rest}`;

export const crossPlatformApi = {
  overview(caseId: string): Promise<CrossPlatformOverview> {
    return request("GET", path(caseId, ""));
  },
  declare(caseId: string, body: CrossPlatformSpecRequest): Promise<CrossPlatformSpec> {
    return request("POST", path(caseId, "/specs"), body);
  },
  withdraw(caseId: string, specId: string): Promise<void> {
    return request("DELETE", path(caseId, `/specs/${encodeURIComponent(specId)}`));
  },
  eligibility(caseId: string, specId: string): Promise<CrossPlatformEligibility> {
    return request("GET", path(caseId, `/specs/${encodeURIComponent(specId)}/eligibility`));
  },
  addSpecimen(caseId: string, body: EnrollmentSpecimenRequest): Promise<EnrollmentRecord> {
    return request("POST", path(caseId, "/enrollment/specimens"), body);
  },
  addUnit(caseId: string, knownSpecimenId: string, questionedSpecimenId: string): Promise<EnrollmentRecord> {
    return request("POST", path(caseId, "/enrollment/units"), { known_specimen_id: knownSpecimenId, questioned_specimen_id: questionedSpecimenId });
  },
  withdrawEntry(caseId: string, entryId: string): Promise<EnrollmentRecord> {
    return request("DELETE", path(caseId, `/enrollment/${encodeURIComponent(entryId)}`));
  },
};
