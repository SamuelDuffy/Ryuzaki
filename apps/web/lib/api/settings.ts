// Settings: what the running service actually uses (GET /v1/settings/effective, read-only).
import { request } from "./client";
import type { components } from "./schema";

export type EffectiveSettings = components["schemas"]["EffectiveSettings"];
export type ToolStatus = components["schemas"]["ToolOut"];
export type ModelsStatus = components["schemas"]["ModelsStatusOut"];
export type LocalModel = components["schemas"]["ModelStatusOut"];

export const settingsApi = {
  effective(): Promise<EffectiveSettings> {
    return request("GET", "/v1/settings/effective");
  },
  /** Local language models: registry, pins, install state and runtime (AI-RT). */
  models(): Promise<ModelsStatus> {
    return request("GET", "/v1/settings/models");
  },
};

/** 2,330 bytes, 1.4 MB: base-1024, one decimal above a kilobyte. */
export function bytesText(n: number): string {
  if (n < 1024) return `${n.toLocaleString("en-GB")} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}
