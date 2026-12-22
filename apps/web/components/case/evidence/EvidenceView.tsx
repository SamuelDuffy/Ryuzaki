"use client";

// Case > Evidence: five views of the same scoped evidence (case-first-ui.md), chosen by the view
// key `vw` (absent = All artifacts, `conv` Conversations, `gallery` Media, `files` Files, `map`
// Locations). The shared scope (exhibits, accounts, dates, zone, types) is never changed by a
// view: Files and Conversations narrow the kinds in their own query only. Facets sit above the
// list, the selection count with its actions beside it (review state, tag, bookmark, export,
// exhibit package, Compare selected, Timeline and Connections pivots). Every list and search hit
// opens the same inspector (the shell's right pane). Metadata only until the examiner opens an
// item: content comes through the audited views and is dropped on the next selection. View,
// sort (`es`), conversation (`cv`) and the open item (`m`/`x`) are URL keys; ticked rows and
// scroll positions are kept in memory, so another section and Back return to the same place.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { useRouter } from "next/navigation";
import { ApiError, api, errorText } from "@/lib/api/client";
import { artifactParam, type ArtifactRef, type ArtifactRow } from "@/lib/api/artifacts";
import { reviewApi, type ReviewRangeScope, type ReviewStateFilter, type WorkspaceView } from "@/lib/api/review";
import { OperationsDrawer, UnavailableRefs, ViewsDrawer, type ViewDraft } from "@/components/cases/ReviewContinuity";
import type { ExhibitSelection } from "@/lib/api/exhibit";
import { onHashSetsChanged } from "@/lib/api/fileChecks";
import { caseHash, fmtDay, parseCaseHash, scopeBounds, zoneName, type ArtifactKindParam, type CaseParams, type CaseTab } from "@/lib/caseScope";
import { messageParam, parseRef, refKey, refParam, sameRef, type EvidenceSelection, type SelectedRef } from "@/lib/evidenceView";
import { compareDraftHref, draftProblem } from "@/lib/modules/compareDraft";
import { AvailabilityState, Button, HelpTip, Timestamp, useInspectorState, useShortcuts, type Shortcut } from "@/components/ui";
import { useWorkspace } from "@/components/cases/workspace";
import { ItemInspector, type Opened, type Pivot } from "@/components/case/inspector/ItemInspector";
import { ArtifactTable, compareValues, rowKey, type ArtifactColumn, type ArtifactSort, type RowGroup } from "@/components/cases/ArtifactTable";
import { ExportSelected, type ExportChoice } from "@/components/cases/ExportSelected";
import { ExhibitBuilder, type ExhibitResult } from "@/components/cases/ExhibitBuilder";
import { LocationView } from "@/components/cases/LocationView";
import { MediaGallery } from "@/components/cases/MediaGallery";
import { useReview, type ReviewTable } from "@/components/cases/ReviewToolbar";
import { boundingRegion, SearchUnavailable, withRegion } from "@/components/cases/searchColumns";
import { useCaseSearch } from "@/components/cases/useCaseSearch";
import { fileCheckColumn, fileCheckFilters, fileCheckNotes, useHasFileFindings, useRowChecks } from "@/components/cases/FileChecks";
import { allColumns, conversationColumns, fileColumns, itemText } from "./columns";
import { FacetBar } from "./FacetBar";
import { useEvidencePages, viewKinds, type ListFilters, type Loaded, type PagesState } from "./useEvidencePages";
import x from "./evidence.module.css";

export type ViewKey = "all" | "conv" | "gallery" | "files" | "map";
const VIEW_PARAM: Record<ViewKey, string | undefined> = { all: undefined, conv: "conv", gallery: "gallery", files: "files", map: "map" };
const VIEW_TITLE: Record<ViewKey, string> = { all: "All artifacts", conv: "Conversations", gallery: "Media", files: "Files", map: "Locations" };
const VIEW_KEYS: [string, ViewKey][] = [
  ["v a", "all"],
  ["v c", "conv"],
  ["v m", "gallery"],
  ["v f", "files"],
  ["v l", "map"],
];
/** Row keys are handled by the list itself; these entries only list them in the "?" overlay, so
 *  their `keys` never equal a key event (Enter carries a no-break space). */
const ROW_ENTER = "Enter\u00a0";
const FILE_KINDS: ArtifactKindParam[] = ["document", "video", "audio", "unsupported"];
const VIEW_OF: Partial<Record<string, ViewKey>> = { conv: "conv", gallery: "gallery", files: "files", map: "map" };
/** The kinds a view narrows its own query to (the shared scope is never changed). */
const OWN_KINDS: Partial<Record<ViewKey, ArtifactKindParam[]>> = { files: FILE_KINDS, conv: ["message"] };
const NOUN: Record<ViewKey, string> = { all: "items", conv: "messages", gallery: "items", files: "files", map: "items" };
const VIEW_HELP: Record<ViewKey, string> = {
  all: "Every artifact in the scope, one per row. Dated rows in time order, rows with no UTC time apart. Metadata only until you open an item.",
  conv: "Messages grouped by exhibit and native conversation id, as the source states them. Nothing is merged across exhibits or matched by name or time.",
  gallery: "Images in the scope as thumbnails made on this computer; each preview shown is recorded in the case history.",
  files: "Documents, video, audio and files no reader parses, with their hash and file checks. Content opens only through the audited views.",
  map: "Location points as written by their sources, on a local plane. Nothing is snapped, rounded or inferred; no map tiles are fetched.",
};
/** Conversations reads every message of the scope (metadata only) up to this many rows. */
const CONV_CAP = 5000;

/** The kind an `x` locator key names (`w`, a whole file, is left to the listing). */
const WANTED_KIND: Record<string, ArtifactKindParam> = { m: "message", r: "record", i: "image", p: "document", v: "video", a: "audio" };
const SOURCE_PROBLEM: Record<string, string> = {
  source_missing: "is missing",
  source_inaccessible: "can’t be opened",
  source_changed: "changed on disk since it was added",
  source_unreadable: "can’t be read",
};

/** In memory only: the last view of each case (restored when Evidence is entered from another
 *  section, not on Back), and each list's scroll position. */
const lastView = new Map<string, ViewKey>();
const scrollAt = new Map<string, number>();
let popped = 0;
if (typeof window !== "undefined") window.addEventListener("popstate", () => (popped = Date.now()));

const keyOf = (r: SelectedRef) => `${r.fileId}.${r.parseRevision}.${r.rowIndex}`;
const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

function viewFailure(err: unknown): string {
  if (!(err instanceof ApiError)) return errorText(err, "The message could not be opened.");
  if (err.code === "revision_incompatible") return "This exhibit changed since the list was read: the message can’t be opened.";
  if (err.code === "source_unavailable") return "This message’s exhibit can’t be read now.";
  if (err.code === "ref_not_found") return "No message has this reference.";
  return errorText(err, "The message could not be opened.");
}

/** Export choices: the coverage of the selection; the ticked rows, else the open item. */
function exportChoices(data: Loaded, selected: ArtifactRow | null, ticked: { count: number; picked: ReturnType<ReviewTable["picked"]> }): ExportChoice[] {
  const sc = data.coverage.scope;
  const snapshotId = data.snapshot.snapshot_id;
  const out: ExportChoice[] = [
    {
      key: `coverage:${data.coverage.result_id}`,
      label: "Coverage of this selection",
      item: { kind: "coverage", scope: { file_ids: sc.file_ids, account_refs: sc.account_refs, start: sc.start, end: sc.end }, undated: sc.undated, result_id: data.coverage.result_id },
    },
  ];
  if (ticked.count > 0 && ticked.picked) {
    out.push({
      key: `ticked:${ticked.count}:${JSON.stringify(ticked.picked).length}`,
      label: `Ticked rows (${ticked.count.toLocaleString("en-GB")}), metadata only`,
      item: { kind: "selection", snapshot_id: snapshotId, ...ticked.picked },
    });
    return out;
  }
  const ref = selected?.event?.ref;
  if (ref) out.push({ key: `message:${ref.file_id}.${ref.parse_revision}.${ref.row_index}`, label: `The open message, ${ref.file_id} row ${ref.row_index}`, item: { kind: "message", ref } });
  else if (selected) out.push({ key: `open:${selected.artifact_id}`, label: `The open item, ${selected.ref.file_id} ${itemText(selected)}`, item: { kind: "selection", snapshot_id: snapshotId, items: [selected.ref] } });
  else out.push({ key: "ticked:none", label: "Ticked rows", item: null, disabledReason: "Nothing ticked: tick rows in the table, or open an item, to export it." });
  return out;
}

/** The coverage of the list, as the tiles before (numbers with their names, no decoration). */
function coverageCounts(data: Loaded, mixed: boolean): [number, string][] {
  const cov = (name: string) => data.coverage.coverage.find((c) => c.name === name)?.count ?? 0;
  if (mixed)
    return [
      [data.facets.n_exhibits, "Exhibits"],
      [data.facets.n_rows, "Items"],
      [data.dated.n, "Dated"],
      [data.undated.n, "Undated"],
    ];
  return [
    [data.dated.n, "Dated"],
    [data.undated.n, "Undated"],
    [cov("timestamp_assumed"), "Time assumed"],
    [cov("source_rows_not_imported"), "Rows not read"],
  ];
}

function StateNote({ state, onRefresh }: { state: PagesState; onRefresh: () => void }) {
  if (state.kind === "loading") return <AvailabilityState kind="loading" title="Reading the exhibits…" inline />;
  if (state.kind === "expired") return <AvailabilityState kind="unavailable" title="This case is no longer available." data-state="expired">It was deleted or its retention period ended.</AvailabilityState>;
  if (state.kind === "stale")
    return (
      <AvailabilityState kind="error" title="The exhibits changed since this list was read." data-state="stale" action={{ label: "Read the current exhibits", onClick: onRefresh }}>
        Nothing from the earlier list is mixed with the new one.
      </AvailabilityState>
    );
  if (state.kind === "unavailable")
    return (
      <AvailabilityState kind="error" title="No selected exhibit can be read." data-state="unavailable">
        {state.message}
      </AvailabilityState>
    );
  if (state.kind === "search") return <SearchUnavailable code={state.code} />;
  if (state.kind === "error")
    return (
      <AvailabilityState kind="error" title="The evidence could not be read." data-state="error" action={{ label: "Try again", onClick: onRefresh }}>
        {state.message}
      </AvailabilityState>
    );
  return null;
}

/** One conversation: the messages of one exhibit sharing a native conversation id (or having
 *  none). Its URL key is the exhibit, revision and lowest row of its messages: refs only. */
type Conversation = { key: string; fileId: string; native: string | null; rows: ArtifactRow[]; accounts: Set<string>; first: string | null; last: string | null; undated: number };

const rowOf = (r: ArtifactRow) => r.event?.ref.row_index ?? 0;

function conversationsOf(rows: ArtifactRow[]): Conversation[] {
  const by = new Map<string, Conversation>();
  for (const r of rows) {
    const ev = r.event;
    if (!ev) continue;
    const id = `${r.ref.file_id}\u0000${ev.native_conversation_id ?? ""}`;
    let c = by.get(id);
    if (!c) {
      c = { key: "", fileId: r.ref.file_id, native: ev.native_conversation_id ?? null, rows: [], accounts: new Set(), first: null, last: null, undated: 0 };
      by.set(id, c);
    }
    c.rows.push(r);
    if (r.account?.account_ref) c.accounts.add(r.account.account_ref);
    const t = r.timestamp?.utc ?? null;
    if (!t) c.undated += 1;
    else {
      if (!c.first || t < c.first) c.first = t;
      if (!c.last || t > c.last) c.last = t;
    }
  }
  for (const c of by.values()) {
    const low = c.rows.reduce((a, b) => (rowOf(b) < rowOf(a) ? b : a));
    c.key = `${low.ref.file_id}.${low.ref.parse_revision}.${rowOf(low)}`;
  }
  return [...by.values()];
}

export default function EvidenceView() {
  const w = useWorkspace();
  const { caseData, loc, go, epoch, refresh: refreshCase, manifest, accounts } = w;
  const router = useRouter();
  const inspector = useInspectorState();
  const caseId = caseData.case_id;

  // ---- View ----
  const others = (manifest?.exhibits ?? []).filter((e) => e.artifact_kind !== "message");
  const vwParam = loc.params.vw;
  // Media and Locations are offered when the case has evidence for them (an image exhibit; a
  // reader that provides location). Otherwise the view falls back to All artifacts, as before.
  const hasImages = others.some((e) => e.artifact_kind === "image");
  const hasLocations = others.some((e) => e.capabilities.fields.some((f) => f.name === "location" && f.status === "provided"));
  const asked: ViewKey = VIEW_OF[vwParam ?? ""] ?? "all";
  const missing = !!manifest && ((asked === "gallery" && !hasImages) || (asked === "map" && !hasLocations));
  const view: ViewKey = missing ? "all" : asked;
  const setView = useCallback((v: ViewKey, push = true) => go({ merge: { vw: VIEW_PARAM[v], es: undefined, cv: undefined } }, push), [go]);
  // Entering Evidence from another section (not Back, not a link with a view) restores the last view.
  useEffect(() => {
    const was = lastView.get(caseId);
    if (!vwParam && was && was !== "all" && Date.now() - popped > 400) setView(was, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- on entering Evidence only
  }, []);
  useEffect(() => {
    lastView.set(caseId, view);
  }, [caseId, view]);

  // ---- Selection: the shared scope plus one message (`m`) or one artifact (`x`) ----
  const sel = useMemo<EvidenceSelection>(() => ({ ...loc.scope, message: parseRef(loc.params.m) }), [loc]);
  const wantedX = sel.message ? null : (loc.params.x ?? null);
  const onSelect = useCallback(
    (next: EvidenceSelection, xp?: string) => {
      const { message, ...scope } = next;
      const merge = { m: refParam(message), x: xp };
      if (JSON.stringify(scope) !== JSON.stringify(loc.scope)) go({ scope, merge });
      else go({ merge });
    },
    [go, loc.scope],
  );

  // ---- What the list reads ----
  const filters = useMemo<ListFilters>(
    () => ({
      reviewStates: (loc.params.rv ?? "").split(",").filter(Boolean) as ReviewStateFilter[],
      bookmarked: loc.params.bm === "1",
      tagId: loc.params.tg,
      mention: loc.params.mn,
      fileChecks: fileCheckFilters(loc.params.fc),
    }),
    [loc.params.rv, loc.params.bm, loc.params.tg, loc.params.mn, loc.params.fc],
  );
  const searchId = loc.params.s ?? null;
  const own = OWN_KINDS[view] ?? null;
  const vk = viewKinds(sel.kinds, own);
  const pages = useEvidencePages(caseId, sel, onSelect, { epoch, filters, searchId, kinds: vk.kinds, pageSize: view === "conv" ? 200 : 50, skip: vk.excluded, view });
  const { state, setNote } = pages;
  const data = state.kind === "ready" ? state.data : null;
  const resetPages = useRef(pages.reset);
  resetPages.current = pages.reset;
  useEffect(() => onHashSetsChanged(() => (loc.params.fc ? resetPages.current() : undefined)), [loc.params.fc]);

  // Conversations needs every message of the scope (metadata only): read on, page by page.
  const convLoaded = data ? data.dated.rows.length + data.undated.rows.length : 0;
  const convNeedsMore = view === "conv" && !!data && (!!data.dated.next || !!data.undated.next);
  const convCapped = convNeedsMore && convLoaded >= CONV_CAP;
  const reading = useRef(false);
  useEffect(() => {
    if (!data || !convNeedsMore || convCapped || reading.current) return;
    reading.current = true;
    void pages.more(data.dated.next ? "dated" : "undated").finally(() => {
      reading.current = false;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, convNeedsMore, convCapped]);

  const mixed = others.length > 0 || !!data?.sources.some((s) => s.kind !== "message");
  const all = useMemo(() => (data ? [...data.dated.rows, ...data.undated.rows] : []), [data]);

  // ---- The open item ----
  const [opened, setOpened] = useState<Opened | null>(null);
  const [openReq, setOpenReq] = useState<{ key: string; n: number } | null>(null);
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>());
  const isCurrent = useCallback((r: ArtifactRow) => (r.event ? sameRef(sel.message, r.event.ref) : !!wantedX && rowKey(r) === wantedX), [sel.message, wantedX]);
  const selected = all.find(isCurrent) ?? null;
  const wanted = sel.message ? keyOf(sel.message) : (wantedX ?? "");

  // A restored message ref whose exhibit revision is gone is dropped, with a note.
  useEffect(() => {
    const m = sel.message;
    if (!data || !m) return;
    if (!data.snapshot.sources.some((s) => s.file_id === m.fileId && s.parse_revision === m.parseRevision)) {
      setNote(`The selected message came from an earlier version of ${m.fileId}, so it can’t be opened now.`);
      onSelect({ ...sel, message: null });
    }
  }, [data, sel, onSelect, setNote]);

  const open = useCallback(
    async (m: SelectedRef) => {
      const src = data?.snapshot.sources.find((s) => s.file_id === m.fileId && s.parse_revision === m.parseRevision);
      if (!src) return;
      const key = keyOf(m);
      setOpened({ key, status: "loading" });
      try {
        const v = await api.evidenceMessage(caseId, { case_id: caseId, file_id: m.fileId, file_sha256: src.file_sha256, parse_revision: m.parseRevision, row_index: m.rowIndex });
        setOpened({ key, status: "shown", view: v });
      } catch (err) {
        setOpened({ key, status: "failed", message: viewFailure(err) });
      }
    },
    [caseId, data],
  );

  // A list read again unmounts the inspector: an open request must not replay on its remount
  // (it would read the audited view a second time).
  const hasData = !!data;
  useEffect(() => {
    if (hasData) return;
    setOpened(null);
    setOpenReq(null);
  }, [hasData]);

  const choose = (r: ArtifactRow, focus = false): SelectedRef | null => {
    setOpened(null);
    setOpenReq(null);
    const ev = r.event;
    const m = ev ? { fileId: ev.ref.file_id, parseRevision: ev.ref.parse_revision, rowIndex: ev.ref.row_index } : null;
    onSelect({ ...sel, message: m }, m ? undefined : artifactParam(r.ref));
    if (focus) rowRefs.current.get(rowKey(r))?.focus();
    return m;
  };
  /** Enter or double click: the inspector opens (expanded) on the item's audited view. */
  const enter = (r: ArtifactRow) => {
    inspector.setCollapsed(false);
    const m = choose(r);
    if (m) return void open(m);
    setOpenReq((o) => ({ key: rowKey(r), n: (o?.n ?? 0) + 1 }));
  };

  // ---- Conversations ----
  // Listed only once every message of the scope is read (or the cap is reached): a conversation's
  // key is its lowest row, which a later page can still lower, so a key picked from a partial
  // list would stop matching and the chosen conversation would never open.
  const convReading = convNeedsMore && !convCapped;
  const conversations = useMemo(() => (view === "conv" && !convReading ? conversationsOf(all) : []), [view, all, convReading]);
  const cv = loc.params.cv ?? null;
  const convSelected = conversations.find((c) => c.key === cv) ?? (selected?.event ? conversations.find((c) => c.rows.includes(selected)) : null) ?? null;
  const convRows = useMemo(() => {
    if (!convSelected) return [];
    return [...convSelected.rows].sort((a, b) => compareValues(a.timestamp?.utc ?? null, b.timestamp?.utc ?? null) || rowOf(a) - rowOf(b));
  }, [convSelected]);

  // ---- Sort (complete lists only: Conversations, Files when every row is read) ----
  const es = loc.params.es ?? "";
  const [sortCol = "", sortDir = ""] = es.split(".");
  const sort: ArtifactSort = sortCol && (sortDir === "asc" || sortDir === "desc") ? { column: sortCol, dir: sortDir } : null;
  const setSort = (s: ArtifactSort) => go({ merge: { es: s ? `${s.column}.${s.dir}` : undefined } });
  const complete = !!data && !data.dated.next && !data.undated.next;
  const sortable = view === "conv" || (view === "files" && complete);

  // ---- Columns ----
  const rowChecks = useRowChecks();
  const fileFindings = useHasFileFindings();
  const noteExtra = rowChecks && fileFindings ? fileCheckNotes(rowChecks) : undefined;
  const withChecks = (cols: ArtifactColumn[]) => (rowChecks && fileFindings ? [...cols, fileCheckColumn(rowChecks)] : cols);
  const hits = data?.hits ?? null;
  const sources = data?.sources ?? [];

  // The rows the table shows, in its order (selection positions follow the server's whole order).
  const listRows = view === "conv" ? convRows : all;
  const sortedRows = useMemo(() => {
    if (!sort || !sortable) return listRows;
    const cols = view === "conv" ? conversationColumns({ tz: sel.tz, hits }) : fileColumns({ tz: sel.tz, sources, hits });
    const col = cols.find((c) => c.key === sort.column);
    if (!col?.sortValue) return listRows;
    const sv = col.sortValue;
    const out = [...listRows].sort((a, b) => compareValues(sv(a), sv(b)));
    return sort.dir === "desc" ? out.reverse() : out;
  }, [listRows, sort, sortable, view, sel.tz, hits, sources]);

  // ---- Review selection, positions in the server's whole order ----
  const posOf = useMemo(() => {
    const at = new Map<string, number>();
    if (data) {
      data.dated.rows.forEach((r, i) => at.set(r.artifact_id, i));
      data.undated.rows.forEach((r, j) => at.set(r.artifact_id, data.dated.n + j));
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
    kinds: vk.kinds,
    has: [],
    lacks: [],
    review_states: filters.reviewStates,
    bookmarked: filters.bookmarked,
    tag_id: filters.tagId,
    search_id: searchId,
    mention: filters.mention ?? null,
    file_checks: filters.fileChecks as ReviewRangeScope["file_checks"],
  };
  // A list in another order than the server's (Conversations, a sorted Files list) selects listed items.
  const listed = view === "conv" || (sortable && !!sort) ? sortedRows : null;
  const [exhibit, setExhibit] = useState<ExhibitSelection | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const review = useReview({
    caseId,
    rows: sortedRows,
    posOf,
    rangeScope,
    snapshotId: data?.snapshot.snapshot_id ?? null,
    pageItems: data?.review ?? [],
    current: selected,
    choose: (r, focus) => choose(r, focus),
    op: loc.params.op ?? null,
    setOp: (op) => go({ merge: { op } }),
    searchId,
    scopeKey: JSON.stringify([view, cv, sel.fileIds, sel.accountRefs, vk.kinds, sel.from, sel.to, filters, searchId]),
    memo: view,
    listed,
    idle: <span className={`${x.selWhy} ${x.selHint}`}>Space or a checkbox ticks a row; Shift extends a range</span>,
    onReviewed: (ref) => {
      // FF10: review progress inside an open saved view moves its last reviewed position.
      const wv = loc.params.wv;
      if (wv) void reviewApi.moveView(caseId, wv, ref).catch(() => setNote("The saved view’s last position could not be recorded: the view may have been deleted."));
    },
  });

  // ---- FF10: review operations and saved workspace views ----
  const [panel, setPanel] = useState<"ops" | "views" | null>(null);
  const [openedView, setOpenedView] = useState<WorkspaceView | null>(null);
  const pendingRefs = useRef<{ artifact_id: string; ref: ArtifactRef }[] | null>(null);
  const [viewOpens, setViewOpens] = useState(0);
  const wvParam = loc.params.wv ?? null;
  useEffect(() => {
    if (!wvParam) setOpenedView(null);
  }, [wvParam]);
  // A view's ticked records are restored once its list is read (a new query clears the selection first).
  useEffect(() => {
    const pending = pendingRefs.current;
    if (!pending || !data || pages.refreshing) return;
    pendingRefs.current = null;
    if (pending.length) review.sel.setItems(pending);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, pages.refreshing, viewOpens]);
  const viewDraft = (): ViewDraft => {
    const params: CaseParams = { ...loc.params, op: undefined, wv: undefined };
    const ticked = review.sel.sel.mode === "items" ? [...review.sel.sel.items.values()] : tickedRows.map((r) => r.ref);
    return { location: caseHash({ ...loc, params }).replace(/^#/, "") || "evidence", refs: ticked.slice(0, 500), position: selected?.ref ?? null };
  };
  const openView = (v: WorkspaceView) => {
    const at = parseCaseHash(`#${v.location}`);
    const params: CaseParams = { ...at.params, op: undefined, wv: v.view_id };
    const pos = v.position;
    if (pos) {
      params.m = undefined;
      params.x = undefined;
      if (pos.status === "available") {
        const l = pos.ref.locator as { kind: string; row_index?: number };
        if (l.kind === "message") params.m = `${pos.ref.file_id}.${pos.ref.parse_revision}.${l.row_index}`;
        else params.x = artifactParam(pos.ref);
      }
    }
    pendingRefs.current = v.refs.filter((r) => r.status === "available").map((r) => ({ artifact_id: r.artifact_id, ref: r.ref }));
    setOpenedView(v);
    setPanel(null);
    setViewOpens((n) => n + 1);
    go({ tab: at.tab, scope: at.scope, params }, true);
  };
  const refOf = (aid: string) => all.find((r) => r.artifact_id === aid)?.ref ?? null;
  const continuityActions = (
    <>
      <Button small icon="history" aria-expanded={panel === "ops"} aria-controls="review-ops" onClick={() => setPanel((p) => (p === "ops" ? null : "ops"))}>
        Operations
      </Button>
      <Button small icon="bookmark" aria-expanded={panel === "views"} aria-controls="workspace-views" onClick={() => setPanel((p) => (p === "views" ? null : "views"))}>
        Views
      </Button>
    </>
  );

  const buildExhibit = () => {
    const snap = data?.snapshot.snapshot_id;
    const picked = review.picked() ?? (selected ? { items: [selected.ref] } : null);
    if (!snap || !picked) return setNote("Select rows, or choose an item, to build an exhibit.");
    setExportOpen(false);
    setExhibit({ snapshot_id: snap, ...picked });
  };

  /** The ticked rows that are loaded (for Compare and the pivots), else the open item. */
  let tickedRows: ArtifactRow[] = selected ? [selected] : [];
  if (review.sel.count) tickedRows = sortedRows.filter((r) => review.sel.isSelected(r));

  // ---- Compare selected (case-first-ui.md): two messages from two different accounts ----
  const compare = (() => {
    if (review.sel.count !== 2) return null;
    if (tickedRows.length !== 2) return { ok: false, why: "Both rows must be listed: show more rows, or tick them again." } as const;
    const [a, b] = tickedRows as [ArtifactRow, ArtifactRow];
    if (a.kind !== "message" || b.kind !== "message") return { ok: false, why: "Compare needs two messages; one of these is not a message." } as const;
    const slot = (r: ArtifactRow) => (r.event && r.account?.account_ref ? { message: refKey(r.event.ref), account: r.account.account_ref } : null);
    const qs = slot(a);
    const ks = slot(b);
    if (!qs || !ks) return { ok: false, why: "Compare needs each message’s account; one has none." } as const;
    // The Compare draft contract (lib/modules/compareDraft.ts): refs only; Compare fills both
    // slots (first ticked row questioned, second known) and asks the examiner to confirm roles.
    const problem = draftProblem(qs, ks);
    if (problem) return { ok: false, why: problem } as const;
    return { ok: true, href: compareDraftHref(caseId, { source: "evidence", questioned: qs, known: ks }), a, b } as const;
  })();

  // ---- Pivots with the selected source and account ----
  const pivotScope = () => {
    const rows = tickedRows;
    const files = [...new Set(rows.map((r) => r.ref.file_id))].sort();
    const accs = [...new Set(rows.flatMap((r) => (r.account?.account_ref ? [r.account.account_ref] : [])))].sort();
    return { files, accs };
  };
  const toTimeline = () => {
    const { files, accs } = pivotScope();
    const ref = selected?.event?.ref;
    go({ tab: "timeline", scope: files.length ? { fileIds: files, accountRefs: accs } : {}, merge: ref ? messageParam(ref) : { x: wantedX ?? undefined } }, true);
  };
  const connAccount = (() => {
    const accs = [...new Set(tickedRows.flatMap((r) => (r.account?.account_ref ? [r.account.account_ref] : [])))];
    return accs.length === 1 ? accs[0] : null;
  })();
  const toConnections = () => {
    if (!connAccount) return;
    const files = [...new Set(tickedRows.map((r) => r.ref.file_id))].sort();
    go({ tab: "communications", scope: { fileIds: files }, merge: { focus: connAccount, edge: undefined } }, true);
  };

  // Export and the exhibit package act on the ticked rows, else on the open item (and the
  // coverage of the selection), so they stay in the row while nothing is ticked.
  const exportActions = (
    <>
      <Button
        small
        icon="download"
        id="ev-export-btn"
        aria-expanded={exportOpen}
        aria-controls="ev-export"
        onClick={() => {
          setExhibit(null);
          setExportOpen((o) => !o);
        }}
      >
        Export selected
      </Button>
      <Button small icon="package" onClick={buildExhibit} aria-expanded={!!exhibit} aria-controls="exhibit-builder">
        Build exhibit
      </Button>
    </>
  );
  const selectionActions = (
      <>
        {compare &&
          (compare.ok ? (
            <Button
              small
              icon="compare"
              title={`Opens a Compare draft: ${compare.a.ref.file_id} ${compare.a.account_label} as questioned, ${compare.b.ref.file_id} ${compare.b.account_label} as known. Confirm the roles there.`}
              onClick={() => router.push(compare.href)}
            >
              Compare selected
            </Button>
          ) : (
            <>
              <Button small icon="compare" disabled aria-describedby="compare-why">
                Compare selected
              </Button>
              <span id="compare-why" className={x.selWhy} data-testid="compare-why">
                {compare.why}
              </span>
            </>
          ))}
        <Button small icon="timeline" onClick={toTimeline} title="Open Timeline with the selected exhibits and accounts">
          Timeline
        </Button>
        <Button
          small
          icon="connections"
          onClick={toConnections}
          disabled={!connAccount}
          title={connAccount ? "Open Communications focused on the selected account" : "Connections needs a selection from one account"}
        >
          Connections
        </Button>
      </>
  );

  // ---- A row picked elsewhere may lie past the first page: read on until it is listed ----
  const wantedKind = sel.message ? "message" : (WANTED_KIND[(wantedX ?? "").split(".")[2]?.[0] ?? ""] ?? null);
  const wantedFile = sel.message?.fileId ?? (wantedX ?? "").split(".")[0] ?? "";
  const filteredOut =
    !!wanted && ((!!wantedKind && vk.kinds.length > 0 && !vk.kinds.includes(wantedKind)) || (sel.fileIds.length > 0 && !sel.fileIds.includes(wantedFile)));
  let nextPart: "dated" | "undated" | null = null;
  if (data && !filteredOut && view !== "conv") {
    if (data.dated.next) nextPart = "dated";
    else if (data.undated.next) nextPart = "undated";
  }
  const paging = useRef(false);
  useEffect(() => {
    if (!data || !wanted || selected || paging.current || !nextPart) return;
    if (!data.snapshot.sources.some((s) => s.file_id === wantedFile)) return;
    paging.current = true;
    void pages.more(nextPart).finally(() => {
      paging.current = false;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, wanted, selected]);
  const outside = !!data && !!wanted && !selected && !nextPart && !convNeedsMore;

  // ---- Scroll: kept per view and query, restored after the rows render; the open row is shown ----
  const scrollBox = useRef<HTMLDivElement | null>(null);
  const scrollKey = `${caseId}|${view}|${cv ?? ""}|${JSON.stringify([sel.fileIds, sel.accountRefs, vk.kinds, sel.from, sel.to, filters, searchId])}`;
  // Restored once per list element, and only into rows read for this query: on Back the first
  // render still shows the previous view's rows (`refreshing`), and the list element is then
  // replaced when its own rows arrive, so a restore made earlier would be lost.
  const restored = useRef<{ key: string; box: HTMLDivElement | null }>({ key: "", box: null });
  useLayoutEffect(() => {
    const box = scrollBox.current;
    if (!box || !data || pages.refreshing) return;
    if (restored.current.key === scrollKey && restored.current.box === box) return;
    restored.current = { key: scrollKey, box };
    const top = scrollAt.get(scrollKey);
    if (top) box.scrollTop = top;
  });
  const shownKey = useRef("");
  useEffect(() => {
    if (!selected || shownKey.current === wanted) return;
    shownKey.current = wanted;
    const el = rowRefs.current.get(rowKey(selected));
    const box = scrollBox.current;
    if (!el || !box) return;
    const r = el.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    if (r.top < b.top + 58 || r.bottom > Math.min(b.bottom, window.innerHeight)) el.scrollIntoView({ block: "center" });
  }, [selected, wanted]);

  // ---- Row keys ----
  const onRowKey = (k: KeyboardEvent<HTMLTableRowElement>, rows: ArtifactRow[], i: number) => {
    if (review.onRowKey(k, i)) return;
    const page = 10;
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: rows.length - 1, PageDown: i + page, PageUp: i - page }[k.key];
    const here = rows[i];
    if (to !== undefined) {
      k.preventDefault();
      const target = rows[Math.max(0, Math.min(rows.length - 1, to))];
      if (target) choose(target, true);
    } else if (k.key === "Enter" && here) {
      k.preventDefault();
      enter(here);
    } else if (k.key === "Escape" && review.sel.count) {
      k.preventDefault();
      review.sel.clear();
    }
  };
  const onPick = (r: ArtifactRow, ev: MouseEvent) => {
    review.onPick(r, ev);
    choose(r);
  };
  const setRowRef = (r: ArtifactRow, el: HTMLTableRowElement | null) => {
    if (el) rowRefs.current.set(rowKey(r), el);
    else rowRefs.current.delete(rowKey(r));
  };

  // ---- Pivot from the inspector (source, Timeline, Communications) ----
  const pivot = (p: Pivot) => {
    const file = selected?.ref.file_id ?? sel.message?.fileId ?? wanted.split(".")[0] ?? "";
    const merge = { m: refParam(sel.message), x: sel.message ? undefined : (wantedX ?? undefined) };
    if (p === "source") {
      const keep = accounts ? accounts.list.filter((a) => a.fileId === file).map((a) => a.ref) : null;
      return go({ scope: { fileIds: [file], accountRefs: keep ? sel.accountRefs.filter((r) => keep.includes(r)) : sel.accountRefs }, merge });
    }
    const ref = selected?.event?.ref;
    const tab: CaseTab = p;
    go({ tab, merge: ref ? messageParam(ref) : merge }, true);
  };
  const clearFilters = () =>
    go({ scope: { fileIds: [], accountRefs: [], from: "", to: "", kinds: [] }, merge: { m: refParam(sel.message), x: sel.message ? undefined : (wantedX ?? undefined) } });
  const refresh = async () => {
    setOpened(null);
    setOpenReq(null);
    await refreshCase();
    pages.reset();
  };

  // ---- Search hit regions (OCR) for the open image ----
  const [ocrPick, setOcrPick] = useState({ key: "", i: 0 });
  const searchRun = useCaseSearch();
  const ocrHits = searchRun.kind === "ready" && selected ? searchRun.run.hits.filter((h) => h.artifact_id === selected.artifact_id && h.regions?.length) : [];
  const ocrHit = ocrHits[ocrPick.key === selected?.artifact_id ? ocrPick.i : 0] ?? null;
  const ocrRegion = ocrHit ? boundingRegion((ocrHit.regions ?? []).flatMap((r) => (r.region ? [r.region] : []))) : null;

  // ---- Shortcuts (listed in the "?" overlay) ----
  const viewRef = useRef(setView);
  viewRef.current = setView;
  const shortcuts = useMemo<Shortcut[]>(
    () => [
      ...VIEW_KEYS.map(([keys, v]) => ({ keys, label: `Evidence view: ${VIEW_TITLE[v]}`, group: "Evidence", run: () => viewRef.current(v) })),
      { keys: ROW_ENTER, label: "Open the focused row in the inspector", group: "Evidence", run: () => undefined },
      { keys: "Space", label: "Tick or untick the focused row", group: "Evidence", run: () => undefined },
      { keys: "Shift+Up/Down", label: "Extend the ticked range (Shift-click across “Show more”)", group: "Evidence", run: () => undefined },
      { keys: "PgUp/PgDn", label: "Up/Down, Home/End, PageUp/PageDown move between rows", group: "Evidence", run: () => undefined },
      { keys: "Esc", label: "Clear the ticked rows (in the list), or close the inspector", group: "Evidence", run: () => undefined },
    ],
    [],
  );
  useShortcuts(shortcuts);

  // ---- Rendering ----
  const tableGroups = (rows: ArtifactRow[], grouped: boolean): RowGroup[] => {
    if (!grouped || !data) return [{ items: rows.map((row, i) => ({ row, i })) }];
    const g: RowGroup[] = [];
    data.dated.rows.forEach((row, i) => {
      const day = fmtDay(row.timestamp?.utc ?? 0, sel.tz);
      const last = g.at(-1);
      if (last?.label === day) last.items.push({ row, i });
      else g.push({ label: day, ariaLabel: `${mixed ? "Evidence" : "Messages"} on ${day}`, items: [{ row, i }] });
    });
    return g;
  };
  const tabRow = (rows: ArtifactRow[]) => Math.max(0, rows.findIndex(isCurrent));
  const table = (rows: ArtifactRow[], cols: ArtifactColumn[], groups: RowGroup[], { label, labelledBy, withSort = false }: { label: string; labelledBy?: string; withSort?: boolean }) => (
    <ArtifactTable
      labelledBy={labelledBy}
      label={label}
      columns={review.columns(withChecks(cols))}
      groups={groups}
      isCurrent={isCurrent}
      isTicked={review.sel.isSelected}
      tabIndexAt={tabRow(rows)}
      rowRef={setRowRef}
      onPick={onPick}
      onOpen={enter}
      onKey={(k, i) => onRowKey(k, rows, i)}
      sort={withSort ? sort : undefined}
      onSort={withSort ? setSort : undefined}
      testId="evidence-table"
    />
  );
  const scrollProps = {
    ref: scrollBox,
    className: x.scroll,
    "data-scroll": true,
    // One element per view and query (keyed below), so a list that is replaced never writes its
    // scroll position under the next one's key.
    onScroll: ((key: string) => (e: React.UIEvent<HTMLDivElement>) => scrollAt.set(key, e.currentTarget.scrollTop))(scrollKey),
  };

  const unavailable = data?.sources.filter((s) => s.status === "unavailable") ?? [];
  const hasExhibits = caseData.files.length + others.length > 0;
  const listView = view === "all" || view === "files" || view === "conv";
  const n = data ? data.dated.n + data.undated.n : 0;
  const noun = view === "all" && !mixed ? "messages" : NOUN[view];

  let body: React.ReactNode = null;
  if (vk.excluded)
    body = (
      <AvailabilityState
        kind="insufficient"
        title={`The evidence-type filter leaves out ${view === "files" ? "documents, video, audio and unparsed files" : "messages"}.`}
        action={{ label: "Show every type", onClick: () => go({ scope: { kinds: [] } }) }}
      >
        {VIEW_TITLE[view]} reads only those types; the shared scope is not changed by the view.
      </AvailabilityState>
    );
  else if (!data) body = <div className={x.stateBox}><StateNote state={state} onRefresh={() => void refresh()} /></div>;
  else if (view === "gallery")
    body = (
      <div className={x.pad}>
        <MediaGallery caseId={caseId} scope={loc.scope} snapshotId={data.snapshot.snapshot_id} isCurrent={isCurrent} onPick={(r) => choose(r)} onEnter={enter} onRefresh={() => void refresh()} />
      </div>
    );
  else if (view === "map")
    body = (
      <div className={x.pad}>
        <LocationView caseId={caseId} scope={loc.scope} snapshotId={data.snapshot.snapshot_id} epoch={epoch} selectedKey={wantedX} onPick={(ref) => onSelect({ ...sel, message: null }, artifactParam(ref))} />
      </div>
    );
  else if (!all.length && !wanted)
    body = (
      <AvailabilityState kind="empty" title={hasExhibits ? "Nothing in this selection." : "No exhibits yet. Add one to list its messages."} data-state="empty" inline />
    );
  else if (view === "conv")
    body = (
      <ConversationsBody
        conversations={conversations}
        current={convSelected}
        tz={sel.tz}
        capped={convCapped}
        reading={convReading}
        loaded={convLoaded}
        total={n}
        sort={sort}
        onSort={setSort}
        onPick={(c) => go({ merge: { cv: c.key, m: undefined, x: undefined } })}
      >
        {convSelected ? (
          <div key={scrollKey} {...scrollProps}>{table(sortedRows, conversationColumns({ tz: sel.tz, hits }), tableGroups(sortedRows, false), { label: "Messages of the conversation", withSort: true })}</div>
        ) : (
          <AvailabilityState kind="empty" title="Choose a conversation." inline>
            Its messages are listed here in time order, with the same review, export and compare actions.
          </AvailabilityState>
        )}
      </ConversationsBody>
    );
  else if (view === "files")
    body = (
      <>
        <div key={scrollKey} {...scrollProps}>{table(sortedRows, fileColumns({ tz: sel.tz, sources, noteExtra, hits }), tableGroups(sortedRows, false), { label: "Files in this selection", withSort: sortable })}</div>
        {(data.dated.next || data.undated.next) && (
          <div className={x.more}>
            <Button small disabled={pages.refreshing} onClick={() => void pages.more(data.dated.next ? "dated" : "undated")}>
              Show more ({(n - all.length).toLocaleString("en-GB")} left)
            </Button>
            <span className={x.selWhy}>&nbsp;Sorting is offered once every file is listed.</span>
          </div>
        )}
      </>
    );
  else
    body = (
      <>
        <h3 id="ev-dated" className={x.srOnly}>
          {mixed ? "Evidence" : "Messages"} in time order
        </h3>
        <div key={scrollKey} {...scrollProps}>
          {data.dated.rows.length > 0 ? (
            table(all, allColumns({ tz: sel.tz, mixed, undated: false, noteExtra, hits, sources }), tableGroups(data.dated.rows, true), { label: "Dated evidence", labelledBy: "ev-dated" })
          ) : (
            <AvailabilityState kind="empty" title={`No dated ${mixed ? "items" : "messages"} in this selection.`} inline />
          )}
          {data.dated.next && (
            <div className={x.more}>
              <Button small disabled={pages.refreshing} onClick={() => void pages.more("dated")}>
                Show more ({(data.dated.n - data.dated.rows.length).toLocaleString("en-GB")} left)
              </Button>
            </div>
          )}
          {data.undated.rows.length > 0 && (
            <>
              <div className={x.subHead}>
                <h3 id="ev-undated">{mixed ? "Undated evidence" : "Undated messages"}</h3>
                <p>
                  {mixed
                    ? "No UTC time: undated messages, device times not placed on the clock, and files whose reader reads no time. They sit outside the time order and every date range. Exhibit, type and account filters still apply."
                    : "No usable time in the source, so they sit outside the time order and every date range. Exhibit and account filters still apply."}
                </p>
              </div>
              {table(
                all,
                allColumns({ tz: sel.tz, mixed, undated: true, noteExtra, hits, sources }),
                [{ ariaLabel: mixed ? "Undated evidence" : "Undated messages", items: data.undated.rows.map((row, j) => ({ row, i: data.dated.rows.length + j })) }],
                { label: "Undated evidence", labelledBy: "ev-undated" },
              )}
              {data.undated.next && (
                <div className={x.more}>
                  <Button small disabled={pages.refreshing} onClick={() => void pages.more("undated")}>
                    Show more undated ({(data.undated.n - data.undated.rows.length).toLocaleString("en-GB")} left)
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      </>
    );

  const run = searchRun.kind === "ready" ? searchRun.run : null;
  let titleMeta = "";
  if (data && (view === "gallery" || view === "map")) titleMeta = `${plural(data.facets.n_exhibits, "exhibit")} in scope · times in ${zoneName(sel.tz)}`;
  else if (data && view === "conv")
    titleMeta = `${convReading ? "reading conversations" : plural(conversations.length, "conversation")} · ${plural(n, "message")} · times in ${zoneName(sel.tz)}`;
  else if (data)
    titleMeta = `${plural(n, noun.replace(/s$/, ""), noun)} · ${data.dated.n.toLocaleString("en-GB")} dated · ${data.undated.n.toLocaleString("en-GB")} undated (shown separately) · times in ${zoneName(sel.tz)}`;

  return (
    <div className={x.view} data-view={view}>
      <p className={x.live} role="status" aria-live="polite">
        {pages.note}
      </p>
      <section className={x.frame} aria-labelledby="ev-title" data-testid="evidence-list">
        <div className={x.titleRow}>
          <h2 className={x.title} id="ev-title">
            {run && listView ? "Search results" : VIEW_TITLE[view]}
          </h2>
          <HelpTip title={VIEW_TITLE[view]}>
            {VIEW_HELP[view]}
          </HelpTip>
          {data && (view === "all" || view === "files") ? (
            <ul className={x.counts} aria-label="Coverage of this selection" data-testid="evidence-counts">
              {coverageCounts(data, mixed).map(([num, name]) => (
                <li key={name}>
                  <b>{num.toLocaleString("en-GB")}</b>
                  <span>{name}</span>
                </li>
              ))}
              <li className={x.muted}>times in {zoneName(sel.tz)}</li>
            </ul>
          ) : (
            <span className={x.titleMeta} data-testid="evidence-counts">
              {titleMeta}
            </span>
          )}
          {missing && <span className={x.selWhy}>This case has no {asked === "map" ? "location" : "image"} exhibit, so All artifacts is shown.</span>}
        </div>
        {run && (
          <div className={x.searchHead} data-testid="search-results-head">
            <span>
              <b>{run.n_hits}</b> {run.n_hits === 1 ? "match" : "matches"} in <b>{run.n_artifacts_hit}</b> {run.n_artifacts_hit === 1 ? "item" : "items"}
            </span>
            <span className={x.muted}>
              run <Timestamp value={run.breadcrumb.created_at} zone={sel.tz} /> · ref {run.breadcrumb.search_id.slice(0, 8)}
            </span>
            <button type="button" className={x.linkBtn} onClick={() => go({ merge: { s: undefined, sq: undefined } })}>
              Clear search
            </button>
            <p className={x.searchNote} data-testid="search-scope-note">
              {listView
                ? "Exhibits, accounts, dates and types narrow the search itself. Review, mention and file-check filters narrow only this list. Back and reload keep this search by its reference."
                : `${VIEW_TITLE[view]} is not narrowed by the search; All artifacts, Conversations and Files are.`}
              {!listView && (
                <>
                  {" "}
                  <button type="button" className={x.linkBtn} onClick={() => setView("all")}>
                    Show the results
                  </button>
                </>
              )}
            </p>
          </div>
        )}
        {(listView || view === "gallery") && <FacetBar facets={data?.facets ?? null} listFilters={listView} />}
        {unavailable.length > 0 && (
          <p className={x.notice} data-state="partial" role="alert">
            {unavailable.map((s) => `${s.file_id} ${SOURCE_PROBLEM[s.reason ?? ""] ?? "can’t be read"}`).join("; ")}. Showing the other exhibits only.
          </p>
        )}
        {listView && data && review.render(selectionActions, <>{exportActions}{continuityActions}</>)}
        {listView && data && panel === "ops" && (
          <OperationsDrawer caseId={caseId} tz={sel.tz} refOf={refOf} onClose={() => setPanel(null)} onReopen={(op) => go({ merge: { op } })} />
        )}
        {listView && data && panel === "views" && (
          <ViewsDrawer caseId={caseId} tz={sel.tz} currentViewId={wvParam} draft={viewDraft} onOpen={openView} onClose={() => setPanel(null)} />
        )}
        {openedView && wvParam === openedView.view_id && (
          <>
            <p className={x.notice} data-testid="view-open">
              Saved view “{openedView.name}” is open: reviewing here moves its last position.{" "}
              <button type="button" className={x.linkBtn} onClick={() => go({ merge: { wv: undefined } })}>
                Close the view
              </button>
            </p>
            <UnavailableRefs view={openedView} />
          </>
        )}
        {exportOpen && data && (
          <div className={x.drawer}>
            <ExportSelected
              caseId={caseId}
              snapshotId={data.snapshot.snapshot_id}
              choices={exportChoices(data, selected, { count: review.sel.count, picked: review.picked() })}
              onDone={(t) => {
                setNote(t);
                setExportOpen(false);
              }}
              open
              onClose={() => {
                setExportOpen(false);
                document.getElementById("ev-export-btn")?.focus();
              }}
            />
          </div>
        )}
        {exhibit && data && (
          <div className={x.drawer} id="exhibit-builder">
            <ExhibitBuilder
              caseId={caseId}
              selection={exhibit}
              results={exportChoices(data, null, { count: 0, picked: null }).flatMap((c): ExhibitResult[] =>
                c.item?.kind === "coverage" || c.item?.kind === "timeline" ? [{ label: c.label, item: c.item }] : [],
              )}
              onClose={() => setExhibit(null)}
              onDone={(t) => {
                setExhibit(null);
                setNote(t);
              }}
            />
          </div>
        )}
        {data && <StateNote state={state} onRefresh={() => void refresh()} />}
        {body}
      </section>

      {data && (selected || wanted) && (
        // redesign-inspector: one inspector layout for every item kind (components/case/inspector).
        <ItemInspector
          caseId={caseId}
          files={caseData.files}
          sources={data.sources}
          tz={sel.tz}
          message={sel.message}
          row={searchId ? withRegion(selected, ocrRegion) : selected}
          wanted={wantedX}
          outside={outside}
          opened={opened && sel.message && opened.key === keyOf(sel.message) ? opened : null}
          openSignal={selected && openReq?.key === rowKey(selected) ? openReq.n : 0}
          onOpen={() => sel.message && void open(sel.message)}
          onPivot={(p) => (p === "evidence" ? undefined : pivot(p))}
          onClear={clearFilters}
          onClose={() => go({ merge: { m: undefined, x: undefined } })}
          searchId={searchId}
          ocr={selected ? { index: ocrPick.key === selected.artifact_id ? ocrPick.i : 0, onPick: (i) => setOcrPick({ key: selected.artifact_id, i }) } : undefined}
          onFindMatches={sel.message ? () => sel.message && go({ tab: "reuse", merge: { rr: "1", ra: `${sel.message.fileId}.${sel.message.rowIndex}`, rp: undefined } }, true) : undefined}
        />
      )}
    </div>
  );
}

const CONV_VALUE: Record<string, (c: Conversation) => string | number | null> = {
  name: (c) => `${c.fileId.padStart(6, "0")} ${c.native ?? ""}`,
  n: (c) => c.rows.length,
  accounts: (c) => c.accounts.size,
  first: (c) => c.first,
  last: (c) => c.last,
};
const ARIA_SORT = { asc: "ascending", desc: "descending" } as const;
function cycle(col: string, dir: "asc" | "desc" | null): ArtifactSort {
  if (dir === "asc") return { column: col, dir: "desc" };
  if (dir === "desc") return null;
  return { column: col, dir: "asc" };
}

function ConversationsBody({
  conversations,
  current,
  tz,
  capped,
  reading,
  loaded,
  total,
  sort,
  onSort,
  onPick,
  children,
}: {
  conversations: Conversation[];
  current: Conversation | null;
  tz: string;
  capped: boolean;
  reading: boolean;
  loaded: number;
  total: number;
  sort: ArtifactSort;
  onSort: (s: ArtifactSort) => void;
  onPick: (c: Conversation) => void;
  children: React.ReactNode;
}) {
  const [cs, setCs] = useState<ArtifactSort>({ column: "last", dir: "desc" });
  void sort;
  void onSort;
  const value = (c: Conversation, col: string): string | number | null => CONV_VALUE[col]?.(c) ?? c.last;
  const rows = useMemo(() => {
    if (!cs) return conversations;
    const out = [...conversations].sort((a, b) => compareValues(value(a, cs.column), value(b, cs.column)));
    return cs.dir === "desc" ? out.reverse() : out;
  }, [conversations, cs]);
  const head = (col: string, label: string, cls?: string) => {
    const dir = cs?.column === col ? cs.dir : null;
    return (
      <th scope="col" className={cls} aria-sort={dir ? ARIA_SORT[dir] : "none"}>
        <button type="button" className={x.sortBtn} onClick={() => setCs(cycle(col, dir))}>
          {label}
        </button>
      </th>
    );
  };
  const move = (e: KeyboardEvent<HTMLTableRowElement>, i: number) => {
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: rows.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const c = rows[Math.max(0, Math.min(rows.length - 1, to))];
    if (c) {
      onPick(c);
      requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-conversation="${c.key}"]`)?.focus());
    }
  };
  const cur = Math.max(0, rows.findIndex((c) => c === current));
  return (
    <div className={x.convLayout}>
      <div className={x.convPane}>
        <div className={x.convPaneHead}>
          <h3>Conversations</h3>
          <span className={x.titleMeta}>{reading ? `reading ${loaded.toLocaleString("en-GB")} of ${total.toLocaleString("en-GB")} messages…` : `${conversations.length}`}</span>
        </div>
        {capped && (
          <p className={x.notice} data-state="partial" role="alert">
            Listed from the first {loaded.toLocaleString("en-GB")} of {total.toLocaleString("en-GB")} messages. Narrow the scope by exhibit or date to list every conversation.
          </p>
        )}
        <div className={x.scroll}>
          <table className={`${x.table} ${x.convTable}`} aria-label="Conversations in this selection" data-testid="conversations">
            <thead>
              <tr>
                {head("name", "Exhibit · conversation", x.cConvName)}
                {head("n", "Messages", `${x.cCount} ${x.end}`)}
                {head("accounts", "Accounts", `${x.cCount} ${x.cAccounts} ${x.end}`)}
                {head("first", "First", `${x.cWhen} ${x.cWhenFirst}`)}
                {head("last", "Last", x.cWhen)}
              </tr>
            </thead>
            <tbody>
              {rows.map((c, i) => (
                <tr
                  key={c.key}
                  className={x.row}
                  tabIndex={i === cur ? 0 : -1}
                  aria-selected={c === current}
                  data-active={c === current || undefined}
                  data-conversation={c.key}
                  onClick={() => onPick(c)}
                  onKeyDown={(e) => move(e, i)}
                >
                  <td className={x.cConvName} title={c.native ?? undefined}>
                    <span className={x.ex}>{c.fileId}</span> {c.native ?? <span className={x.muted}>no conversation id</span>}
                  </td>
                  <td className={x.end}>{c.rows.length}</td>
                  <td className={`${x.cAccounts} ${x.end}`}>{c.accounts.size}</td>
                  <td className={`${x.cWhen} ${x.cWhenFirst}`}>{c.first ? <Timestamp value={c.first} zone={tz} style="date" /> : <span className={x.muted}>Undated</span>}</td>
                  <td className={x.cWhen}>{c.last ? <Timestamp value={c.last} zone={tz} style="date" /> : <span className={x.muted}>Undated</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className={x.convPane}>
        <div className={x.convPaneHead}>
          <h3>{current ? `${current.fileId} · ${current.native ?? "no conversation id"}` : "Messages"}</h3>
          {current && (
            <span className={x.titleMeta}>
              {plural(current.rows.length, "message")} · {plural(current.accounts.size, "account")}
              {current.undated ? ` · ${current.undated} undated (listed last)` : ""}
            </span>
          )}
        </div>
        {children}
      </div>
    </div>
  );
}
