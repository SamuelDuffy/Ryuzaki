// ER01 precedent explorer: published decisions from a local corpus (research and citation only).
// Search is a POST so the query never appears in a URL or an access log.
import { apiBaseUrl } from "./api/client";
import type { components } from "./api/schema";

export type PrecedentCollection = components["schemas"]["PrecedentCollectionResponse"];
export type PrecedentSearch = components["schemas"]["PrecedentSearchResponse"];
export type PrecedentDecision = components["schemas"]["PrecedentDecisionResponse"];
export type PrecedentQuery = {
  query: string;
  jurisdiction?: string;
  decided_from?: string;
  decided_to?: string;
};

export class PrecedentError extends Error {}

async function call<T>(path: string, body?: object): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${apiBaseUrl()}/v1/research/precedents${path}`, {
      method: body ? "POST" : "GET",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new PrecedentError(`Could not reach the API at ${apiBaseUrl()}.`);
  }
  if (res.status === 404) {
    const e = (await res.json().catch(() => null)) as { code?: string } | null;
    throw new PrecedentError(
      e?.code === "precedents_unavailable"
        ? "No precedent corpus is available on this computer."
        : "That decision is not in the collection.",
    );
  }
  if (res.status === 400) {
    const e = (await res.json().catch(() => null)) as { message?: string } | null;
    throw new PrecedentError(e?.message ?? "That search is not valid.");
  }
  if (!res.ok) throw new PrecedentError(`The API answered ${res.status}.`);
  return (await res.json()) as T;
}

export const precedents = {
  collection: () => call<PrecedentCollection>("/collection"),
  search: (q: PrecedentQuery) => call<PrecedentSearch>("/search", q),
  decision: (id: string) => call<PrecedentDecision>(`/decisions/${encodeURIComponent(id)}`),
};

export const EXCLUSION_LABELS: Record<string, string> = {
  redistribution_not_permitted: "Redistribution not permitted",
  redistribution_unknown: "Redistribution terms unknown",
  incompatible_license: "Licence not compatible",
  file_missing: "Decision file missing",
  hash_mismatch: "File does not match its recorded hash",
  file_invalid: "Decision file invalid",
};

/** Split a snippet at the API's match markers (U+27E6 / U+27E7) into plain and matched parts. */
export function splitSnippet(s: string): { text: string; hit: boolean }[] {
  return s
    .split(/(⟦[^⟧]*⟧)/)
    .filter(Boolean)
    .map((t) => (t.startsWith("⟦") ? { text: t.slice(1, -1), hit: true } : { text: t, hit: false }));
}
