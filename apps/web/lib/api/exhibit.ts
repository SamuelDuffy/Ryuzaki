// RP09: the exhibit builder (POST /exhibit-packages/plan, POST /exhibit-packages). The plan is
// metadata only; the package comes back as a verified, recorded ZIP (base64) with its hashes.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type ExhibitSelection = S["ExhibitSelectionIn"];
export type ExhibitPlan = S["ExhibitPlan"];
export type ExhibitPlanItem = S["ExhibitPlanItem"];
export type ExhibitPackageRequest = S["ExhibitPackageRequest"];
export type ExhibitPackageResponse = S["ExhibitPackageResponse"];
export type ExhibitInclude = NonNullable<ExhibitPackageRequest["include"]>[number];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}/exhibit-packages${rest}`;

export const exhibitApi = {
  plan(caseId: string, body: ExhibitSelection): Promise<ExhibitPlan> {
    return request("POST", path(caseId, "/plan"), body);
  },
  create(caseId: string, body: ExhibitPackageRequest, retentionAck = false): Promise<ExhibitPackageResponse> {
    return request("POST", path(caseId, retentionAck ? "?retention_ack=true" : ""), body);
  },
};

/** The package's ZIP bytes, decoded from the response. */
export function packageBlob(res: ExhibitPackageResponse): Blob {
  const raw = atob(res.package_base64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return new Blob([bytes], { type: "application/zip" });
}
