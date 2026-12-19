// BT04 (experimental): lengths on one calibrated scene plane of an image
// (POST /v1/cases/{id}/measure/plane). Points are the examiner's, in original pixels.
import { request } from "./client";
import type { ArtifactRef } from "./artifacts";
import type { components } from "./schema";

type S = components["schemas"];
export type PlaneMeasureDeclaration = S["PlaneMeasureDeclaration"];
export type PlaneMeasureResponse = S["CasePlaneMeasureResponse"];
export type PlaneMeasurePayload = S["PlaneMeasurePayload"];
export type LengthUnit = PlaneMeasureDeclaration["unit"];
export type PlaneMembership = S["MeasurementDeclaration"]["membership"];

export const measureApi = {
  plane(caseId: string, image: ArtifactRef, declaration: PlaneMeasureDeclaration): Promise<PlaneMeasureResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/measure/plane`, { image, declaration });
  },
};
