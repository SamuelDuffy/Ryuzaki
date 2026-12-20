"use client";

// The Evidence list's pages (RP03), read from GET /v1/cases/{id}/artifacts: metadata only. The
// dated and the undated rows of one query are read apart (dated rows in time order, rows with no
// UTC time after them), pinned to the snapshot first read: every later page names it, so a case
// that changed answers 409 instead of mixing two versions. A view may narrow the kinds (Files,
// Conversations) without touching the shared scope.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactsApi, type ArtifactFacets, type ArtifactRow, type ArtifactsPage, type FieldName } from "@/lib/api/artifacts";
import type { ReviewItemState, ReviewStateFilter } from "@/lib/api/review";
import type { RowHits } from "@/lib/api/search";
import { scopeBounds, type ArtifactKindParam } from "@/lib/caseScope";
import type { EvidenceSelection } from "@/lib/evidenceView";

export type Part = { rows: ArtifactRow[]; n: number; next: string | null };
export type Loaded = {
  snapshot: ArtifactsPage["snapshot"];
  sources: ArtifactsPage["sources"];
  dated: Part;
  undated: Part;
  facets: ArtifactFacets;
  coverage: ArtifactsPage["message_coverage"];
  /** RP05: review records of the loaded rows. */
  review: ReviewItemState[];
  /** With a search open (`s`): what matched in each listed row (RP04). */
  hits: Map<string, RowHits> | null;
  /** The query these rows answer. While a filter edit's read runs, the previous rows stay on
   *  screen under their own key: their cursors belong to that query, so no page is added. */
  key: string;
};
/** The list filters (URL keys rv, bm, tg, mn, fc): they narrow the list, never the search. */
export type ListFilters = {
  reviewStates: ReviewStateFilter[];
  bookmarked: boolean;
  tagId?: string;
  mention?: string;
  fileChecks: string[];
};
export type PagesState =
  | { kind: "loading" }
  | { kind: "ready"; data: Loaded }
  | { kind: "stale" }
  | { kind: "expired" }
  | { kind: "unavailable"; message: string }
  | { kind: "search"; code: string }
  | { kind: "error"; message: string };

/** The kinds a view reads: the scope's types, narrowed to the view's own (none in common: []
 *  plus `excluded`). */
export function viewKinds(scope: ArtifactKindParam[], own: ArtifactKindParam[] | null): { kinds: ArtifactKindParam[]; excluded: boolean } {
  if (!own) return { kinds: scope, excluded: false };
  const kinds = scope.length ? own.filter((k) => scope.includes(k)) : own;
  return { kinds, excluded: kinds.length === 0 };
}

/** The facets of the dated and the undated halves of one scope, as one (they never overlap). */
function mergeFacets(x: ArtifactFacets, y: ArtifactFacets): ArtifactFacets {
  const sum = <K extends string>(p: Record<K, number>, q: Record<K, number>) =>
    Object.fromEntries(Object.keys(p).map((k) => [k, p[k as K] + q[k as K]])) as Record<K, number>;
  const byKind = new Map<string, number>();
  for (const k of [...x.kinds, ...y.kinds]) byKind.set(k.kind, (byKind.get(k.kind) ?? 0) + k.n_rows);
  return {
    n_exhibits: new Set([...x.exhibits, ...y.exhibits].map((r) => r.file_id)).size,
    n_rows: x.n_rows + y.n_rows,
    kinds: [...byKind].map(([kind, n_rows]) => ({ kind: kind as ArtifactRow["kind"], n_rows })),
    exhibits: [...x.exhibits, ...y.exhibits],
    time: [...x.time, ...y.time],
    provided: sum(x.provided, y.provided),
    missing: sum(x.missing, y.missing),
    unsupported: sum(x.unsupported, y.unsupported),
  };
}

/** An artifacts-route failure as a list state. */
export function failure(err: unknown): PagesState {
  if (err instanceof ApiError) {
    if (err.code?.startsWith("search_")) return { kind: "search", code: err.code };
    if (err.code === "snapshot_changed") return { kind: "stale" };
    if (err.status === 404) return { kind: "expired" };
    if (err.code === "source_unavailable") return { kind: "unavailable", message: err.message };
  }
  return { kind: "error", message: errorText(err, "The evidence could not be read. Is the Ryuzaki service running?") };
}

export function useEvidencePages(
  caseId: string,
  sel: EvidenceSelection,
  onSelect: (s: EvidenceSelection) => void,
  {
    epoch,
    filters,
    searchId,
    kinds,
    has = [],
    pageSize = 50,
    skip = false,
    view = "",
  }: {
    epoch: number;
    filters: ListFilters;
    searchId: string | null;
    /** The kinds this view reads (the scope's, or the view's narrowing of them). */
    kinds: ArtifactKindParam[];
    has?: FieldName[];
    pageSize?: number;
    /** Nothing to read (the view's kinds are excluded by the scope). */
    skip?: boolean;
    /** The Evidence view reading (a new view starts from an empty list). */
    view?: string;
  },
) {
  const [state, setState] = useState<PagesState>({ kind: "loading" });
  const [note, setNote] = useState("");
  const [reload, setReload] = useState(0);
  const snapshot = useRef<string | null>(null);
  const live = useRef({ sel, filters, searchId, kinds, has, pageSize });
  live.current = { sel, filters, searchId, kinds, has, pageSize };
  const badDates = !!(sel.from && sel.to && sel.from > sel.to);
  const key = JSON.stringify([sel.fileIds, sel.accountRefs, kinds, has, sel.from, sel.to, sel.tz, filters, searchId, pageSize]);

  const query = useCallback((part: "dated" | "undated", cursor?: string) => {
    const c = live.current;
    return {
      fileIds: c.sel.fileIds,
      accountRefs: c.sel.accountRefs,
      kinds: c.kinds,
      has: c.has,
      ...c.filters,
      ...scopeBounds(c.sel),
      undated: part === "dated" ? ("exclude" as const) : ("only" as const),
      limit: c.pageSize,
      cursor,
      snapshotId: snapshot.current ?? undefined,
      searchId: c.searchId ?? undefined,
    };
  }, []);

  // A filter edit keeps the rows on screen while the next read runs; another view (All, Files,
  // Conversations: other kinds) never shows the previous view's rows.
  const kindsKey = view;
  const shownKinds = useRef(kindsKey);
  useEffect(() => {
    if (badDates || skip) return;
    const run = { live: true };
    const sameKinds = shownKinds.current === kindsKey;
    shownKinds.current = kindsKey;
    setState((st) => (st.kind === "ready" && sameKinds ? st : { kind: "loading" }));
    Promise.all([artifactsApi.page(caseId, query("dated")), artifactsApi.page(caseId, query("undated"))])
      .then(([dated, undated]) => {
        if (!run.live) return;
        if (dated.snapshot.snapshot_id !== undated.snapshot.snapshot_id) return setState({ kind: "stale" });
        snapshot.current = dated.snapshot.snapshot_id;
        const searching = !!live.current.searchId;
        setState({
          kind: "ready",
          data: {
            snapshot: dated.snapshot,
            sources: dated.sources,
            dated: { rows: dated.rows, n: dated.n_in_scope, next: dated.next_cursor ?? null },
            undated: { rows: undated.rows, n: undated.n_in_scope, next: undated.next_cursor ?? null },
            facets: mergeFacets(dated.facets, undated.facets),
            coverage: dated.message_coverage,
            review: [...(dated.review?.items ?? []), ...(undated.review?.items ?? [])],
            hits: searching ? new Map([...(dated.search?.rows ?? []), ...(undated.search?.rows ?? [])].map((h) => [h.artifact_id, h])) : null,
            key,
          },
        });
      })
      .catch((err: unknown) => {
        if (!run.live) return;
        // A selection that no longer exists (from an older reload): drop it and read again.
        if (err instanceof ApiError && err.code === "unknown_account_ref") {
          setNote("A selected account is not in these exhibits any more: the account filter was cleared.");
          return onSelect({ ...live.current.sel, accountRefs: [] });
        }
        if (err instanceof ApiError && err.code === "unknown_file") {
          setNote("A selected exhibit is not in the case any more: the exhibit filter was cleared.");
          return onSelect({ ...live.current.sel, fileIds: [], accountRefs: [] });
        }
        setState(failure(err));
      });
    return () => {
      run.live = false;
    };
    // The query's values, not its identity, decide a new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, key, reload, badDates, skip]);

  // A case change elsewhere in the workspace (a new exhibit, "Read the current exhibits").
  const firstEpoch = useRef(epoch);
  useEffect(() => {
    if (epoch === firstEpoch.current) return;
    firstEpoch.current = epoch;
    snapshot.current = null;
    setState({ kind: "loading" });
    setReload((n) => n + 1);
  }, [epoch]);

  const stateRef = useRef(state);
  stateRef.current = state;
  const keyRef = useRef(key);
  keyRef.current = key;
  /** The rows on screen answer an earlier query (a filter edit's read is running). */
  const refreshing = state.kind === "ready" && state.data.key !== key;
  /** The next page of the dated (or the undated) rows. */
  const more = useCallback(
    async (part: "dated" | "undated" = "dated") => {
      const st = stateRef.current;
      // The cursor of rows from an earlier query must not be read under the current one.
      if (st.kind !== "ready" || !st.data[part].next || st.data.key !== keyRef.current) return;
      const data = st.data;
      try {
        const p = await artifactsApi.page(caseId, query(part, data[part].next ?? undefined));
        // A new query answered meanwhile: this page belongs to the old one and is dropped.
        if (stateRef.current.kind !== "ready" || stateRef.current.data.key !== data.key || keyRef.current !== data.key) return;
        const cur = stateRef.current.data;
        const hits = cur.hits ? new Map([...cur.hits, ...(p.search?.rows ?? []).map((h) => [h.artifact_id, h] as const)]) : null;
        const next: PagesState = {
          kind: "ready",
          data: {
            ...cur,
            hits,
            review: [...cur.review, ...(p.review?.items ?? [])],
            [part]: { ...cur[part], rows: [...cur[part].rows, ...p.rows], next: p.next_cursor ?? null },
          },
        };
        stateRef.current = next;
        setState(next);
      } catch (err) {
        if (keyRef.current === data.key) setState(failure(err));
      }
    },
    [caseId, query],
  );

  /** Forget the pinned snapshot and read again (after a stale list or a new exhibit). */
  const reset = useCallback(() => {
    snapshot.current = null;
    setState({ kind: "loading" });
    setReload((n) => n + 1);
  }, []);

  return { state, note, setNote, more, reset, refreshing };
}
