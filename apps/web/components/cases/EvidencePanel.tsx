"use client";

// The case's evidence as one artifact table (RP03), read from GET /v1/cases/{id}/artifacts:
// metadata only. Messages (exhibit, account label, time and its basis, replies) are exactly the
// /evidence/events rows; a mixed case adds device-log records, images and unsupported files.
// Dated rows are in time order; rows with no UTC time (undated messages, device-local record
// times, images, unsupported files) sit apart. Content is fetched only when the examiner asks,
// through the audited routes (message view, record view, image content), and is dropped on the
// next selection. The selection is the workspace's shared scope (exhibits, accounts, days in the
// display zone, evidence types) plus one message ref (`m`) or one artifact (`x`), kept in the URL
// hash by the Case View: never a label, value or any text.
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import {
  artifactParam,
  artifactsApi,
  type ArtifactFacets,
  type ArtifactRef,
  type ArtifactRow,
  type ArtifactsPage,
  type FieldName,
} from "@/lib/api/artifacts";
import type { EvidenceEventsPage } from "@/lib/api/types";
import {
  fmtDay,
  fmtTime,
  scopeBounds,
  zoneName,
  type ArtifactKindParam,
  type CaseTab,
} from "@/lib/caseScope";
import {
  messageParam,
  parseRef,
  refParam,
  sameRef,
  type EvidenceSelection,
  type SelectedRef,
} from "@/lib/evidenceView";
import s from "@/components/workspace/workspace.module.css";
import a from "./artifacts.module.css";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import mo from "./modules.module.css";
import { ArtifactDetail, type Pivot } from "./ArtifactDetail";
import { RedactPanel } from "./RedactPanel";
import {
  ArtifactTable,
  rowKey,
  type ArtifactColumn,
  type RowGroup,
} from "./ArtifactTable";
import type { Opened } from "./EvidenceDetail";
import { ExportSelected, type ExportChoice } from "./ExportSelected";
import { ExhibitBuilder, type ExhibitResult } from "./ExhibitBuilder";
import { LocationView } from "./LocationView";
import { MediaGallery } from "./MediaGallery";
import { EXCLUDED, REPLY } from "./evidenceText";
import { useCaseSearch } from "./useCaseSearch";
import { useWorkspace } from "./workspace";
import type {
  ReviewBulkRequest,
  ReviewItemState,
  ReviewRangeScope,
  ReviewStateFilter,
} from "@/lib/api/review";
import { ReviewDetail } from "./ReviewDetail";
import { useReview } from "./ReviewToolbar";
import rv from "./review.module.css";
import xb from "./exhibit.module.css";
import type { ExhibitSelection } from "@/lib/api/exhibit";
import {
  boundingRegion,
  SearchHitDetail,
  searchColumns,
  SearchUnavailable,
  withRegion,
} from "./searchColumns";
import type { RowHits } from "@/lib/api/search";
import sr from "./search.module.css";
import { onHashSetsChanged } from "@/lib/api/fileChecks";
import {
  FileCheckDetail,
  fileCheckColumn,
  fileCheckNotes,
  fileCheckFilters,
  useHasFileFindings,
  useRowChecks,
} from "./FileChecks";

const PAGE = 50;

const SOURCE_PROBLEM: Record<string, string> = {
  source_missing: "is missing",
  source_inaccessible: "can’t be opened",
  source_changed: "changed on disk since it was added",
  source_unreadable: "can’t be read",
};

const NO_TIME: Record<string, string> = {
  unreadable: "time unreadable",
  absent: "no time",
};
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
const KIND_SHORT: Record<string, string> = {
  message: "Message",
  record: "Record",
  image: "Image",
  document: "Document",
  video: "Video",
  audio: "Audio",
  unsupported: "File",
};
/** The kind an `x` locator key names (`w`, a whole file, is left to the listing). */
const WANTED_KIND: Record<string, ArtifactKindParam> = {
  m: "message",
  r: "record",
  i: "image",
  p: "document",
  v: "video",
  a: "audio",
};
const FIELD_NAME: Record<FieldName, string> = {
  time: "Time",
  account: "Account",
  conversation: "Conversation",
  native_id: "Native id",
  reply: "Reply",
  text: "Text",
  dimensions: "Pixel size",
  location: "Location",
  pages: "Pages",
  streams: "Streams",
};

type Part = { rows: ArtifactRow[]; n: number; next: string | null };
type Loaded = {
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
};
/** RP05: the table's review filters (URL keys rv, bm, tg). */
type ReviewQuery = {
  reviewStates: ReviewStateFilter[];
  bookmarked: boolean;
  tagId?: string;
  mention?: string;
  fileChecks: string[];
};
type State =
  | { kind: "loading" }
  | { kind: "ready"; data: Loaded }
  | { kind: "stale" }
  | { kind: "expired" }
  | { kind: "unavailable"; message: string }
  | { kind: "search"; code: string }
  | { kind: "error"; message: string };

const count = (d: EvidenceEventsPage["coverage"], name: string) =>
  d.coverage.find((c) => c.name === name)?.count ?? 0;
const keyOf = (r: SelectedRef) =>
  `${r.fileId}.${r.parseRevision}.${r.rowIndex}`;

/** The facets of the dated and the undated halves of one scope, as one (they never overlap). */
function mergeFacets(x: ArtifactFacets, y: ArtifactFacets): ArtifactFacets {
  const sum = <K extends string>(p: Record<K, number>, q: Record<K, number>) =>
    Object.fromEntries(
      Object.keys(p).map((k) => [k, p[k as K] + q[k as K]]),
    ) as Record<K, number>;
  const byKind = new Map<string, number>();
  for (const k of [...x.kinds, ...y.kinds])
    byKind.set(k.kind, (byKind.get(k.kind) ?? 0) + k.n_rows);
  return {
    n_exhibits: new Set([...x.exhibits, ...y.exhibits].map((r) => r.file_id))
      .size,
    n_rows: x.n_rows + y.n_rows,
    kinds: [...byKind].map(([kind, n_rows]) => ({
      kind: kind as ArtifactRow["kind"],
      n_rows,
    })),
    exhibits: [...x.exhibits, ...y.exhibits],
    time: [...x.time, ...y.time],
    provided: sum(x.provided, y.provided),
    missing: sum(x.missing, y.missing),
    unsupported: sum(x.unsupported, y.unsupported),
  };
}

/** An artifacts-route failure as a panel state. */
function failure(err: unknown): State {
  if (err instanceof ApiError) {
    if (err.code?.startsWith("search_"))
      return { kind: "search", code: err.code };
    if (err.code === "snapshot_changed") return { kind: "stale" };
    if (err.status === 404) return { kind: "expired" };
    if (err.code === "source_unavailable")
      return { kind: "unavailable", message: err.message };
  }
  return {
    kind: "error",
    message: errorText(
      err,
      "The evidence could not be read. Is the Ryuzaki service running?",
    ),
  };
}

/** A message-view failure in plain words. */
function viewFailure(err: unknown): string {
  if (!(err instanceof ApiError))
    return errorText(err, "The message could not be opened.");
  if (err.code === "revision_incompatible")
    return "This exhibit changed since the list was read: the message can’t be opened.";
  if (err.code === "source_unavailable")
    return "This message’s exhibit can’t be read now.";
  if (err.code === "ref_not_found") return "No message has this reference.";
  return errorText(err, "The message could not be opened.");
}

/** The review toolbar's ticked rows, as the export and the exhibit builder take them. */
type Ticked = {
  count: number;
  picked:
    | { items: ArtifactRef[] }
    | { range: NonNullable<ReviewBulkRequest["range"]> }
    | null;
};

/** What can be exported from the panel: the message coverage result shown in the tiles (its exact
 *  scope and id, so a changed case reads unavailable rather than recomputed), and the rows ticked
 *  in the table (listed or a Shift-range, resolved by the server) or, with none ticked, the item
 *  open in the detail pane, as the exhibit builder does. With neither, that choice is disabled. */
function exportChoices(
  coverage: EvidenceEventsPage["coverage"],
  selected: ArtifactRow | null,
  ticked?: Ticked,
  snapshotId?: string,
): ExportChoice[] {
  const sc = coverage.scope;
  const out: ExportChoice[] = [
    {
      key: `coverage:${coverage.result_id}`,
      label: "Coverage of this selection",
      item: {
        kind: "coverage",
        scope: {
          file_ids: sc.file_ids,
          account_refs: sc.account_refs,
          start: sc.start,
          end: sc.end,
        },
        undated: sc.undated,
        result_id: coverage.result_id,
      },
    },
  ];
  if (!ticked) return out;
  if (ticked.count > 0 && ticked.picked && snapshotId) {
    const n = ticked.count;
    out.push({
      key: `ticked:${n}:${JSON.stringify(ticked.picked).length}`,
      label: `Ticked rows (${n.toLocaleString("en-GB")}), metadata only`,
      item: { kind: "selection", snapshot_id: snapshotId, ...ticked.picked },
    });
    return out;
  }
  const ref = selected?.event?.ref;
  if (ref) {
    out.push({
      key: `message:${ref.file_id}.${ref.parse_revision}.${ref.row_index}`,
      label: `The open message, ${ref.file_id} row ${ref.row_index}`,
      item: { kind: "message", ref },
    });
  } else if (selected && snapshotId) {
    out.push({
      key: `open:${selected.artifact_id}`,
      label: `The open item, ${selected.ref.file_id} ${itemText(selected)}`,
      item: {
        kind: "selection",
        snapshot_id: snapshotId,
        items: [selected.ref],
      },
    });
  } else {
    out.push({
      key: "ticked:none",
      label: "Ticked rows",
      item: null,
      disabledReason:
        "Nothing ticked: tick rows in the table, or open an item, to export it.",
    });
  }
  return out;
}

/** The notes of a row: message flags as before; what a record, image or file has or lacks. */
function rowFlags(r: ArtifactRow): string[] {
  const ev = r.event;
  if (ev)
    return [
      ev.timestamp.status === "assumed" ? "time assumed" : null,
      ev.timestamp.status === "unknown"
        ? (NO_TIME[ev.timestamp.reason ?? ""] ?? "no time")
        : null,
      ev.reply ? REPLY[ev.reply.status] : null,
      ev.text.eligible
        ? null
        : `not scored: ${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "excluded"}`,
    ].filter((x): x is string => !!x);
  if (r.kind === "record")
    return [
      r.native_id ? `id ${r.native_id}` : "no id",
      r.native_id_status === "duplicate" ? "id repeated" : null,
      RECORD_TIME[r.time_status] ?? null,
    ].filter((x): x is string => !!x);
  if (r.dimensions)
    return [
      `${r.dimensions.width} × ${r.dimensions.height} px`,
      IMAGE_TIME[r.time_status] ?? "no EXIF time",
    ];
  return ["not read"];
}

function itemText(r: ArtifactRow): string {
  const l = r.ref.locator;
  if (l.kind === "message") return String(l.row_index);
  if (l.kind === "record") return `record ${l.record_index}`;
  if (l.kind === "image") return "image";
  return "file";
}

function columns(
  tz: string,
  mixed: boolean,
  undated: boolean,
  noteExtra?: (r: ArtifactRow, lead: boolean) => ReactNode,
): ArtifactColumn[] {
  const cols: ArtifactColumn[] = [
    {
      key: "time",
      head: undated ? "Time" : `Time (${zoneName(tz)})`,
      cell: (r) => (r.timestamp?.utc ? fmtTime(r.timestamp.utc, tz) : "–"),
      className: mo.cTime,
    },
    {
      key: "exhibit",
      head: mixed ? "Exhibit · item" : "Exhibit · row",
      cell: (r) => (
        <>
          <span className={v.ex}>{r.ref.file_id}</span>{" "}
          <span className={mo.small}>{itemText(r)}</span>
        </>
      ),
      className: mo.cItem,
    },
  ];
  if (mixed)
    cols.push({
      key: "type",
      head: "Type",
      cell: (r) => KIND_SHORT[r.kind] ?? r.kind,
      className: a.kind,
    });
  cols.push(
    {
      key: "account",
      head: "Account",
      cell: (r) => r.account_label ?? "–",
      className: mo.cWho,
    },
    {
      key: "conversation",
      head: "Conversation",
      cell: (r) => r.event?.native_conversation_id ?? "–",
      className: mo.cConv,
      title: (r) => r.event?.native_conversation_id ?? undefined,
    },
    {
      key: "notes",
      head: "Notes",
      className: mo.cNotes,
      // Plain muted text, one note after another with a dot between (owner decision, full-site
      // review: no grey chips). A screen reader hears each note apart: the dot is hidden from it
      // and a semicolon, not shown, separates the notes instead.
      cell: (r) => {
        const flags = rowFlags(r);
        return (
          <span className={e.notes}>
            {flags.map((f, i) => (
              <Fragment key={f}>
                {i > 0 && (
                  <>
                    <span aria-hidden="true"> · </span>
                    <span className={mo.srOnly}>; </span>
                  </>
                )}
                <span>{f}</span>
              </Fragment>
            ))}
            {noteExtra?.(r, flags.length > 0)}
          </span>
        );
      },
    },
  );
  return cols;
}

/** Loads the dated and undated pages of a selection, pinned to the snapshot first read. */
function useEvidencePages(
  caseId: string,
  sel: EvidenceSelection,
  onSelect: (s: EvidenceSelection) => void,
  { epoch, rq }: { epoch: number; rq: ReviewQuery },
) {
  const searchId = useWorkspace().loc.params.s ?? null;
  const [state, setState] = useState<State>({ kind: "loading" });
  const [note, setNote] = useState("");
  const [reload, setReload] = useState(0);
  /** The snapshot this list was read from: every later request pins it (409 when it changed). */
  const snapshot = useRef<string | null>(null);
  const selRef = useRef(sel);
  selRef.current = sel;
  const rqRef = useRef(rq);
  rqRef.current = rq;
  const reviewKey = JSON.stringify(rq);
  const searchRef = useRef(searchId);
  searchRef.current = searchId;
  const badDates = !!(sel.from && sel.to && sel.from > sel.to);
  const fileKey = sel.fileIds.join(",");
  const accountKey = sel.accountRefs.join(",");
  const kindKey = sel.kinds.join(",");
  const query = useCallback(
    (part: "dated" | "undated", cursor?: string) => ({
      fileIds: selRef.current.fileIds,
      accountRefs: selRef.current.accountRefs,
      kinds: selRef.current.kinds,
      ...rqRef.current,
      ...scopeBounds(selRef.current),
      undated: part === "dated" ? ("exclude" as const) : ("only" as const),
      limit: PAGE,
      cursor,
      snapshotId: snapshot.current ?? undefined,
      searchId: searchRef.current ?? undefined,
    }),
    [],
  );

  useEffect(() => {
    if (badDates) return;
    const run = { live: true };
    setState((st) => (st.kind === "ready" ? st : { kind: "loading" }));
    Promise.all([
      artifactsApi.page(caseId, query("dated")),
      artifactsApi.page(caseId, query("undated")),
    ])
      .then(([dated, undated]) => {
        if (!run.live) return;
        if (dated.snapshot.snapshot_id !== undated.snapshot.snapshot_id)
          return setState({ kind: "stale" });
        snapshot.current = dated.snapshot.snapshot_id;
        setState({
          kind: "ready",
          data: {
            snapshot: dated.snapshot,
            sources: dated.sources,
            dated: {
              rows: dated.rows,
              n: dated.n_in_scope,
              next: dated.next_cursor ?? null,
            },
            undated: {
              rows: undated.rows,
              n: undated.n_in_scope,
              next: undated.next_cursor ?? null,
            },
            facets: mergeFacets(dated.facets, undated.facets),
            coverage: dated.message_coverage,
            review: [
              ...(dated.review?.items ?? []),
              ...(undated.review?.items ?? []),
            ],
            hits: searchId
              ? new Map(
                  [
                    ...(dated.search?.rows ?? []),
                    ...(undated.search?.rows ?? []),
                  ].map((h) => [h.artifact_id, h]),
                )
              : null,
          },
        });
      })
      .catch((err: unknown) => {
        if (!run.live) return;
        // A selection that no longer exists (from an older reload): drop it and read again.
        if (err instanceof ApiError && err.code === "unknown_account_ref") {
          setNote(
            "A selected account is not in these exhibits any more: the account filter was cleared.",
          );
          return onSelect({ ...selRef.current, accountRefs: [] });
        }
        if (err instanceof ApiError && err.code === "unknown_file") {
          setNote(
            "A selected exhibit is not in the case any more: the exhibit filter was cleared.",
          );
          return onSelect({ ...selRef.current, fileIds: [], accountRefs: [] });
        }
        setState(failure(err));
      });
    return () => {
      run.live = false;
    };
    // The selection's values, not its identity, decide a new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    caseId,
    fileKey,
    accountKey,
    kindKey,
    sel.from,
    sel.to,
    sel.tz,
    reload,
    badDates,
    searchId,
    reviewKey,
  ]);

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
  /** The next page of the dated (or the undated) rows. */
  const more = async (part: "dated" | "undated" = "dated") => {
    const st = stateRef.current;
    if (st.kind !== "ready" || !st.data[part].next) return;
    const data = st.data;
    try {
      const p = await artifactsApi.page(
        caseId,
        query(part, data[part].next ?? undefined),
      );
      const cur =
        stateRef.current.kind === "ready" ? stateRef.current.data : data;
      const hits = cur.hits
        ? new Map([
            ...cur.hits,
            ...(p.search?.rows ?? []).map((h) => [h.artifact_id, h] as const),
          ])
        : null;
      setState({
        kind: "ready",
        data: {
          ...cur,
          hits,
          review: [...cur.review, ...(p.review?.items ?? [])],
          [part]: {
            ...cur[part],
            rows: [...cur[part].rows, ...p.rows],
            next: p.next_cursor ?? null,
          },
        },
      });
    } catch (err) {
      setState(failure(err));
    }
  };

  /** Forget the pinned snapshot and read again (after a stale list or a new exhibit). */
  const reset = () => {
    snapshot.current = null;
    setState({ kind: "loading" });
    setReload((n) => n + 1);
  };

  return { state, note, setNote, more, reset };
}

function StateNote({
  state,
  onRefresh,
}: {
  state: State;
  onRefresh: () => void;
}) {
  if (state.kind === "loading")
    return <p className={e.state}>Reading the exhibits…</p>;
  if (state.kind === "expired")
    return (
      <div className={e.state} data-state="expired">
        <b>This case is no longer available.</b>
        <span>It was deleted or its retention period ended.</span>
      </div>
    );
  if (state.kind === "stale")
    return (
      <div className={e.state} data-state="stale" role="alert">
        <b>The exhibits changed since this list was read.</b>
        <span>Nothing from the earlier list is mixed with the new one.</span>
        <button type="button" className={e.action} onClick={onRefresh}>
          Read the current exhibits
        </button>
      </div>
    );
  if (state.kind === "unavailable")
    return (
      <div className={e.state} data-state="unavailable" role="alert">
        <b>No selected exhibit can be read.</b>
        <span>{state.message}</span>
      </div>
    );
  if (state.kind === "search") return <SearchUnavailable code={state.code} />;
  if (state.kind === "error")
    return (
      <div className={e.state} data-state="error" role="alert">
        <b>The evidence could not be read.</b>
        <span>{state.message}</span>
        <button type="button" className={e.action} onClick={onRefresh}>
          Try again
        </button>
      </div>
    );
  return null;
}

/** Field coverage over the whole selection: for each field, rows that have it, rows whose reader
 *  reads it but that lack it, and rows whose reader can't read it (the three add up to the rows). */
function FieldCoverage({ facets }: { facets: ArtifactFacets }) {
  const names = Object.keys(FIELD_NAME) as FieldName[];
  return (
    <details className={a.fields}>
      <summary>Fields in this selection</summary>
      <table className={a.fieldTable} aria-label="Fields in this selection">
        <thead>
          <tr>
            <th scope="col">Field</th>
            <th scope="col">Has it</th>
            <th scope="col">Missing</th>
            <th scope="col">Not read by its reader</th>
          </tr>
        </thead>
        <tbody>
          {names.map((n) => (
            <tr key={n} data-field={n}>
              <td>{FIELD_NAME[n]}</td>
              <td>{facets.provided[n]}</td>
              <td>{facets.missing[n]}</td>
              <td>{facets.unsupported[n]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

export function EvidencePanel() {
  const {
    caseData,
    loc,
    go,
    epoch,
    refresh: refreshCase,
    manifest,
    accounts,
  } = useWorkspace();
  const caseId = caseData.case_id;
  const sel = useMemo<EvidenceSelection>(
    () => ({ ...loc.scope, message: parseRef(loc.params.m) }),
    [loc],
  );
  const wantedX = sel.message ? null : (loc.params.x ?? null);
  const onSelect = useCallback(
    (next: EvidenceSelection, x?: string) => {
      const { message, ...scope } = next;
      const merge = { m: refParam(message), x };
      const moved = JSON.stringify(scope) !== JSON.stringify(loc.scope);
      if (moved) go({ scope, merge });
      else go({ merge });
    },
    [go, loc.scope],
  );
  const rq = useMemo<ReviewQuery>(
    () => ({
      reviewStates: (loc.params.rv ?? "")
        .split(",")
        .filter(Boolean) as ReviewStateFilter[],
      bookmarked: loc.params.bm === "1",
      tagId: loc.params.tg,
      mention: loc.params.mn,
      fileChecks: fileCheckFilters(loc.params.fc),
    }),
    [loc.params.rv, loc.params.bm, loc.params.tg, loc.params.mn, loc.params.fc],
  );
  const searchId = loc.params.s ?? null;
  const pages = useEvidencePages(caseId, sel, onSelect, { epoch, rq });
  const [ocrPick, setOcrPick] = useState({ key: "", i: 0 });
  const { state, setNote } = pages;
  // file-triage: a hash set imported or removed changes what the `fc` filter admits.
  const resetPages = useRef(pages.reset);
  resetPages.current = pages.reset;
  useEffect(
    () =>
      onHashSetsChanged(() =>
        loc.params.fc ? resetPages.current() : undefined,
      ),
    [loc.params.fc],
  );
  const [opened, setOpened] = useState<Opened | null>(null);
  const [openReq, setOpenReq] = useState<{ key: string; n: number } | null>(
    null,
  );
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>());
  const data = state.kind === "ready" ? state.data : null;
  const others = (manifest?.exhibits ?? []).filter(
    (x) => x.artifact_kind !== "message",
  );
  const mixed =
    others.length > 0 || !!data?.sources.some((x) => x.kind !== "message");
  // The list's views (the `vw` key; absent = Table). A view is offered when the case has evidence
  // for it: Gallery when it has an image exhibit (RP07), Map when a reader provides location (RP08).
  const hasLocations = others.some((x) =>
    x.capabilities.fields.some(
      (f) => f.name === "location" && f.status === "provided",
    ),
  );
  const hasImageExhibits = others.some((x) => x.artifact_kind === "image");
  const views = [
    { key: "table", label: "Table", on: true },
    { key: "gallery", label: "Gallery", on: hasImageExhibits },
    { key: "map", label: "Map", on: hasLocations },
  ].filter((x) => x.on);
  const view = views.find((x) => x.key === loc.params.vw)?.key ?? "table";

  // A restored message ref whose exhibit revision is gone is dropped, with a note.
  useEffect(() => {
    const m = sel.message;
    if (!data || !m) return;
    if (
      !data.snapshot.sources.some(
        (x) => x.file_id === m.fileId && x.parse_revision === m.parseRevision,
      )
    ) {
      setNote(
        `The selected message came from an earlier version of ${m.fileId}, so it can’t be opened now.`,
      );
      onSelect({ ...sel, message: null });
    }
  }, [data, sel, onSelect, setNote]);

  const all = useMemo(
    () => (data ? [...data.dated.rows, ...data.undated.rows] : []),
    [data],
  );

  const open = useCallback(
    async (m: SelectedRef) => {
      const src = data?.snapshot.sources.find(
        (x) => x.file_id === m.fileId && x.parse_revision === m.parseRevision,
      );
      if (!src) return;
      const key = keyOf(m);
      setOpened({ key, status: "loading" });
      try {
        const view = await api.evidenceMessage(caseId, {
          case_id: caseId,
          file_id: m.fileId,
          file_sha256: src.file_sha256,
          parse_revision: m.parseRevision,
          row_index: m.rowIndex,
        });
        setOpened({ key, status: "shown", view });
      } catch (err) {
        setOpened({ key, status: "failed", message: viewFailure(err) });
      }
    },
    [caseId, data],
  );

  const isCurrent = useCallback(
    (r: ArtifactRow) =>
      r.event
        ? sameRef(sel.message, r.event.ref)
        : !!wantedX && rowKey(r) === wantedX,
    [sel.message, wantedX],
  );

  const choose = (r: ArtifactRow, focus = false): SelectedRef | null => {
    setOpened(null);
    setOpenReq(null);
    const ev = r.event;
    const m = ev
      ? {
          fileId: ev.ref.file_id,
          parseRevision: ev.ref.parse_revision,
          rowIndex: ev.ref.row_index,
        }
      : null;
    onSelect({ ...sel, message: m }, m ? undefined : artifactParam(r.ref));
    if (focus) rowRefs.current.get(rowKey(r))?.focus();
    return m;
  };

  const enter = (r: ArtifactRow) => {
    const m = choose(r);
    if (m) return void open(m);
    setOpenReq((o) => ({ key: rowKey(r), n: (o?.n ?? 0) + 1 }));
  };

  const onRowKey = (k: KeyboardEvent<HTMLTableRowElement>, i: number) => {
    if (review.onRowKey(k, i)) return;
    const to = {
      ArrowDown: i + 1,
      ArrowUp: i - 1,
      Home: 0,
      End: all.length - 1,
    }[k.key];
    const here = all[i];
    if (to !== undefined) {
      k.preventDefault();
      const target = all[Math.max(0, Math.min(all.length - 1, to))];
      if (target) choose(target, true);
    } else if (k.key === " " && here) {
      k.preventDefault();
      choose(here);
    } else if (k.key === "Enter" && here) {
      k.preventDefault();
      enter(here);
    }
  };

  const refresh = async () => {
    setOpened(null);
    setOpenReq(null);
    await refreshCase();
    pages.reset();
  };

  const selected = all.find(isCurrent) ?? null;

  // RP05: selection, review columns, toolbar and shortcuts. Positions are in the table's whole
  // order (dated rows, then undated ones), so a Shift-range over unloaded pages is exact.
  const posOf = useMemo(() => {
    const at = new Map<string, number>();
    if (data) {
      data.dated.rows.forEach((r, i) => at.set(r.artifact_id, i));
      data.undated.rows.forEach((r, j) =>
        at.set(r.artifact_id, data.dated.n + j),
      );
    }
    return (r: ArtifactRow) => at.get(r.artifact_id) ?? null;
  }, [data]);
  const bounds = scopeBounds(sel);
  const rangeScope: ReviewRangeScope = {
    file_ids: sel.fileIds,
    account_refs: sel.accountRefs,
    start: bounds.start,
    end: bounds.end,
    undated: "include",
    kinds: sel.kinds,
    has: [],
    lacks: [],
    review_states: rq.reviewStates,
    bookmarked: rq.bookmarked,
    tag_id: rq.tagId,
    search_id: searchId,
    mention: rq.mention ?? null,
    file_checks: rq.fileChecks as ReviewRangeScope["file_checks"],
  };
  const review = useReview({
    caseId,
    rows: all,
    posOf,
    rangeScope,
    snapshotId: data?.snapshot.snapshot_id ?? null,
    pageItems: data?.review ?? [],
    current: selected,
    choose: (r, focus) => choose(r, focus),
    op: loc.params.op ?? null,
    setOp: (op) => go({ merge: { op } }),
    searchId,
    scopeKey: JSON.stringify([
      sel.fileIds,
      sel.accountRefs,
      sel.kinds,
      sel.from,
      sel.to,
      rq,
      searchId,
    ]),
    actions: (
      <button type="button" className={rv.btn} onClick={() => buildExhibit()}>
        Build exhibit
      </button>
    ),
  });
  // RP09: the exhibit builder, from the toolbar (the selection) or the Export area (the
  // selection, else the current item).
  const [exhibit, setExhibit] = useState<ExhibitSelection | null>(null);
  const buildExhibit = () => {
    const snap = data?.snapshot.snapshot_id;
    const picked =
      review.picked() ?? (selected ? { items: [selected.ref] } : null);
    if (!snap || !picked)
      return setNote("Select rows, or choose an item, to build an exhibit.");
    setExhibit({ snapshot_id: snap, ...picked });
  };
  const searchRun = useCaseSearch();
  const ocrHits =
    searchRun.kind === "ready" && selected
      ? searchRun.run.hits.filter(
          (h) => h.artifact_id === selected.artifact_id && h.regions?.length,
        )
      : [];
  const ocrHit =
    ocrHits[ocrPick.key === selected?.artifact_id ? ocrPick.i : 0] ?? null;
  const ocrRegion = ocrHit
    ? boundingRegion(
        (ocrHit.regions ?? []).flatMap((r) => (r.region ? [r.region] : [])),
      )
    : null;
  const wanted = sel.message ? keyOf(sel.message) : (wantedX ?? "");

  // A row picked in another module (or restored from the URL) may lie past the first page: read
  // on, page by page, until it is listed, then bring the row into the table's view. When every
  // page is read and it is not listed, it is outside the current filters.
  // Non-message rows can be dated too (RP11: an EXIF time, a device-local time read as UTC), so
  // both parts are read on; a kind or exhibit the filters leave out is outside them at once.
  const wantedKind = sel.message
    ? "message"
    : (WANTED_KIND[(wantedX ?? "").split(".")[2]?.[0] ?? ""] ?? null);
  const wantedFile = sel.message?.fileId ?? (wantedX ?? "").split(".")[0] ?? "";
  const filteredOut =
    !!wanted &&
    ((!!wantedKind &&
      sel.kinds.length > 0 &&
      !sel.kinds.includes(wantedKind)) ||
      (sel.fileIds.length > 0 && !sel.fileIds.includes(wantedFile)));
  let nextPart: "dated" | "undated" | null = null;
  if (data && !filteredOut) {
    if (data.dated.next) nextPart = "dated";
    else if (data.undated.next) nextPart = "undated";
  }
  const paging = useRef(false);
  useEffect(() => {
    if (!data || !wanted || selected || paging.current || !nextPart) return;
    if (!data.snapshot.sources.some((x) => x.file_id === wantedFile)) return;
    paging.current = true;
    void pages.more(nextPart).finally(() => {
      paging.current = false;
    });
    // `pages.more` reads the current state; the data and the wanted row decide a new page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, wanted, selected]);
  const outside = !!data && !!wanted && !selected && !nextPart;
  const shownKey = useRef("");
  useEffect(() => {
    if (!selected || shownKey.current === wanted) return;
    shownKey.current = wanted;
    const el = rowRefs.current.get(rowKey(selected));
    const box = el?.closest<HTMLElement>("[data-scroll]");
    if (!el || !box) return;
    const r = el.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    const hidden =
      r.top < Math.max(b.top + 32, 0) ||
      r.bottom > Math.min(b.bottom, window.innerHeight);
    if (hidden) el.scrollIntoView({ block: "center" });
  }, [selected, wanted]);

  /** Keep the shared scope and the selection; move to the row's source or a message module. */
  const pivot = (p: Pivot) => {
    const file =
      selected?.ref.file_id ??
      sel.message?.fileId ??
      wanted.split(".")[0] ??
      "";
    const merge = {
      m: refParam(sel.message),
      x: sel.message ? undefined : (wantedX ?? undefined),
    };
    if (p === "source") {
      // Until the account list has loaded nothing can be judged foreign: keep the filter as is
      // rather than silently dropping it (a race with the workspace's account request).
      const keep = accounts
        ? accounts.list.filter((x) => x.fileId === file).map((x) => x.ref)
        : null;
      return go({
        scope: {
          fileIds: [file],
          accountRefs: keep
            ? sel.accountRefs.filter((r) => keep.includes(r))
            : sel.accountRefs,
        },
        merge,
      });
    }
    const ref = selected?.event?.ref;
    const tab: CaseTab = p;
    go({ tab, merge: ref ? messageParam(ref) : merge }, true);
  };
  const clearFilters = () => {
    const merge = {
      m: refParam(sel.message),
      x: sel.message ? undefined : (wantedX ?? undefined),
    };
    go({
      scope: { fileIds: [], accountRefs: [], from: "", to: "", kinds: [] },
      merge,
    });
  };

  const unavailable =
    data?.sources.filter((x) => x.status === "unavailable") ?? [];
  const tabRow = Math.max(0, all.findIndex(isCurrent));
  const setRowRef = (r: ArtifactRow, el: HTMLTableRowElement | null) => {
    if (el) rowRefs.current.set(rowKey(r), el);
    else rowRefs.current.delete(rowKey(r));
  };

  /** Dated rows grouped under their day in the display zone. */
  const groups = useMemo(() => {
    const g: RowGroup[] = [];
    (data?.dated.rows ?? []).forEach((row, i) => {
      const day = fmtDay(row.timestamp?.utc ?? 0, sel.tz);
      const last = g.at(-1);
      if (last?.label === day) last.items.push({ row, i });
      else
        g.push({
          label: day,
          ariaLabel: `${mixed ? "Evidence" : "Messages"} on ${day}`,
          items: [{ row, i }],
        });
    });
    return g;
  }, [data, sel.tz, mixed]);

  const noun = mixed ? "Evidence" : "Messages";
  // RP07 gallery and RP08 map share one view toggle (the `vw` key; absent = Table).
  const gallery = view === "gallery";
  const hasExhibits = caseData.files.length + others.length > 0;
  // file-triage: a "File checks" column once the case has a type mismatch or a hash-set match.
  const rowChecks = useRowChecks();
  const fileFindings = useHasFileFindings();
  const baseColumns = (undated: boolean) => {
    // Between 1101 and 1360 px the column is hidden and Notes carries its labels (CSS).
    if (!rowChecks || !fileFindings) return columns(sel.tz, mixed, undated);
    return [
      ...columns(sel.tz, mixed, undated, fileCheckNotes(rowChecks)),
      fileCheckColumn(rowChecks),
    ];
  };
  const table = (labelledBy: string, gs: RowGroup[], undated: boolean) => (
    <ArtifactTable
      labelledBy={labelledBy}
      columns={review.columns(
        data?.hits
          ? [...baseColumns(undated), ...searchColumns(data.hits)]
          : baseColumns(undated),
      )}
      groups={gs}
      isCurrent={isCurrent}
      tabIndexAt={tabRow}
      rowRef={setRowRef}
      onPick={(r, ev: MouseEvent) => {
        review.onPick(r, ev);
        choose(r);
      }}
      onKey={onRowKey}
    />
  );

  return (
    <section className={`${v.panel} ${e.panel}`} aria-labelledby="ev-h">
      {/* The tab names the panel; the heading is kept for screen readers. */}
      <h2 id="ev-h" className={s.srOnly}>
        Evidence
      </h2>

      <p className={e.live} role="status" aria-live="polite">
        {pages.note}
      </p>

      <StateNote state={state} onRefresh={() => void refresh()} />

      {data && (
        <>
          <ol className={e.tiles} aria-label="Coverage of this selection">
            {(mixed
              ? ([
                  [data.facets.n_exhibits, "Exhibits"],
                  [data.facets.n_rows, "Items"],
                  [data.dated.n, "Dated"],
                  [data.undated.n, "Undated"],
                ] as const)
              : ([
                  [data.dated.n, "Dated"],
                  [data.undated.n, "Undated"],
                  [count(data.coverage, "timestamp_assumed"), "Time assumed"],
                  [
                    count(data.coverage, "source_rows_not_imported"),
                    "Rows not read",
                  ],
                ] as const)
            ).map(([n, name]) => (
              <li key={name}>
                <b>{n}</b>
                <span>{name}</span>
              </li>
            ))}
          </ol>

          {mixed && <FieldCoverage facets={data.facets} />}

          <ExportSelected
            caseId={caseId}
            snapshotId={data.snapshot.snapshot_id}
            choices={exportChoices(
              data.coverage,
              selected,
              { count: review.sel.count, picked: review.picked() },
              data.snapshot.snapshot_id,
            )}
            onDone={setNote}
          >
            <button
              type="button"
              className={`${e.action} ${xb.besideExport}`}
              aria-expanded={!!exhibit}
              aria-controls="exhibit-builder"
              onClick={() => buildExhibit()}
            >
              Build exhibit
            </button>
          </ExportSelected>

          {exhibit && (
            <div id="exhibit-builder">
              <ExhibitBuilder
                caseId={caseId}
                selection={exhibit}
                results={exportChoices(data.coverage, null).flatMap(
                  (c): ExhibitResult[] =>
                    c.item?.kind === "coverage" || c.item?.kind === "timeline"
                      ? [{ label: c.label, item: c.item }]
                      : [],
                )}
                onClose={() => setExhibit(null)}
                onDone={(n) => {
                  setExhibit(null);
                  setNote(n);
                }}
              />
            </div>
          )}

          {unavailable.length > 0 && (
            <p className={e.partial} data-state="partial" role="alert">
              {unavailable
                .map(
                  (x) =>
                    `${x.file_id} ${SOURCE_PROBLEM[x.reason ?? ""] ?? "can’t be read"}`,
                )
                .join("; ")}
              . Showing the other exhibits only.
            </p>
          )}

          {views.length > 1 && (
            <div
              className={`${mo.segGroup} ${a.viewToggle}`}
              role="group"
              aria-label="Evidence view"
              data-testid="evidence-view"
            >
              {views.map((x) => (
                <button
                  key={x.key}
                  type="button"
                  className={mo.seg}
                  aria-pressed={view === x.key}
                  onClick={() =>
                    go({ merge: { vw: x.key === "table" ? undefined : x.key } })
                  }
                >
                  {x.label}
                </button>
              ))}
            </div>
          )}

          {all.length || wanted || view !== "table" ? (
            <div className={mo.evBody}>
              {view === "map" ? (
                <LocationView
                  caseId={caseId}
                  scope={loc.scope}
                  snapshotId={data.snapshot.snapshot_id}
                  epoch={epoch}
                  selectedKey={wantedX}
                  onPick={(ref) =>
                    onSelect({ ...sel, message: null }, artifactParam(ref))
                  }
                />
              ) : (
                <div className={mo.evList}>
                  {review.toolbar}
                  <div className={mo.evHead}>
                    <h3 id="ev-dated">
                      {gallery ? "Images" : `${noun} in time order`}
                    </h3>
                    {!gallery && (
                      <span className={mo.muted}>
                        {data.dated.n} dated · {data.undated.n} undated (shown
                        separately) · times in {zoneName(sel.tz)}
                      </span>
                    )}
                  </div>
                  {gallery ? (
                    <MediaGallery
                      caseId={caseId}
                      scope={loc.scope}
                      snapshotId={data.snapshot.snapshot_id}
                      isCurrent={isCurrent}
                      onPick={(r) => choose(r)}
                      onEnter={enter}
                      onRefresh={() => void refresh()}
                    />
                  ) : (
                    <>
                      {data.dated.rows.length > 0 ? (
                        <div className={mo.evScroll} data-scroll>
                          {table("ev-dated", groups, false)}
                        </div>
                      ) : (
                        <p className={mo.muted}>
                          No dated {mixed ? "items" : "messages"} in this
                          selection.
                        </p>
                      )}
                      {data.dated.next && (
                        <button
                          type="button"
                          className={e.more}
                          onClick={() => void pages.more("dated")}
                        >
                          Show more ({data.dated.n - data.dated.rows.length}{" "}
                          left)
                        </button>
                      )}
                      {data.undated.rows.length > 0 && (
                        <>
                          <div className={mo.undatedHead}>
                            <h3 className={mo.evHeadTitle} id="ev-undated">
                              {mixed ? "Undated evidence" : "Undated messages"}
                            </h3>
                            <span className={mo.muted}>
                              {mixed
                                ? "No UTC time: undated messages, device times not placed on the clock, and files whose reader reads no time. They sit outside the time order and every date range. Exhibit, type and account filters still apply."
                                : "No usable time in the source, so they sit outside the time order and every date range. Exhibit and account filters still apply."}
                            </span>
                          </div>
                          <div className={mo.evScroll} data-scroll>
                            {table(
                              "ev-undated",
                              [
                                {
                                  ariaLabel: mixed
                                    ? "Undated evidence"
                                    : "Undated messages",
                                  items: data.undated.rows.map((row, j) => ({
                                    row,
                                    i: data.dated.rows.length + j,
                                  })),
                                },
                              ],
                              true,
                            )}
                          </div>
                          {data.undated.next && (
                            <button
                              type="button"
                              className={e.more}
                              onClick={() => void pages.more("undated")}
                            >
                              Show more undated (
                              {data.undated.n - data.undated.rows.length} left)
                            </button>
                          )}
                        </>
                      )}
                    </>
                  )}
                </div>
              )}
              <div
                className={searchId ? sr.side : undefined}
                style={searchId ? undefined : { display: "contents" }}
              >
                {searchId && selected && (
                  <SearchHitDetail
                    key={selected.artifact_id}
                    row={selected}
                    region={
                      ocrPick.key === selected.artifact_id ? ocrPick.i : 0
                    }
                    onRegion={(i) =>
                      setOcrPick({ key: selected.artifact_id, i })
                    }
                  />
                )}
                <ArtifactDetail
                  caseId={caseId}
                  files={caseData.files}
                  sources={data.sources}
                  tz={sel.tz}
                  message={sel.message}
                  row={searchId ? withRegion(selected, ocrRegion) : selected}
                  wanted={wantedX}
                  outside={outside}
                  opened={
                    opened && sel.message && opened.key === keyOf(sel.message)
                      ? opened
                      : null
                  }
                  openSignal={
                    selected && openReq?.key === rowKey(selected)
                      ? openReq.n
                      : 0
                  }
                  onOpen={() => sel.message && void open(sel.message)}
                  onPivot={pivot}
                  onClear={clearFilters}
                  onFindMatches={
                    sel.message
                      ? () =>
                          sel.message &&
                          go(
                            {
                              tab: "reuse",
                              merge: {
                                rr: "1",
                                ra: `${sel.message.fileId}.${sel.message.rowIndex}`,
                                rp: undefined,
                              },
                            },
                            true,
                          )
                      : undefined
                  }
                  messagesOnly={!mixed}
                  review={
                    selected && (
                      <>
                        <ReviewDetail
                          key={selected.artifact_id}
                          caseId={caseId}
                          row={selected}
                          searchId={searchId}
                          viewed={
                            opened?.status === "shown" &&
                            sel.message &&
                            opened.key === keyOf(sel.message)
                              ? opened.view
                              : null
                          }
                        />
                        <RedactPanel
                          key={`redact:${selected.artifact_id}`}
                          caseId={caseId}
                          row={selected}
                        />
                        <FileCheckDetail row={selected} />
                      </>
                    )
                  }
                />
              </div>
            </div>
          ) : (
            <p className={e.state} data-state="empty">
              {hasExhibits
                ? "Nothing in this selection."
                : "No exhibits yet. Add one to list its messages."}
            </p>
          )}
        </>
      )}
    </section>
  );
}
