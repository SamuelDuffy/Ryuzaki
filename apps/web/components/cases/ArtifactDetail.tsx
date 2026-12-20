"use client";

// The selected artifact's native detail (RP03), one renderer per kind: a message is the Phase 01
// EvidenceDetail ("Open message", unchanged); a record shows its locator facts and, on request,
// its audited cells; an image its size and hash and, on request, its audited pixels with region
// overlays; an unsupported file its hash, size and why it is not read. Under every kind, the
// source pivot: "Show in source" keeps the shared scope and narrows it to the row's exhibit;
// messages also open in Timeline and Communications. A selection outside the current filters
// says so, with "Clear filters".
import type { ReactNode } from "react";
import type { ArtifactRow, ArtifactSourceStatus } from "@/lib/api/artifacts";
import type { CaseFileOut } from "@/lib/api/types";
import type { SelectedRef } from "@/lib/evidenceView";
import a from "./artifacts.module.css";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import { EvidenceDetail, type Opened } from "./EvidenceDetail";
import { ImageView } from "./ImageView";
import { LinkToHypothesis } from "./LinkToHypothesis";
import { MentionsSection, useMessageMentions } from "./MentionsSection";
import { ParserCompare } from "./ParserCompare";
import { RecordView } from "./RecordView";
import { SectorCheck } from "./SectorCheck";
import { SeenInOtherCases } from "./SeenInOtherCases";
import { SQLITE_NAME, SqliteInspect } from "./SqliteInspect";
import { ThreadSection } from "./ThreadSection";
import { VideoTiming } from "./VideoTiming";
import { rowKey } from "./ArtifactTable";

export type Pivot = "source" | "timeline" | "communications";

function Pivots({ row, onPivot }: { row: ArtifactRow | null; onPivot: (p: Pivot) => void }) {
  return (
    <div className={a.pivots}>
      <button type="button" className={a.pivot} onClick={() => onPivot("source")}>
        Show in source
      </button>
      {/* RP11: the Timeline places every evidence type, so any row opens there. */}
      <button type="button" className={a.pivot} onClick={() => onPivot("timeline")}>
        In Timeline
      </button>
      {(!row || row.kind === "message") && (
        <>
          <button type="button" className={a.pivot} onClick={() => onPivot("communications")}>
            In Communications
          </button>
        </>
      )}
    </div>
  );
}

function Outside({ onClear }: { onClear: () => void }) {
  return (
    <p className={a.outside} data-state="outside">
      Outside the current filters ·{" "}
      <button type="button" className={a.pivot} onClick={onClear}>
        Clear filters
      </button>
    </p>
  );
}

function Frame({ children, label }: { children: ReactNode; label: string }) {
  return (
    <aside className={e.detail} aria-label={label} data-testid="evidence-detail">
      {children}
    </aside>
  );
}

export function ArtifactDetail({
  caseId,
  files,
  sources,
  tz,
  message,
  row,
  wanted,
  outside,
  opened,
  openSignal,
  onOpen,
  onPivot,
  onClear,
  onFindMatches,
  messagesOnly,
  review,
}: {
  caseId: string;
  /** The case holds messages only: the hint keeps its Phase 01 words. */
  messagesOnly: boolean;
  files: CaseFileOut[];
  sources: ArtifactSourceStatus[];
  tz: string;
  /** The selected message (the `m` key), when the selection is a message. */
  message: SelectedRef | null;
  /** The selected row when it is listed. */
  row: ArtifactRow | null;
  /** A non-message selection (the `x` key) that is not listed. */
  wanted: string | null;
  outside: boolean;
  opened: Opened | null;
  /** Bumped by Enter on a row: the selected kind's audited view is asked for. */
  openSignal: number;
  onOpen: () => void;
  onPivot: (p: Pivot) => void;
  onClear: () => void;
  /** Messages: the Reuse search anchored on this message. */
  onFindMatches?: () => void;
  /** RP05: the Review section (state, tags, bookmark, notes) of the selected row. */
  review?: ReactNode;
}) {
  // Optional 11: the opened message's mentions, marked in its text and listed below it.
  const mentions = useMessageMentions(caseId, message && opened?.status === "shown" ? opened.view : null);
  if (message)
    return (
      <EvidenceDetail
        files={files}
        tz={tz}
        message={message}
        event={row?.event ?? null}
        opened={opened}
        onOpen={onOpen}
        onFindMatches={onFindMatches}
        marks={mentions.marks}
        footer={
          <>
            {outside && <Outside onClear={onClear} />}
            <Pivots row={row} onPivot={onPivot} />
            <ThreadSection caseId={caseId} message={message} tz={tz} />
            <MentionsSection caseId={caseId} state={mentions} />
            {review}
            {row && <LinkToHypothesis key={`link-${rowKey(row)}`} caseId={caseId} artifactRef={row.ref} />}
            {row && <SeenInOtherCases key={`xcase-${rowKey(row)}`} caseId={caseId} artifactRef={row.ref} />}
          </>
        }
      />
    );
  if (!row)
    return (
      <Frame label={messagesOnly ? "Selected message" : "Selected item"}>
        {wanted ? (
          <Outside onClear={onClear} />
        ) : (
          <p className={e.hint}>Choose {messagesOnly ? "a message" : "an item"}. Arrow keys move, Enter opens it.</p>
        )}
      </Frame>
    );
  const src = sources.find((s) => s.file_id === row.ref.file_id);
  return (
    <Frame label="Selected item">
      <dl className={e.meta}>
        <dt>Exhibit</dt>
        <dd>
          <span className={v.ex}>{row.ref.file_id}</span> {src?.filename}
        </dd>
      </dl>
      {row.kind === "image" && <ImageView key={rowKey(row)} caseId={caseId} row={row} openSignal={openSignal} />}
      {row.kind === "record" && <RecordView key={rowKey(row)} caseId={caseId} row={row} openSignal={openSignal} />}
      {row.kind === "record" && <SectorCheck key={row.ref.file_id} caseId={caseId} row={row} sources={sources} />}
      {row.kind !== "image" && row.kind !== "record" && row.kind !== "message" && (
        <dl className={e.meta}>
          <dt>Type</dt>
          <dd>{row.media_type ?? "not recognised"}</dd>
          <dt>Bytes</dt>
          <dd>{row.n_bytes?.toLocaleString("en-GB") ?? "–"}</dd>
          <dt>SHA-256</dt>
          <dd className={a.mono}>{row.file_sha256}</dd>
          <dt>Reading</dt>
          <dd>{row.kind === "video" ? "Container timing tables only; no frame is decoded." : "No reader supports this file: only its hash and size are kept."}</dd>
        </dl>
      )}
      {row.kind === "video" && <VideoTiming key={rowKey(row)} caseId={caseId} row={row} />}
      {row.kind === "unsupported" && /\.xml$/i.test(src?.filename ?? "") && (
        <ParserCompare key={rowKey(row)} caseId={caseId} fileId={row.ref.file_id} />
      )}
      {row.kind === "unsupported" && SQLITE_NAME.test(src?.filename ?? "") && (
        <SqliteInspect key={rowKey(row)} caseId={caseId} fileId={row.ref.file_id} filename={src?.filename ?? ""} sources={sources} />
      )}
      {outside && <Outside onClear={onClear} />}
      <Pivots row={row} onPivot={onPivot} />
      {review}
      <LinkToHypothesis key={`link-${rowKey(row)}`} caseId={caseId} artifactRef={row.ref} />
      <SeenInOtherCases key={`xcase-${rowKey(row)}`} caseId={caseId} artifactRef={row.ref} />
    </Frame>
  );
}
