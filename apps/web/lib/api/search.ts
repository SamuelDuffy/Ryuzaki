// RP04: indexed case search and the derivative store. Searches are POST only: the query travels
// in the request body, never in a URL. Results are spans (offsets, word polygons), never text;
// a hit's text comes only from the audited context route. The query text is held in the search
// bar's memory and in case storage (stored runs and saved queries), never in the URL or browser
// storage.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type SearchResponse = S["SearchResponse"];
export type SearchRun = S["SearchRun"];
export type SearchHit = S["SearchHit"];
export type SearchFacets = S["SearchFacets"];
export type SearchScope = S["SearchScope"];
export type SearchFilters = S["SearchFilters"];
export type SearchContext = S["SearchContext"];
export type SavedQuery = S["SavedQuery"];
export type DerivativeRecord = S["DerivativeRecord"];
export type RowHits = S["RowHits"];
export type ArtifactSearchInfo = S["ArtifactSearchInfo"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const searchApi = {
  run(caseId: string, body: { query: string; scope: SearchScope; filters?: SearchFilters }): Promise<SearchResponse> {
    return request("POST", path(caseId, "/search"), body);
  },
  stored(caseId: string, searchId: string): Promise<SearchRun> {
    return request("GET", path(caseId, `/search/runs/${encodeURIComponent(searchId)}`));
  },
  rerun(caseId: string, searchId: string, scope?: SearchScope, filters?: SearchFilters): Promise<SearchResponse> {
    return request("POST", path(caseId, `/search/runs/${encodeURIComponent(searchId)}/rerun`), { scope, filters });
  },
  /** A hit's units with their spans: recorded as viewed (search_context) before it answers. */
  context(caseId: string, searchId: string, artifactId: string): Promise<SearchContext> {
    return request("POST", path(caseId, "/search/context"), { search_id: searchId, artifact_id: artifactId });
  },
  save(caseId: string, searchId: string): Promise<SavedQuery> {
    return request("POST", path(caseId, "/search/saved"), { search_id: searchId });
  },
  saved(caseId: string): Promise<{ saved: SavedQuery[] }> {
    return request("GET", path(caseId, "/search/saved"));
  },
  savedOne(caseId: string, savedId: string): Promise<SavedQuery> {
    return request("GET", path(caseId, `/search/saved/${encodeURIComponent(savedId)}`));
  },
  revoke(caseId: string, derivativeId: string): Promise<DerivativeRecord> {
    return request("POST", path(caseId, `/artifacts/derivatives/${encodeURIComponent(derivativeId)}/revoke`));
  },
};

/** The plain-words meaning of a refusal reason (the API sends a code and a position only). */
export const REFUSAL: Record<string, string> = {
  empty_query: "the query is empty",
  query_too_long: "the query is longer than 500 characters",
  unterminated_phrase: "a phrase has no closing quote",
  unbalanced_parenthesis: "the parentheses don’t match",
  expected_term: "a term is missing",
  too_deep: "parentheses nest more than 4 deep",
  too_many_terms: "more than 32 terms",
  phrase_too_long: "a phrase has more than 12 words",
  only_negative: "a group has only NOT terms",
  unknown_field: "no such field in this case",
  empty_term: "a term has no letters or digits",
  empty_phrase: "a phrase is empty",
  wildcard_needs_tilde: "wildcards need a ~ pattern (~word*)",
  regex_not_supported: "regular expressions are not supported",
  glob_empty: "the pattern is empty",
  glob_too_long: "the pattern is longer than 64 characters",
  glob_too_many_wildcards: "a pattern has more than 4 wildcards",
  glob_too_short: "a pattern needs 3 letters in a row",
  glob_invalid_character: "a pattern may hold letters, digits, * and ? only",
};

/** Match-source names for labels. */
export function sourceName(matchSource: string): string {
  if (matchSource === "original:text") return "Message text";
  if (matchSource === "derivative:text_ocr") return "OCR text (derivative)";
  if (matchSource === "derivative:text_transcript") return "Speech transcript (machine, derivative)";
  if (matchSource === "derivative:text_translation") return "Translation of speech (machine, derivative)";
  if (matchSource.startsWith("original:field:")) return `Field ${matchSource.slice("original:field:".length)}`;
  return matchSource;
}
