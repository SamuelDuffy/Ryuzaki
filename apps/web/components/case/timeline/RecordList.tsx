"use client";

// The records behind a count, a page at a time, as one labelled table (Timeline's dated list, its
// undated list, and the records behind a communications edge). `load(cursor)` reads one page;
// `stateKey` names the selection, so a new selection drops the rows of the old one and any late
// page. A row is the shared selection: clicking it or moving to it with the arrow keys opens it in
// the inspector; Enter or a double click opens it in Evidence (the audited view).
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactKind } from "@/lib/api/artifacts";
import { AvailabilityState, Button, DataTable, Timestamp, type Column } from "@/components/ui";
import { KIND_NAME, KIND_ONE, kindTitle, type TimelineRecord } from "./records";
import { Reading } from "./states";
import u from "@/components/ui/ui.module.css";
import s from "./timeline.module.css";

export type RecordPage = { rows: TimelineRecord[]; total: number; byKind?: Record<string, number>; next: string | null };

/** One selection's pages: first page on a new key, "more" appends, late answers are dropped. */
export function usePagedRecords(stateKey: string | null, load: (cursor: string | null) => Promise<RecordPage>) {
  const [page, setPage] = useState<{ key: string; data: RecordPage } | null>(null);
  const [state, setState] = useState<{ key: string; kind: "loading" | "error"; message?: string } | null>(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    if (!stateKey) return;
    let live = true;
    setState({ key: stateKey, kind: "loading" });
    load(null)
      .then((data) => {
        if (!live) return;
        setPage({ key: stateKey, data });
        setState(null);
      })
      .catch((err: unknown) => live && setState({ key: stateKey, kind: "error", message: errorText(err, "The records could not be read.") }));
    return () => {
      live = false;
    };
    // `load` follows the key; a new key is a new selection.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stateKey, again]);
  const more = useCallback(async () => {
    if (!page?.data.next) return;
    const key = page.key;
    try {
      const p = await load(page.data.next);
      setPage((cur) => (cur && cur.key === key ? { key, data: { ...p, rows: [...cur.data.rows, ...p.rows] } } : cur));
    } catch (err) {
      setState({ key, kind: "error", message: errorText(err, "The records could not be read.") });
    }
  }, [page, load]);
  const data = stateKey && page && page.key === stateKey ? page.data : null;
  const st = stateKey && state && state.key === stateKey ? state : null;
  return { data, state: st, more, retry: () => setAgain((n) => n + 1) };
}

export function splitText(byKind: Record<string, number> | undefined): string {
  return Object.entries(byKind ?? {})
    .map(([k, n]) => `${n} ${n === 1 ? KIND_ONE[k as ArtifactKind] : KIND_NAME[k as ArtifactKind].toLowerCase()}`)
    .join(", ");
}

export function RecordTable({
  caption,
  rows,
  tz,
  mixed,
  active,
  onPick,
  onOpen,
  empty,
  extraColumns = [],
}: {
  caption: string;
  rows: TimelineRecord[];
  tz: string;
  mixed: boolean;
  active: string | null;
  onPick: (r: TimelineRecord) => void;
  onOpen: (r: TimelineRecord) => void;
  empty: ReactNode;
  extraColumns?: Column<TimelineRecord>[];
}) {
  const cols: Column<TimelineRecord>[] = [
    {
      id: "time",
      header: "Time",
      cell: (r) => <Timestamp value={r.utc} zone={tz} assumed={r.status === "assumed"} />,
      sortValue: (r) => r.utc,
      nowrap: true,
      width: "190px",
    },
    ...(mixed ? [{ id: "kind", header: "Type", cell: (r: TimelineRecord) => kindTitle(r.kind), sortValue: (r: TimelineRecord) => r.kind, width: "84px" }] : []),
    { id: "item", header: "Item", cell: (r) => <span className={s.mono}>{r.label}</span>, sortValue: (r) => r.label, nowrap: true, width: "150px" },
    ...extraColumns,
    { id: "basis", header: "How the time is known", cell: (r) => <span className={s.basis}>{r.basis}</span> },
    { id: "account", header: "Account", cell: (r) => r.account ?? <span className={s.muted}>none</span>, sortValue: (r) => r.account, nowrap: true, width: "16%" },
    { id: "notes", header: "Notes", cell: (r) => (r.notes.length ? <span className={s.notes}>{r.notes.join(" · ")}</span> : null), width: "16%" },
    {
      id: "open",
      header: <span className={u.srOnly}>Open in Evidence</span>,
      headerText: "Open in Evidence",
      width: "52px",
      align: "end",
      cell: (r) => (
        <Button
          small
          variant="ghost"
          icon="external"
          label={`Open ${r.label} in Evidence`}
          onClick={(e) => {
            e.stopPropagation();
            onOpen(r);
          }}
        />
      ),
    },
  ];
  return (
    <DataTable
      caption={caption}
      hideCaption
      columns={cols}
      rows={rows}
      rowKey={(r) => r.item}
      activeKey={active && rows.some((r) => r.item === active) ? active : null}
      onActiveChange={(_k, r) => r && onPick(r)}
      onOpen={onOpen}
      rowLabel={(r) => r.label}
      rowAttrs={(r) => ({
        "data-item": r.item,
        "data-kind": r.kind,
        "data-record": r.kind === "message" ? `${r.fileId}:${r.label.split(" row ")[1] ?? ""}` : undefined,
      })}
      empty={empty}
    />
  );
}

/** The paged state around a RecordTable: loading, error with retry, "Show more". */
export function PagedFoot({
  state,
  data,
  more,
  retry,
}: {
  state: { kind: "loading" | "error"; message?: string } | null;
  data: RecordPage | null;
  more: () => Promise<void>;
  retry: () => void;
}) {
  return (
    <>
      {state?.kind === "error" && (
        <AvailabilityState kind="error" title="The records could not be read." action={{ label: "Try again", onClick: retry }} data-state="error" inline>
          {state.message}
        </AvailabilityState>
      )}
      {!data && state?.kind === "loading" && <Reading what="Reading the records" />}
      {data?.next && (
        <div className={s.pad}>
          <Button small onClick={() => void more()}>
            Show more ({data.total - data.rows.length} left)
          </Button>
        </div>
      )}
    </>
  );
}
