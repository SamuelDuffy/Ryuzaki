"use client";

// The case workspace's shared state, given by the Case View to every module panel: the case, the
// URL location (tab, shared scope, module keys), navigation, the snapshot the modules pin, and the
// loading hook that ignores late responses.
import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { CaseManifest } from "@/lib/api/artifacts";
import { ApiError, errorText, type ModuleQuery } from "@/lib/api/client";
import type { CaseResponse, CaseSnapshot, EvidenceSourceStatus } from "@/lib/api/types";
import { scopeBounds, type CaseLocation, type CaseParams, type CaseScope, type CaseTab } from "@/lib/caseScope";

export type ScopeAccount = { ref: string; label: string; fileId: string; n: number };

export type Workspace = {
  caseData: CaseResponse;
  loc: CaseLocation;
  /** Change the location. `push` adds a history entry (tab changes, drilldowns); filter edits
   *  replace the current one. `params` replaces the module keys when given, else keeps them. */
  go: (to: { tab?: CaseTab; scope?: Partial<CaseScope>; params?: CaseParams; merge?: CaseParams }, push?: boolean) => void;
  /** The snapshot the module routes pin (409 `snapshot_changed` when the case changed). */
  pin: { current: string | null };
  /** Bumped by `refresh`: every module load depends on it. */
  epoch: number;
  /** Forget the pinned snapshot, re-read the case and every module. */
  refresh: () => Promise<void>;
  /** The scope's accounts (labels and refs only), for the scope bar and the module pickers. */
  accounts: { list: ScopeAccount[]; capped: boolean } | null;
  /** A plain-words note for the scope bar's live region. */
  setNote: (note: string) => void;
  /** Every exhibit of the case, message or not (RP01 manifest); null while it loads. */
  manifest: CaseManifest | null;
};

export const WorkspaceContext = createContext<Workspace | null>(null);

export function useWorkspace(): Workspace {
  const w = useContext(WorkspaceContext);
  if (!w) throw new Error("useWorkspace outside the case workspace");
  return w;
}

/** The scope as the module routes take it (bounds in the display zone, policy, pinned snapshot). */
export function moduleQuery(scope: CaseScope, pin: { current: string | null }): ModuleQuery {
  return {
    fileIds: scope.fileIds,
    accountRefs: scope.accountRefs,
    ...scopeBounds(scope),
    tz: scope.tz,
    includeAssumed: scope.assumed,
    snapshotId: pin.current ?? undefined,
  };
}

export type Load<T> =
  | { kind: "idle" }
  | { kind: "loading"; prev: T | null }
  | { kind: "ready"; data: T }
  | { kind: "stale" }
  | { kind: "expired" }
  | { kind: "unavailable"; message: string }
  | { kind: "error"; message: string; code: string | null };

/** The snapshot a module answer was read from (`snapshot.snapshot_id` or `snapshot_id`). */
const snapshotOf = (x: unknown): string | null => {
  if (typeof x !== "object" || x === null) return null;
  const p = x as { snapshot?: CaseSnapshot; snapshot_id?: string };
  return p.snapshot?.snapshot_id ?? p.snapshot_id ?? null;
};

/** Runs `fn` whenever `key` changes and keeps only the answer to the latest request: a response
 *  that arrives after the filters moved on is dropped. A `null` key means "nothing to load".
 *  Every answer pins its snapshot; a 409 shows the stale state, a 422 for a vanished exhibit or
 *  account clears that filter (with a note) and reads again. */
export function useLoad<T>(key: string | null, fn: () => Promise<T>, fallback: string): [Load<T>, () => void] {
  const w = useWorkspace();
  const [state, setState] = useState<Load<T>>({ kind: "idle" });
  const [again, setAgain] = useState(0);
  const seq = useRef(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const wRef = useRef(w);
  wRef.current = w;

  useEffect(() => {
    if (key === null) {
      seq.current += 1;
      setState({ kind: "idle" });
      return;
    }
    const id = ++seq.current;
    setState((s) => ({ kind: "loading", prev: shown(s) }));
    fnRef
      .current()
      .then((data) => {
        if (id !== seq.current) return;
        const snap = snapshotOf(data);
        if (snap) wRef.current.pin.current = snap;
        setState({ kind: "ready", data });
      })
      .catch((err: unknown) => {
        if (id !== seq.current) return;
        const ws = wRef.current;
        if (err instanceof ApiError) {
          if (err.code === "snapshot_changed") return setState({ kind: "stale" });
          if (err.status === 404 && err.code !== "edge_not_found") return setState({ kind: "expired" });
          if (err.code === "source_unavailable") return setState({ kind: "unavailable", message: err.message });
          if (err.code === "unknown_account_ref" && ws.loc.scope.accountRefs.length) {
            ws.setNote("A selected account is not in these exhibits any more: the account filter was cleared.");
            return ws.go({ scope: { accountRefs: [] } });
          }
          if (err.code === "unknown_file" && ws.loc.scope.fileIds.length) {
            ws.setNote("A selected exhibit is not in the case any more: the exhibit filter was cleared.");
            return ws.go({ scope: { fileIds: [], accountRefs: [] } });
          }
        }
        setState({ kind: "error", message: errorText(err, fallback), code: err instanceof ApiError ? err.code : null });
      });
  }, [key, again, w.epoch, fallback]);

  return [state, () => setAgain((n) => n + 1)];
}

/** The data of a load, or the previous data while a new one is on its way. */
export function shown<T>(s: Load<T>): T | null {
  if (s.kind === "ready") return s.data;
  if (s.kind === "loading") return s.prev;
  return null;
}

/** Unreadable exhibits of a result (partial sources). */
export const unreadable = (sources: EvidenceSourceStatus[] | undefined) => (sources ?? []).filter((s) => s.status === "unavailable");
