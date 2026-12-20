"use client";

// Load states and honesty notes for the Timeline and Connections views, built on the design
// system's AvailabilityState: loading (with seconds once slow), updating, stale snapshot (409),
// expired case, unreadable exhibits and errors, each with its one recovery action. The time
// policy as the result states it, and the exhibits a result could not read.
import { useEffect, useState } from "react";
import type { EvidenceSourceStatus } from "@/lib/api/types";
import { useWorkspace, type Load } from "@/components/cases/workspace";
import { AvailabilityState } from "@/components/ui";
import s from "./timeline.module.css";

export function LoadState<T>({ state, what, onRetry }: { state: Load<T>; what: string; onRetry: () => void }) {
  const { refresh } = useWorkspace();
  if (state.kind === "loading") return <Reading updating={!!state.prev} />;
  if (state.kind === "expired")
    return (
      <AvailabilityState kind="unavailable" title="This case is no longer available." data-state="expired" inline>
        It was deleted or its retention period ended.
      </AvailabilityState>
    );
  if (state.kind === "stale")
    return (
      <AvailabilityState
        kind="error"
        title={`The exhibits changed since this ${what} was read.`}
        action={{ label: "Read the current exhibits", onClick: () => void refresh() }}
        data-state="stale"
        inline
      >
        Nothing from the earlier reading is mixed with the new one.
      </AvailabilityState>
    );
  if (state.kind === "unavailable")
    return (
      <AvailabilityState kind="unavailable" title="No selected exhibit can be read." data-state="unavailable" role="alert" inline>
        {state.message}
      </AvailabilityState>
    );
  if (state.kind === "error")
    return (
      <AvailabilityState kind="error" title={`The ${what} could not be read.`} action={{ label: "Try again", onClick: onRetry }} data-state="error" inline>
        {state.message}
      </AvailabilityState>
    );
  return null;
}

/** A request in progress, with its seconds once it is slow. `updating`: earlier results stay. */
export function Reading({ updating = false, what = "Reading the exhibits" }: { updating?: boolean; what?: string }) {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const t0 = Date.now();
    const id = window.setInterval(() => setSecs(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, []);
  const late = secs >= 2 ? ` ${secs} s` : "";
  if (updating)
    return (
      <p className={s.note} data-state="updating" role="status">
        Updating…{late}
      </p>
    );
  return (
    <p className={s.note} data-state="loading" role="status">
      {what}…{late}
    </p>
  );
}

const SOURCE_PROBLEM: Record<string, string> = {
  source_missing: "is missing",
  source_inaccessible: "can’t be opened",
  source_changed: "changed on disk since it was added",
  source_unreadable: "can’t be read",
};

/** Exhibits a result could not read: the rest is shown. */
export function PartialNote({ sources }: { sources: Pick<EvidenceSourceStatus, "file_id" | "status" | "reason">[] | undefined }) {
  const bad = (sources ?? []).filter((x) => x.status === "unavailable");
  if (!bad.length) return null;
  return (
    <AvailabilityState kind="insufficient" title="Some exhibits could not be read" data-state="partial" role="alert" inline>
      {bad.map((x) => `${x.file_id} ${SOURCE_PROBLEM[x.reason ?? ""] ?? "can’t be read"}`).join("; ")}. Showing the other exhibits only.
    </AvailabilityState>
  );
}

const POLICY: Record<string, string> = {
  explicit_only: "Explicit times only",
  explicit_and_assumed: "Explicit + assumed times",
};
/** The active time policy, as the result states it. */
export function PolicyLabel({ label }: { label: string | undefined }) {
  return (
    <span className={s.policy} data-testid="policy">
      {POLICY[label ?? ""] ?? "Time policy not stated"}
    </span>
  );
}
