"use client";

// The Evidence lists' columns. One item per row, labelled headers, plain muted notes (no chips):
// All artifacts (time, item, type, account, conversation, notes), a search's results (type,
// source and where it matched), Files (name, media type, size, hash) and Conversations (the
// messages of one conversation). Times go through the one formatter with their zone.
import { Fragment, type ReactNode } from "react";
import type { ArtifactRow, ArtifactSourceStatus } from "@/lib/api/artifacts";
import { documentFlags, FORMAT_NAME, unitText } from "@/lib/api/documents";
import { sourceName, type RowHits } from "@/lib/api/search";
import { Timestamp } from "@/components/ui";
import type { ArtifactColumn } from "@/components/cases/ArtifactTable";
import { EXCLUDED, REPLY } from "@/components/cases/evidenceText";
import x from "./evidence.module.css";

const NO_TIME: Record<string, string> = { unreadable: "time unreadable", absent: "no time" };
/** How a record's or an image's time is known (RP11 placement). */
const RECORD_TIME: Record<string, string> = {
  ...NO_TIME,
  native_only: "device time only",
  explicit: "time with offset",
  assumed: "no offset: read as UTC (assumed)",
};
const IMAGE_TIME: Record<string, string> = {
  unreadable: "EXIF time unreadable",
  explicit: "EXIF time with offset",
  assumed: "EXIF time read as UTC (assumed)",
};
export const KIND_SHORT: Record<string, string> = {
  message: "Message",
  record: "Record",
  image: "Image",
  document: "Document",
  video: "Video",
  audio: "Audio",
  unsupported: "File",
};

/** The notes of a row: message flags; what a record, image or file has or lacks. */
export function rowFlags(r: ArtifactRow): string[] {
  const ev = r.event;
  if (ev)
    return [
      ev.timestamp.status === "assumed" ? "time assumed" : null,
      ev.timestamp.status === "unknown" ? (NO_TIME[ev.timestamp.reason ?? ""] ?? "no time") : null,
      ev.reply ? REPLY[ev.reply.status] : null,
      ev.text.eligible ? null : `not scored: ${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "excluded"}`,
    ].filter((f): f is string => !!f);
  if (r.document) return documentFlags(r);
  if (r.kind === "record")
    return [r.native_id ? `id ${r.native_id}` : "no id", r.native_id_status === "duplicate" ? "id repeated" : null, RECORD_TIME[r.time_status] ?? null].filter(
      (f): f is string => !!f,
    );
  if (r.dimensions) return [`${r.dimensions.width} × ${r.dimensions.height} px`, IMAGE_TIME[r.time_status] ?? "no EXIF time"];
  return ["not read"];
}

/** The item inside its exhibit, in words. */
export function itemText(r: ArtifactRow): string {
  const l = r.ref.locator;
  if (r.document) return unitText(r.document);
  if (l.kind === "message") return String(l.row_index);
  if (l.kind === "record") return `record ${l.record_index}`;
  if (l.kind === "image") return "image";
  if (l.kind === "page") return `page ${l.page_index}`;
  return "file";
}

/** Muted notes, one after another with a dot between; a screen reader hears a semicolon. */
export function Notes({ items, extra }: { items: string[]; extra?: ReactNode }) {
  return (
    <span className={x.notes}>
      {items.map((f, i) => (
        <Fragment key={f}>
          {i > 0 && (
            <>
              <span aria-hidden="true"> · </span>
              <span className={x.srOnly}>; </span>
            </>
          )}
          <span>{f}</span>
        </Fragment>
      ))}
      {extra}
    </span>
  );
}

export function size(n: number | null | undefined): string {
  if (n == null) return "–";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const time = (tz: string, withDate: boolean): ArtifactColumn => ({
  key: "time",
  head: "Time",
  className: x.cTime,
  sortValue: (r) => r.timestamp?.utc ?? null,
  cell: (r) =>
    r.timestamp?.utc ? (
      <Timestamp value={r.timestamp.utc} zone={tz} style={withDate ? "datetime" : "time"} assumed={r.timestamp.status === "assumed"} />
    ) : (
      <span className={x.muted}>Undated</span>
    ),
});

const item = (mixed: boolean): ArtifactColumn => ({
  key: "exhibit",
  head: mixed ? "Exhibit · item" : "Exhibit · row",
  className: x.cItem,
  sortValue: (r) => `${r.ref.file_id.padStart(6, "0")}.${itemText(r).padStart(12, "0")}`,
  cell: (r) => (
    <>
      <span className={x.ex}>{r.ref.file_id}</span> <span className={x.small}>{itemText(r)}</span>
    </>
  ),
});

const type: ArtifactColumn = {
  key: "type",
  head: "Type",
  className: x.cType,
  sortValue: (r) => KIND_SHORT[r.kind] ?? r.kind,
  cell: (r) => KIND_SHORT[r.kind] ?? r.kind,
};

const account: ArtifactColumn = {
  key: "account",
  head: "Account",
  className: x.cWho,
  sortValue: (r) => r.account_label ?? null,
  title: (r) => r.account_label ?? undefined,
  cell: (r) => r.account_label ?? <span className={x.muted}>–</span>,
};

const conversation: ArtifactColumn = {
  key: "conversation",
  head: "Conversation",
  className: x.cConv,
  title: (r) => r.event?.native_conversation_id ?? undefined,
  cell: (r) => r.event?.native_conversation_id ?? <span className={x.muted}>–</span>,
};

const notes = (extra?: (r: ArtifactRow, lead: boolean) => ReactNode): ArtifactColumn => ({
  key: "notes",
  head: "Notes",
  className: x.cNotes,
  cell: (r) => {
    const flags = rowFlags(r);
    return <Notes items={flags} extra={extra?.(r, flags.length > 0)} />;
  },
});

/** Where a search matched in the row: the match sources (text, OCR, a record field), the fields
 *  and the span count. */
export function matchColumn(hits: Map<string, RowHits>): ArtifactColumn {
  const SHORT: Record<string, string> = { "original:text": "text", "derivative:text_ocr": "OCR text" };
  const short = (m: string) => SHORT[m] ?? `field ${m.replace(/^original:field:/, "")}`;
  return {
    key: "hits",
    head: "Match",
    className: x.cMatch,
    title: (r) => {
      const h = hits.get(r.artifact_id);
      return h ? h.match_sources.map(sourceName).join(", ") : undefined;
    },
    cell: (r) => {
      const h = hits.get(r.artifact_id);
      if (!h) return <span className={x.muted}>–</span>;
      return (
        <span data-testid="match-location">
          {[...new Set(h.match_sources.map(short))].join(" · ")}
          <span className={x.muted}>
            {" "}
            · {h.n_spans} {h.n_spans === 1 ? "span" : "spans"}
          </span>
        </span>
      );
    },
  };
}

/** The source of a row: its exhibit's file name. */
export function sourceColumn(sources: ArtifactSourceStatus[]): ArtifactColumn {
  const name = (r: ArtifactRow) => sources.find((s) => s.file_id === r.ref.file_id)?.filename ?? null;
  return {
    key: "source",
    head: "Source",
    className: x.cSource,
    sortValue: name,
    title: (r) => name(r) ?? undefined,
    cell: (r) => name(r) ?? <span className={x.muted}>–</span>,
  };
}

/** All artifacts (and a search's results: type always shown, then source and match). */
export function allColumns({
  tz,
  mixed,
  undated,
  noteExtra,
  hits,
  sources,
}: {
  tz: string;
  mixed: boolean;
  undated: boolean;
  noteExtra?: (r: ArtifactRow, lead: boolean) => ReactNode;
  hits: Map<string, RowHits> | null;
  sources: ArtifactSourceStatus[];
}): ArtifactColumn[] {
  if (hits)
    return [time(tz, true), item(mixed), type, sourceColumn(sources), account, matchColumn(hits), notes(noteExtra)];
  return [time(tz, undated), item(mixed), ...(mixed ? [type] : []), account, conversation, notes(noteExtra)];
}

/** Files: documents, video, audio and files no reader parses. */
export function fileColumns({
  tz,
  sources,
  noteExtra,
  hits,
}: {
  tz: string;
  sources: ArtifactSourceStatus[];
  noteExtra?: (r: ArtifactRow, lead: boolean) => ReactNode;
  hits: Map<string, RowHits> | null;
}): ArtifactColumn[] {
  const cols: ArtifactColumn[] = [
    item(true),
    sourceColumn(sources),
    type,
    {
      key: "media",
      head: "Media type",
      className: x.cMedia,
      sortValue: (r) => r.media_type ?? null,
      cell: (r) => r.media_type ?? (r.document ? FORMAT_NAME[r.document.format] : null) ?? <span className={x.muted}>not recognised</span>,
    },
    {
      key: "size",
      head: "Size",
      className: x.cSize,
      align: "end",
      sortValue: (r) => r.n_bytes ?? null,
      cell: (r) => size(r.n_bytes),
    },
    {
      key: "sha",
      head: "SHA-256",
      className: x.cHash,
      title: (r) => r.file_sha256,
      cell: (r) => <span className={x.mono}>{r.file_sha256.slice(0, 12)}…</span>,
    },
    time(tz, true),
  ];
  if (hits) cols.push(matchColumn(hits));
  cols.push(notes(noteExtra));
  return cols;
}

/** One conversation's messages. */
export function conversationColumns({ tz, noteExtra, hits }: { tz: string; noteExtra?: (r: ArtifactRow, lead: boolean) => ReactNode; hits: Map<string, RowHits> | null }): ArtifactColumn[] {
  const cols = [time(tz, true), item(false), account];
  if (hits) cols.push(matchColumn(hits));
  cols.push(notes(noteExtra));
  return cols;
}
