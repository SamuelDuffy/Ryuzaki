// One row shape for every record the Timeline lists, whichever route read it: the message-only
// records route (EvidenceEvent) or the combined route (ArtifactRow, RP11). Metadata only: the
// reference, time and how it is known, exhibit, account and flags; never content.
import { artifactParam, type ArtifactKind, type ArtifactRow } from "@/lib/api/artifacts";
import type { EvidenceEvent } from "@/lib/api/types";
import type { CaseParams } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import { EXCLUDED, REPLY } from "@/components/cases/evidenceText";

export type TimeStatus = "explicit" | "assumed" | "native_only" | "absent" | "unreadable" | "not_read" | "unknown";

export type TimelineRecord = {
  /** The shared selection's item form (`E1.<rev>.m12`, `E7.<rev>.i`): compares with `m`/`x`. */
  item: string;
  /** URL keys that select it everywhere (m for messages, x otherwise). */
  params: CaseParams;
  /** The reference as stored (ids only), for Copy reference. */
  ref: string;
  fileId: string;
  /** "E2 row 5", "E8 record 3 (line 4)", "E7 image". */
  label: string;
  kind: ArtifactKind;
  utc: string | null;
  status: TimeStatus;
  /** How the time is known, in plain words. */
  basis: string;
  /** The time as the source wrote it, when the route gives it. */
  native: string | null;
  account: string | null;
  notes: string[];
};

export const KIND_NAME: Record<ArtifactKind, string> = {
  message: "Messages",
  record: "Device records",
  image: "Images",
  document: "Documents",
  video: "Video",
  audio: "Audio",
  unsupported: "Unsupported files",
};
export const KIND_ONE: Record<ArtifactKind, string> = {
  message: "message",
  record: "record",
  image: "image",
  document: "document",
  video: "video",
  audio: "audio",
  unsupported: "file",
};
export const kindTitle = (k: ArtifactKind) => KIND_ONE[k].charAt(0).toUpperCase() + KIND_ONE[k].slice(1);

/** The shared selection as one item string (`x` form): a message's `m` key gets its `m` prefix. */
export function selectedItem(params: CaseParams): string | null {
  if (params.m) {
    const [f, r, i] = params.m.split(".");
    return `${f}.${r}.m${i}`;
  }
  return params.x ?? null;
}

/** A label for an item string alone (when its row is not loaded). */
export function itemText(item: string): string {
  const [f = "", , loc = ""] = item.split(".");
  if (/^m\d+$/.test(loc)) return `${f} row ${loc.slice(1)}`;
  if (/^r\d+$/.test(loc)) return `${f} record ${loc.slice(1)}`;
  if (loc === "i") return `${f} image`;
  return `${f} item`;
}

function messageBasis(ev: EvidenceEvent): string {
  const t = ev.timestamp;
  if (t.status === "explicit") return "explicit in the source";
  if (t.status === "assumed") return "assumed: no zone in the source, read as UTC";
  return t.reason === "unreadable" ? "time unreadable" : "no time in the source";
}

function messageStatus(ev: EvidenceEvent): TimeStatus {
  if (ev.timestamp.status !== "unknown") return ev.timestamp.status;
  return ev.timestamp.reason === "unreadable" ? "unreadable" : "absent";
}

export function fromEvent(ev: EvidenceEvent): TimelineRecord {
  const r = ev.ref;
  const p = messageParam(r);
  return {
    item: `${r.file_id}.${r.parse_revision}.m${r.row_index}`,
    params: { ...p, x: undefined },
    ref: p.m as string,
    fileId: r.file_id,
    label: `${r.file_id} row ${r.row_index}`,
    kind: "message",
    utc: ev.timestamp.utc ?? null,
    status: messageStatus(ev),
    basis: messageBasis(ev),
    native: null,
    account: ev.account_label,
    notes: [
      ev.reply ? REPLY[ev.reply.status] : null,
      ev.text.eligible ? null : `not scored: ${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "excluded"}`,
    ].filter((x): x is string => !!x),
  };
}

/** How an artifact row's time is known, in plain words (the evidence for its placement). */
export function rowBasis(r: ArtifactRow): string {
  const written = r.native_time ? `: ${r.native_time}` : "";
  switch (r.time_status) {
    case "explicit":
      if (r.kind === "image") return `explicit (EXIF time with its offset${written})`;
      return r.kind === "record" ? `explicit (time with its offset${written})` : "explicit";
    case "assumed":
      if (r.kind === "record") return `assumed: time without an offset, read as UTC${written}`;
      if (r.kind === "image") return `assumed: EXIF time without an offset, read as UTC${written}`;
      return "assumed: zoneless time read as UTC";
    case "native_only":
      return `device time only, no calendar basis${written}`;
    case "absent":
      return "no time in the source";
    case "unreadable":
      return `time unreadable${written}`;
    case "not_read":
      return "no time read for this type";
  }
}

export function rowLabel(r: ArtifactRow): string {
  const loc = r.ref.locator;
  if (loc.kind === "message") return `${r.ref.file_id} row ${loc.row_index}`;
  if (loc.kind === "record") return `${r.ref.file_id} record ${loc.record_index}${loc.source_line ? ` (line ${loc.source_line})` : ""}`;
  return `${r.ref.file_id} ${KIND_ONE[r.kind]}`;
}

export function fromRow(r: ArtifactRow): TimelineRecord {
  const ev = r.event;
  const params: CaseParams = ev
    ? { m: messageParam(ev.ref).m, x: undefined }
    : { x: artifactParam(r.ref), m: undefined };
  return {
    item: ev ? `${r.ref.file_id}.${r.ref.parse_revision}.m${ev.ref.row_index}` : artifactParam(r.ref),
    params,
    ref: (ev ? params.m : params.x) as string,
    fileId: r.ref.file_id,
    label: rowLabel(r),
    kind: r.kind,
    utc: r.timestamp?.utc ?? null,
    status: r.time_status,
    basis: rowBasis(r),
    native: r.native_time ?? null,
    account: r.account_label ?? null,
    notes: ev ? fromEvent(ev).notes : [],
  };
}
