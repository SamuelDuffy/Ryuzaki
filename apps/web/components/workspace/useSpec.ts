"use client";

// T02: the comparison specification the bench works from, named by an opaque reference in the
// URL: ?spec=<id>, or ?pair=<ref> (a pair of a recorded Cross-compare screen, which the service
// turns into a spec from what it actually screened). Never account names in the URL.
import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api/client";
import type { ComparisonSpec, ComparisonSpecResponse } from "@/lib/api/types";
import type { AccountRef } from "./BenchParts";
import type { SpecState } from "./SpecPanel";

export type SpecRef = { spec: string } | { pair: string };

const SPEC_FAILED = "Could not open the comparison specification. Is the Ryuzaki service running?";

/** The spec's sides in order: questioned, then the known accounts (first = side A). */
export const specRefs = (s: ComparisonSpec): AccountRef[] =>
  [s.questioned, ...s.known].map((x) => ({ fileId: x.file_id, speaker: x.account }));

const specUrl = (caseId: string, specId: string) => `/case/${caseId}/compare?spec=${specId}`;

/** Load (or pin) the spec named by the case and reference, apply its sides to the bench when the
 *  case's files are in, and `replace` it with a new spec saved after an edit. A different case or
 *  reference (client or history navigation) drops the previous spec and its state, and loads the
 *  one now named. */
export function useSpec(caseId: string | null, specRef: SpecRef | null, poolReady: boolean, pick: (refs: AccountRef[]) => void) {
  const [state, setState] = useState<SpecState | null>(specRef && caseId ? { kind: "loading" } : null);
  const applied = useRef<string | null>(null);
  let refId: string | null = null;
  if (specRef) refId = "spec" in specRef ? `spec:${specRef.spec}` : `pair:${specRef.pair}`;
  // The case and spec the loaded state belongs to; a `replace` moves it to the new spec.
  const owner = useRef<string | null>(null);
  useEffect(() => {
    if (!caseId || !specRef) {
      setState(null);
      applied.current = null;
      owner.current = null;
      return;
    }
    // Already showing the spec now named (the URL was rewritten to it after pinning or saving).
    if ("spec" in specRef && owner.current === `${caseId}|spec:${specRef.spec}`) return;
    let stop = false;
    setState({ kind: "loading" });
    applied.current = null;
    owner.current = null;
    const got = "spec" in specRef ? api.getSpec(caseId, specRef.spec) : api.createSpec(caseId, { screening_pair: specRef.pair });
    got
      .then((value) => {
        if (stop) return;
        owner.current = `${caseId}|spec:${value.spec.spec_id}`;
        setState({ kind: "loaded", value });
        // The URL names the pinned spec from now on (a reload shows the same spec).
        window.history.replaceState(null, "", specUrl(caseId, value.spec.spec_id));
      })
      .catch((e) => !stop && setState({ kind: "error", text: e instanceof ApiError ? e.message : SPEC_FAILED }));
    return () => {
      stop = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `caseId` and `refId` name the reference
  }, [caseId, refId]);
  const spec = state?.kind === "loaded" ? state.value.spec : null;
  useEffect(() => {
    if (!spec || !poolReady || applied.current === spec.spec_id) return;
    applied.current = spec.spec_id;
    pick(specRefs(spec));
  }, [spec, poolReady, pick]);
  const replace = (value: ComparisonSpecResponse) => {
    applied.current = value.spec.spec_id; // its sides are the bench's current ones
    if (caseId) owner.current = `${caseId}|spec:${value.spec.spec_id}`;
    setState({ kind: "loaded", value });
    if (caseId) window.history.replaceState(null, "", specUrl(caseId, value.spec.spec_id));
  };
  return { state, spec, replace, failed: SPEC_FAILED };
}
