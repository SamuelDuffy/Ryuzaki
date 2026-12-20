"use client";

// The inspector's data hooks, usable from any section:
// - useOpenedMessage: the audited message view ("Open message"), held in memory for the current
//   selection only and dropped when it changes. Nothing is written to the URL or storage.
// - useItemPivot: the source pivot every item offers (keep the shared scope, narrow it to the
//   item's exhibit, or move to Timeline, Communications or Evidence with the selection).
// - useSelectedRow: one selected row (the `m` or `x` key) read through GET /artifacts?item=…,
//   metadata only, so any section can show the full inspector beside its own view.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import { artifactParam, artifactsApi, type ArtifactRow, type ArtifactSourceStatus } from "@/lib/api/artifacts";
import type { CaseTab } from "@/lib/caseScope";
import { refParam, type SelectedRef } from "@/lib/evidenceView";
import { useWorkspace } from "@/components/cases/workspace";
import type { Opened } from "./types";

export const keyOfMessage = (m: SelectedRef) => `${m.fileId}.${m.parseRevision}.${m.rowIndex}`;
/** The `x` form of a message selection (the row's artifact key). */
export const itemKeyOfMessage = (m: SelectedRef) => `${m.fileId}.${m.parseRevision}.m${m.rowIndex}`;

function viewFailure(err: unknown): string {
  if (err instanceof ApiError && err.code === "revision_incompatible")
    return "This exhibit changed since the list was read: the message can’t be opened.";
  return errorText(err, "The message could not be opened.");
}

export function useOpenedMessage(caseId: string, message: SelectedRef | null) {
  const { manifest } = useWorkspace();
  const [opened, setOpened] = useState<Opened | null>(null);
  const key = message ? keyOfMessage(message) : "";
  useEffect(() => setOpened(null), [key]);
  const open = useCallback(async () => {
    if (!message) return;
    const k = keyOfMessage(message);
    const src = manifest?.snapshot.sources.find((x) => x.file_id === message.fileId && x.parse_revision === message.parseRevision);
    if (!src) {
      setOpened({ key: k, status: "failed", message: "This message came from an earlier version of its exhibit, so it can’t be opened now." });
      return;
    }
    setOpened({ key: k, status: "loading" });
    try {
      const view = await api.evidenceMessage(caseId, {
        case_id: caseId,
        file_id: message.fileId,
        file_sha256: src.file_sha256,
        parse_revision: message.parseRevision,
        row_index: message.rowIndex,
      });
      setOpened({ key: k, status: "shown", view });
    } catch (err) {
      setOpened({ key: k, status: "failed", message: viewFailure(err) });
    }
  }, [caseId, message, manifest]);
  return { opened: opened && opened.key === key ? opened : null, open };
}

export type Pivot = "source" | "timeline" | "communications" | "evidence";

export function useItemPivot(message: SelectedRef | null, wantedX: string | null) {
  const { go, accounts, loc } = useWorkspace();
  return useCallback(
    (p: Pivot) => {
      const merge = { m: refParam(message), x: message ? undefined : (wantedX ?? undefined) };
      const file = message?.fileId ?? (wantedX ?? "").split(".")[0] ?? "";
      if (p === "source") {
        // Until the account list has loaded nothing can be judged foreign: keep the filter.
        const keep = accounts ? accounts.list.filter((x) => x.fileId === file).map((x) => x.ref) : null;
        return go({
          scope: { fileIds: [file], accountRefs: keep ? loc.scope.accountRefs.filter((r) => keep.includes(r)) : loc.scope.accountRefs },
          merge,
        });
      }
      const tab: CaseTab = p;
      go({ tab, merge }, true);
    },
    [go, accounts, loc.scope.accountRefs, message, wantedX],
  );
}

type RowLoad =
  | { kind: "idle" }
  | { kind: "loading"; key: string }
  | { kind: "ready"; key: string; row: ArtifactRow | null; sources: ArtifactSourceStatus[] }
  | { kind: "failed"; key: string; message: string };

/** The selected row by its artifact key, read on its own (any section). */
export function useSelectedRow(caseId: string, key: string | null, epoch: number) {
  const [state, setState] = useState<RowLoad>({ kind: "idle" });
  const seq = useRef(0);
  useEffect(() => {
    if (!key) return setState({ kind: "idle" });
    const id = ++seq.current;
    setState({ kind: "loading", key });
    artifactsApi
      .page(caseId, { items: [key], limit: 5 })
      .then((p) => {
        if (id !== seq.current) return;
        // Rows are matched again here: a server that ignores the filter still names the row.
        const row = p.rows.find((r) => artifactParam(r.ref) === key) ?? null;
        setState({ kind: "ready", key, row, sources: p.sources });
      })
      .catch((err: unknown) => id === seq.current && setState({ kind: "failed", key, message: errorText(err, "The selected item could not be read.") }));
  }, [caseId, key, epoch]);
  return state;
}
