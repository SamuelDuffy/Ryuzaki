"use client";

// The case's current search (RP04), shared by the header search bar, the sidebar facets and the
// Evidence panel: the stored run named by the URL's `s` key (GET /search/runs/{id}), read once
// per case, run id and workspace epoch. Only the run id is in the URL; the query text the run
// returns stays in memory.
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/api/client";
import { searchApi, type SearchRun, type SearchScope } from "@/lib/api/search";
import { scopeBounds, type CaseScope } from "@/lib/caseScope";
import { useWorkspace } from "./workspace";

export type RunState =
  | { kind: "none" }
  | { kind: "loading" }
  | { kind: "ready"; run: SearchRun }
  | { kind: "refused"; code: string };

const cache = new Map<string, Promise<SearchRun>>();

/** The shared scope as the search route takes it. */
export function searchScope(s: CaseScope): SearchScope {
  return { file_ids: s.fileIds, account_refs: s.accountRefs, ...scopeBounds(s), undated: "include", kinds: s.kinds };
}

export function useCaseSearch(): RunState {
  const { caseData, loc, epoch } = useWorkspace();
  const s = loc.params.s ?? null;
  const caseId = caseData.case_id;
  const [state, setState] = useState<RunState>({ kind: "none" });
  useEffect(() => {
    if (!s) return setState({ kind: "none" });
    const key = `${caseId}|${s}|${epoch}`;
    let p = cache.get(key);
    if (!p) {
      p = searchApi.stored(caseId, s);
      cache.set(key, p);
      p.catch(() => cache.delete(key));
    }
    let live = true;
    setState((st) => (st.kind === "ready" && st.run.breadcrumb.search_id === s ? st : { kind: "loading" }));
    p.then(
      (run) => live && setState({ kind: "ready", run }),
      (err: unknown) => live && setState({ kind: "refused", code: err instanceof ApiError && err.code ? err.code : "search_failed" }),
    );
    return () => {
      live = false;
    };
  }, [caseId, s, epoch]);
  return state;
}

/** Forget cached runs (after a run changed state, e.g. a derivative was revoked). */
export function forgetRuns() {
  cache.clear();
}
