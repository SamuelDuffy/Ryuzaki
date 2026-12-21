"use client";

// The evidence inspector's content for one selected item (redesign-inspector). One layout for
// every kind and every section of the case:
//
//   header   kind and reference, exhibit file name; Widen, Collapse, Close
//   identity Reference (Copy reference, Open in Evidence), exhibit, account, time with its zone
//            and basis, hash; Go to (source, Timeline, Communications, Find matches)
//   then labelled, collapsible sections in this fixed order, each with contextual help:
//   Content > Search matches > Thread > Mentions > Review > File checks > Examination tools
//   (EXPERIMENTAL) > Redaction > Seen in other cases > Hypotheses > Custody
//   Content > Parsed identifiers > Search matches > Thread > Mentions > Review > File checks > Examination tools
//   (EXPERIMENTAL) > Redaction > Seen in other cases > Hypotheses
//
// Content opens only through the audited routes ("Open message", "Show record", "Show image"),
// is held in memory for this selection only and is dropped on the next one. During an ER07
// review session the API filters the case before anything reaches this view.
import { useMemo, type ReactNode } from "react";
import type { ArtifactRow, ArtifactSourceStatus } from "@/lib/api/artifacts";
import { artifactParam } from "@/lib/api/artifacts";
import type { CaseFileOut, EvidenceEvent } from "@/lib/api/types";
import { caseHash, EMPTY_SCOPE } from "@/lib/caseScope";
import type { SelectedRef } from "@/lib/evidenceView";
import { Button, ButtonLink, EvidenceRef, HelpTip, Icon, Inspector, InspectorSection, Timestamp, useInspectorState, useShortcuts, type IconName } from "@/components/ui";
import { useWorkspace } from "@/components/cases/workspace";
import { EXCLUDED, REPLY, timeBasis } from "@/components/cases/evidenceText";
import { AudioOriginal } from "@/components/cases/AudioOriginal";
import { FileCheckDetail, useRowChecks } from "@/components/cases/FileChecks";
import { CustodySection } from "@/components/cases/CustodySection";
import { ImageView } from "@/components/cases/ImageView";
import { LinkToHypothesis } from "@/components/cases/LinkToHypothesis";
import { MarkedText } from "@/components/cases/MarkedText";
import { MentionsSection, useMessageMentions } from "@/components/cases/MentionsSection";
import { ParsedIdentifiers } from "@/components/cases/ParsedIdentifiers";
import { ParserCompare } from "@/components/cases/ParserCompare";
import { RecordView } from "@/components/cases/RecordView";
import { RedactPanel, redactKind } from "@/components/cases/RedactPanel";
import { ReviewDetail } from "@/components/cases/ReviewDetail";
import { SearchHitDetail } from "@/components/cases/searchColumns";
import { SectorCheck } from "@/components/cases/SectorCheck";
import { SeenInOtherCases } from "@/components/cases/SeenInOtherCases";
import { SQLITE_NAME, SqliteInspect } from "@/components/cases/SqliteInspect";
import { ThreadSection } from "@/components/cases/ThreadSection";
import { VideoTiming } from "@/components/cases/VideoTiming";
import type { Opened } from "./types";
import type { Pivot } from "./useItem";
import s from "./item.module.css";

export type { Opened } from "./types";
export type { Pivot } from "./useItem";

const KIND: Record<string, { name: string; icon: IconName }> = {
  message: { name: "Message", icon: "message" },
  record: { name: "Record", icon: "record" },
  image: { name: "Image", icon: "image" },
  document: { name: "Document", icon: "file" },
  video: { name: "Video", icon: "video" },
  audio: { name: "Audio", icon: "file" },
  unsupported: { name: "File", icon: "file" },
};

/** One sentence per section: what it shows, what it never concludes, where it comes from. */
export const SECTION_HELP = {
  content:
    "The item as the source holds it. Text, cells and pixels are fetched only when you ask, through an audited view recorded in the case history, and are dropped when you choose another item.",
  identifiers:
    "Phone numbers and device ids this item holds, each with the original as written and its normalized form. A number without a stated country stays ambiguous; record columns are read only once you declare them.",
  search: "Where the open search matched this item. OCR matches come from a derivative, never from the original pixels.",
  thread:
    "Messages linked to this one by native reply and thread ids inside the same exhibit. Nothing is matched by name or time and a thread never crosses an exhibit.",
  mentions:
    "Email addresses and handles found in the opened text, and spans you marked. A shared string never links anything: every link is your assertion.",
  review: "Your review of this item: state, bookmark, tags and notes. Every change is recorded with the revision it was made on.",
  fileChecks: "File-type signature and hash-set checks of this item's exhibit and attachments, on this machine only. A match is a lookup, not a judgement.",
  examination:
    "Specialist readers of this exhibit. They are experimental: their output is a lead to verify against the original, never a finding on its own.",
  redaction: "Redacted copies of this item with leakage checks; the original is never changed. Approve before any export uses a copy.",
  xcase:
    "Looks up this item's identifiers (file hash, account id, address, phone number, device id) in the other cases of this case's correlation pool. Each lookup is audited in every case it searches.",
  hypotheses: "Adds this item as a source of an observation or test in one of the case's hypothesis matrices. A link records your assertion only.",
  custody:
    "The custody items linked to this item's exhibit: who holds each, where, and a transfer still awaiting receipt; and whether a legal hold keeps the case from deletion. Recorded in Processing > Custody and Holds.",
} as const;

function itemTitle(kind: string, message: SelectedRef | null, row: ArtifactRow | null): string {
  if (message) return `Message · ${message.fileId} row ${message.rowIndex}`;
  if (!row) return "Selected item";
  const loc = row.ref.locator;
  const name = KIND[kind]?.name ?? "Item";
  if (loc.kind === "record") return `${name} ${loc.record_index} · ${row.ref.file_id}`;
  if (loc.kind === "page") return `${name} page ${loc.page_index + 1} · ${row.ref.file_id}`;
  return `${name} · ${row.ref.file_id}`;
}

function replyText(ev: EvidenceEvent): string {
  const r = ev.reply;
  if (!r) return "";
  return r.status === "resolved" && r.target ? `to row ${r.target.row_index} in ${r.target.file_id}` : (REPLY[r.status] ?? r.status);
}

function Fact({ k, children }: { k: string; children: ReactNode }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>{children}</dd>
    </>
  );
}

function When({ t, tz, basis }: { t: ArtifactRow["timestamp"]; tz: string; basis?: string }) {
  return (
    <>
      {t?.utc ? <Timestamp value={t.utc} zone={tz} assumed={t.status === "assumed"} /> : <span>{t?.reason === "unreadable" ? "Time unreadable" : "Undated"}</span>}
      {tz !== "UTC" && t?.utc && (
        <span className={s.sub}>
          <Timestamp value={t.utc} zone="UTC" />
        </span>
      )}
      {basis && <span className={s.sub}>{basis}</span>}
    </>
  );
}

function MessageContent({ opened, onOpen, marks }: { opened: Opened | null; onOpen: () => void; marks: ReturnType<typeof useMessageMentions>["marks"] }) {
  return (
    <>
      {opened?.status === "shown" ? (
        <div className={s.text} data-testid="evidence-text">
          <p>{marks.length ? <MarkedText text={opened.view.text} marks={marks} /> : opened.view.text}</p>
          <span className={s.audit}>
            As parsed{opened.view.truncated ? ", cut to 4,000 characters" : ""}. Recorded in the case history.
          </span>
        </div>
      ) : (
        <div className={s.open}>
          <Button variant="primary" small onClick={onOpen} disabled={opened?.status === "loading"}>
            {opened?.status === "loading" ? "Opening…" : "Open message"}
          </Button>
          <span className={s.audit}>Opening is recorded in the case history.</span>
        </div>
      )}
      {opened?.status === "failed" && (
        <p className={s.warn} role="alert">
          {opened.message}
        </p>
      )}
    </>
  );
}

function FileContent({ row }: { row: ArtifactRow }) {
  return (
    <dl className={s.facts}>
      <Fact k="Type">{row.media_type ?? "not recognised"}</Fact>
      <Fact k="Bytes">{row.n_bytes?.toLocaleString("en-GB") ?? "–"}</Fact>
      <Fact k="Reading">
        {row.kind === "video" ? "Container timing tables only; no frame is decoded." : "No reader supports this file: only its hash and size are kept."}
      </Fact>
    </dl>
  );
}

export type ItemInspectorProps = {
  caseId: string;
  files: CaseFileOut[];
  sources: ArtifactSourceStatus[];
  tz: string;
  /** The selected message (the `m` key), when the selection is a message. */
  message: SelectedRef | null;
  /** The selected row when it is known. */
  row: ArtifactRow | null;
  /** A non-message selection (the `x` key). */
  wanted: string | null;
  /** The selection lies outside the module's current filters. */
  outside: boolean;
  opened: Opened | null;
  /** Bumped by Enter on a row: the selected kind's audited view is asked for. */
  openSignal: number;
  onOpen: () => void;
  onPivot: (p: Pivot) => void;
  onClear?: () => void;
  onClose: () => void;
  onFindMatches?: () => void;
  /** RP04: the open search run, for the matches section and the bookmark breadcrumb. */
  searchId?: string | null;
  ocr?: { index: number; onPick: (i: number) => void };
  /** Shown only while no module puts its own content in the inspector (the shell's fallback). */
  fallback?: boolean;
  /** A note shown while the row is read or when it cannot be (any section). */
  status?: ReactNode;
  /** A section only the hosting module knows (the Timeline's placement), shown first. */
  extra?: ReactNode;
};

export function ItemInspector(p: ItemInspectorProps) {
  const { caseId, files, sources, tz, message, row, wanted, outside, opened, openSignal, onOpen, onPivot, onClear, onClose, onFindMatches, searchId, ocr, fallback, status, extra } = p;
  const w = useWorkspace();
  const inspector = useInspectorState();
  const tab = w.loc.tab;
  const kind = message ? "message" : (row?.kind ?? "unsupported");
  const k = KIND[kind] ?? { name: "File", icon: "file" as IconName };
  const ev = message ? (row?.event ?? (opened?.status === "shown" ? opened.view.event : null)) : null;
  const src = sources.find((x) => x.file_id === (message?.fileId ?? row?.ref.file_id ?? (wanted ?? "").split(".")[0]));
  const filename = src?.filename ?? files.find((f) => f.file_id === message?.fileId)?.filename;
  const messageKey = message ? `${message.fileId}.${message.parseRevision}.m${message.rowIndex}` : (wanted ?? "");
  const reference = row ? artifactParam(row.ref) : messageKey;
  // Optional 11: the opened message's mentions, marked in its text and listed below it.
  const mentions = useMessageMentions(caseId, message && opened?.status === "shown" ? opened.view : null);
  const checks = useRowChecks();
  const hasChecks = !!row && !!checks && (() => {
    const c = checks(row);
    return !!c.exhibit || c.attachments.length > 0;
  })();
  const name = src?.filename ?? "";
  const sqlite = row?.kind === "unsupported" && SQLITE_NAME.test(name);
  const xml = row?.kind === "unsupported" && /\.xml$/i.test(name);
  const examination = row?.kind === "record" || row?.kind === "video" || sqlite || xml;
  const evidenceHref = `/case/${caseId}${caseHash({ tab: "evidence", scope: tab === "evidence" ? w.loc.scope : EMPTY_SCOPE, params: message ? { m: `${message.fileId}.${message.parseRevision}.${message.rowIndex}` } : { x: reference } })}`;

  const shortcuts = useMemo(
    () => [
      { keys: "w", label: "Widen or narrow the inspector", group: "Inspector", run: () => inspector.setWide(!inspector.wide) },
      { keys: "o", label: "Open the selected item through its audited view", group: "Inspector", run: () => (message ? onOpen() : document.querySelector<HTMLButtonElement>('[data-inspector-open="true"]')?.click()) },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [inspector.wide, message, onOpen],
  );
  useShortcuts(shortcuts);

  const help = (title: string, text: string) => (
    <HelpTip title={title} align="end">
      {text}
    </HelpTip>
  );
  const rowKey = row ? artifactParam(row.ref) : reference;

  return (
    <Inspector title={itemTitle(kind, message, row)} subtitle={filename ? `${src?.file_id ?? message?.fileId ?? ""} · ${filename}` : undefined} onClose={onClose} widenable fallback={fallback}>
      <div className={s.root} data-testid="evidence-detail" aria-label={message ? "Selected message" : "Selected item"} data-item-kind={kind}>
        <div className={s.ident} data-testid="inspector-identity">
          <span className={s.kind}>
            <Icon name={k.icon} size={14} />
            {k.name}
            {src?.status === "unavailable" && " · source unavailable"}
          </span>
          {reference && <EvidenceRef value={reference} openHref={tab === "evidence" ? undefined : evidenceHref} openLabel="Open in Evidence" />}
          <dl className={s.facts}>
            <Fact k="Exhibit">
              <span className={s.exhibit}>{src?.file_id ?? message?.fileId ?? row?.ref.file_id}</span>
              {filename}
            </Fact>
            {message && ev && (
              <>
                <Fact k="Account">{ev.account_label}</Fact>
                <Fact k="Time">
                  <When t={ev.timestamp} tz={tz} basis={timeBasis(ev)} />
                </Fact>
                {ev.native_conversation_id && <Fact k="Conversation">{ev.native_conversation_id}</Fact>}
                {ev.reply && <Fact k="Reply">{replyText(ev)}</Fact>}
                <Fact k="Scoring">
                  {ev.text.eligible ? "eligible" : `excluded (${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "reason not recorded"})`}
                </Fact>
              </>
            )}
            {message && <Fact k="Row">{message.rowIndex}</Fact>}
            {!message && row && (row.kind === "image" || row.kind === "record") && row.timestamp?.utc && (
              <Fact k="Time">
                <When t={row.timestamp} tz={tz} />
              </Fact>
            )}
            {!message && row && (
              <Fact k="SHA-256">
                <span className={s.mono}>{row.file_sha256}</span>
              </Fact>
            )}
          </dl>
          {status}
          {outside && (
            <p className={s.outside} data-state="outside">
              Outside the current filters
              {onClear && (
                <Button small variant="ghost" onClick={onClear}>
                  Clear filters
                </Button>
              )}
            </p>
          )}
          <div className={s.goto} role="group" aria-label="Go to">
            <Button small variant="ghost" icon="filter" onClick={() => onPivot("source")}>
              Show in source
            </Button>
            {/* M1: the stored lines a WhatsApp message came from (Evidence > Import check). */}
            {message && files.find((f) => f.file_id === message.fileId)?.preview.format === "whatsapp" && (
              <ButtonLink small variant="ghost" icon="external" href={`/case/${caseId}${caseHash({ tab: "imports", scope: EMPTY_SCOPE, params: { ie: message.fileId, m: `${message.fileId}.${message.parseRevision}.${message.rowIndex}` } })}`}>
                Original lines
              </ButtonLink>
            )}
            {/* RP11: the Timeline places every evidence type, so any item opens there. */}
            {tab !== "timeline" && (
              <Button small variant="ghost" icon="timeline" onClick={() => onPivot("timeline")}>
                In Timeline
              </Button>
            )}
            {kind === "message" && tab !== "communications" && (
              <Button small variant="ghost" icon="connections" onClick={() => onPivot("communications")}>
                In Communications
              </Button>
            )}
            {onFindMatches && (
              <Button small variant="ghost" icon="compare" onClick={onFindMatches} title="Reuse search for this message across the scope. Algorithmic candidate.">
                Find matches for this message
              </Button>
            )}
          </div>
        </div>

        {extra}

        {(message || row) && (
          <InspectorSection
            id="content"
            title={message ? "Message text" : k.name}
            collapsible
            help={help("Content", SECTION_HELP.content)}
            testId="inspector-content"
          >
            {message && <MessageContent opened={opened} onOpen={onOpen} marks={mentions.marks} />}
            {!message && row?.kind === "image" && <ImageView key={rowKey} caseId={caseId} row={row} openSignal={openSignal} />}
            {!message && row?.kind === "record" && <RecordView key={rowKey} caseId={caseId} row={row} openSignal={openSignal} />}
            {!message && row?.kind === "audio" && (
              <>
                <AudioOriginal key={rowKey} caseId={caseId} row={row} />
                <a href={`/case/${caseId}${caseHash({ tab: "media", scope: { ...EMPTY_SCOPE, fileIds: [row.ref.file_id] }, params: { mt: "audio", x: artifactParam(row.ref) } })}`}>
                  Open in Multimedia examination: Audio
                </a>
              </>
            )}
            {!message && row && row.kind !== "image" && row.kind !== "record" && row.kind !== "audio" && <FileContent row={row} />}
          </InspectorSection>
        )}

        {row && (row.kind === "record" || xml) && (
          <InspectorSection id="identifiers" title="Parsed identifiers" collapsible help={help("Parsed identifiers", SECTION_HELP.identifiers)}>
            <ParsedIdentifiers key={`ids-${rowKey}`} caseId={caseId} row={row} />
          </InspectorSection>
        )}

        {searchId && row && ocr && (
          <InspectorSection id="search" title="Search matches" collapsible help={help("Search matches", SECTION_HELP.search)}>
            <SearchHitDetail key={row.artifact_id} row={row} region={ocr.index} onRegion={ocr.onPick} />
          </InspectorSection>
        )}

        {message && (
          <InspectorSection id="thread" title="Thread" collapsible help={help("Thread", SECTION_HELP.thread)}>
            <ThreadSection caseId={caseId} message={message} tz={tz} />
          </InspectorSection>
        )}

        {message && (
          <InspectorSection id="mentions" title="Mentions" collapsible help={help("Mentions", SECTION_HELP.mentions)}>
            {opened?.status === "shown" ? (
              <MentionsSection caseId={caseId} state={mentions} />
            ) : (
              <p className={s.hint}>Open the message to list its mentions.</p>
            )}
          </InspectorSection>
        )}

        {/* Not collapsible: the review toolbar's keys (t, n) put the focus in this section. */}
        {row && (
          <InspectorSection id="review" title="Review" help={help("Review", SECTION_HELP.review)}>
            <ReviewDetail
              key={row.artifact_id}
              caseId={caseId}
              row={row}
              searchId={searchId ?? null}
              viewed={opened?.status === "shown" && message ? opened.view : null}
            />
          </InspectorSection>
        )}

        {row && hasChecks && (
          <InspectorSection id="file-checks" title="File checks" collapsible help={help("File checks", SECTION_HELP.fileChecks)}>
            <FileCheckDetail row={row} />
          </InspectorSection>
        )}

        {row && examination && (
          <InspectorSection
            id="examination"
            title="Examination tools"
            collapsible
            help={help("Examination tools", SECTION_HELP.examination)}
            actions={
              !inspector.wide && (sqlite || row.kind === "video") ? (
                <Button small variant="ghost" icon="widen" onClick={() => inspector.setWide(true)}>
                  Widen
                </Button>
              ) : undefined
            }
          >
            {row.kind === "record" && <SectorCheck key={row.ref.file_id} caseId={caseId} row={row} sources={sources} />}
            {row.kind === "video" && <VideoTiming key={rowKey} caseId={caseId} row={row} />}
            {xml && <ParserCompare key={rowKey} caseId={caseId} fileId={row.ref.file_id} />}
            {sqlite && <SqliteInspect key={rowKey} caseId={caseId} fileId={row.ref.file_id} filename={name} sources={sources} />}
          </InspectorSection>
        )}

        {row && redactKind(row) && (
          <InspectorSection id="redaction" title="Redaction" collapsible help={help("Redaction", SECTION_HELP.redaction)}>
            <RedactPanel key={`redact:${row.artifact_id}`} caseId={caseId} row={row} />
          </InspectorSection>
        )}

        {row && (
          <InspectorSection id="xcase" title="Seen in other cases" collapsible help={help("Seen in other cases", SECTION_HELP.xcase)}>
            <SeenInOtherCases key={`xcase-${rowKey}`} caseId={caseId} artifactRef={row.ref} />
          </InspectorSection>
        )}

        {row && (
          <InspectorSection id="hypotheses" title="Hypotheses" collapsible help={help("Hypotheses", SECTION_HELP.hypotheses)}>
            <LinkToHypothesis key={`link-${rowKey}`} caseId={caseId} artifactRef={row.ref} />
          </InspectorSection>
        )}

        {(row || message) && (
          <InspectorSection id="custody" title="Custody" collapsible help={help("Custody", SECTION_HELP.custody)}>
            <CustodySection key={`custody-${row?.ref.file_id ?? message?.fileId}`} caseId={caseId} fileId={row?.ref.file_id ?? message?.fileId ?? ""} tz={tz} />
          </InspectorSection>
        )}
      </div>
    </Inspector>
  );
}

