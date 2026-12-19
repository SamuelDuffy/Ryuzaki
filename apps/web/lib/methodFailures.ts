// ER05: client for the method-failure corpus routes (/v1/research/failures). Types come from the
// generated OpenAPI schema; nothing here computes a number.
import { apiBaseUrl } from "./api/client";
import type { components } from "./api/schema";

export type FailureSearchResponse = components["schemas"]["FailureSearchResponse"];
export type FailureSearchResult = components["schemas"]["FailureSearchResult"];
export type FailureCorpusInfo = components["schemas"]["FailureCorpusInfo"];

export const INDEPENDENCE_TEXT: Record<string, string> = {
  original_study: "Original study",
  independent_replication: "Independent replication",
  reused_data: "Reuses the original data",
  same_investigators: "Same investigators as the original",
  reused_data_and_investigators: "Reuses the original data and investigators",
  unknown: "Independence not stated",
};

async function getJson<T>(path: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${apiBaseUrl()}${path}`);
  } catch {
    throw new Error(`Could not reach the API at ${apiBaseUrl()}.`);
  }
  if (!res.ok) throw new Error(`The API answered ${res.status}.`);
  return (await res.json()) as T;
}

export interface FailureQuery {
  q: string;
  method: string;
  conditions: Record<string, string>; // factor -> value ("" = not filtered)
  independence: string[];
}

export const failures = {
  corpus: () => getJson<FailureCorpusInfo>("/v1/research/failures/corpus"),
  record: (id: string) => getJson<FailureSearchResult>(`/v1/research/failures/records/${encodeURIComponent(id)}`),
  search: (f: FailureQuery) => {
    const p = new URLSearchParams();
    if (f.q.trim()) p.set("q", f.q.trim());
    if (f.method.trim()) p.set("method", f.method.trim());
    for (const [k, v] of Object.entries(f.conditions)) if (v) p.append("condition", `${k}:${v}`);
    for (const i of f.independence) p.append("independence", i);
    return getJson<FailureSearchResponse>(`/v1/research/failures/search?${p.toString()}`);
  },
};
