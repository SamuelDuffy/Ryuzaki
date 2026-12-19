"use client";

// RP05: review on the artifact table. `useReview` gives the Evidence panel its selection and
// review columns, the row keys (Space, Shift+Arrow), the Shift-click handler and the toolbar:
// "N selected · Reviewed · Follow-up · Not relevant · Tag… · Bookmark · Clear", then
// "Previous unreviewed · Next unreviewed · Shortcuts". Results, including partial failures
// (conflicts from another tab, changed exhibits, vanished items), are read out in a live region.
// Shortcuts (r u x b t n ] [ ?) are inactive while typing in a field; each has a button.
// A bulk action puts its operation id in the URL (`op`), so a reload reopens the same selection.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import type { ArtifactRef, ArtifactRow } from "@/lib/api/artifacts";
import {
  announceReview,
  bulkSummary,
  onReview,
  reviewApi,
  reviewItem,
  type ReviewAction,
  type ReviewBulkRequest,
  type ReviewItemState,
  type ReviewRangeScope,
} from "@/lib/api/review";
import type { ArtifactColumn } from "./ArtifactTable";
import { selectColumn, withReview } from "./reviewColumns";
import { useRangeSelection, type RangeSelection } from "./useRangeSelection";
import r from "./review.module.css";

export const SHORTCUTS: [string, string][] = [
  ["r", "Mark reviewed"],
  ["u", "Mark for follow-up"],
  ["x", "Mark not relevant"],
  ["b", "Bookmark (or remove the bookmark of the current item)"],
  ["t", "Add a tag"],
  ["n", "Write a note on the current item"],
  ["]", "Next unreviewed item"],
  ["[", "Previous unreviewed item"],
  ["Space", "Select or unselect the current row"],
  ["Shift + ↑ / ↓", "Extend the selection"],
  ["Shift + click", "Select a range, across “Show more”"],
  ["?", "Show or hide this list"],
];

const DONE: Partial<Record<ReviewAction, string>> = {
  reviewed: "marked reviewed",
  needs_follow_up: "marked for follow-up",
  not_relevant: "marked not relevant",
  unreviewed: "marked unreviewed",
  tag: "tagged",
  untag: "untagged",
  bookmark: "bookmarked",
  unbookmark: "unbookmarked",
};
const ITEMS_MAX = 500;

/** Whether a key event comes from a field the examiner types in. */
const typing = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || !!t.closest("input, textarea, select, [contenteditable='true']"));

function failureText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "review_conflict") return "This item was changed in another tab or window, so your change was not saved. Its current review is shown now.";
    if (err.code === "snapshot_changed") return "The exhibits changed since this list was read: read the current exhibits, then select again.";
    if (err.code === "range_not_found") return "The range’s first or last row is no longer in this selection: select again.";
    if (err.code === "revision_incompatible") return "This exhibit changed since the list was read: the item can’t be reviewed in this list.";
  }
  return errorText(err, "The review could not be saved.");
}

export type ReviewTable = {
  sel: RangeSelection;
  stateOf: (row: ArtifactRow) => ReviewItemState | undefined;
  columns: (base: ArtifactColumn[]) => ArtifactColumn[];
  onRowKey: (k: KeyboardEvent<HTMLTableRowElement>, i: number) => boolean;
  onPick: (row: ArtifactRow, ev: MouseEvent) => void;
  toolbar: ReactNode;
  /** RP09: the selection as listed refs or a server-resolved range (null: nothing selected). */
  picked: () => { items: ArtifactRef[] } | { range: ReviewBulkRequest["range"] & object } | null;
};

export function useReview({
  caseId,
  rows,
  posOf,
  rangeScope,
  snapshotId,
  pageItems,
  current,
  choose,
  op,
  setOp,
  scopeKey,
  searchId,
  actions,
}: {
  caseId: string;
  /** Every loaded row, in table order. */
  rows: ArtifactRow[];
  posOf: (row: ArtifactRow) => number | null;
  /** The table's query, for a server-resolved range. */
  rangeScope: ReviewRangeScope;
  snapshotId: string | null;
  /** Review records read with the loaded pages. */
  pageItems: ReviewItemState[];
  current: ArtifactRow | null;
  choose: (row: ArtifactRow, focus: boolean) => void;
  op: string | null;
  setOp: (op: string | undefined) => void;
  /** Changes when the table's query changes: the selection is cleared. */
  scopeKey: string;
  /** RP04: the search run the table lists (`s`); a bookmark made here keeps its breadcrumb. */
  searchId: string | null;
  /** RP09: more selection actions, shown after Bookmark while rows are selected. */
  actions?: ReactNode;
}): ReviewTable {
  const [local, setLocal] = useState<Map<string, ReviewItemState>>(new Map());
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [tagging, setTagging] = useState(false);
  const [tag, setTag] = useState("");
  const [help, setHelp] = useState(false);
  const ownOp = useRef<string | null>(null);
  const setOpRef = useRef(setOp);
  setOpRef.current = setOp;
  const dropOp = useCallback(() => {
    ownOp.current = null;
    setOpRef.current(undefined);
  }, []);
  const sel = useRangeSelection(posOf, dropOp);

  const base = useMemo(() => new Map(pageItems.map((x) => [x.artifact_id, x])), [pageItems]);
  /** The newer of the page's record and this page's own updates (revisions only grow). */
  const stateOf = useCallback(
    (row: ArtifactRow) => {
      const a = base.get(row.artifact_id);
      const b = local.get(row.artifact_id);
      if (!a) return b;
      if (!b) return a;
      return b.rev >= a.rev ? b : a;
    },
    [base, local],
  );
  const remember = useCallback((items: ReviewItemState[]) => {
    if (!items.length) return;
    setLocal((m) => {
      const next = new Map(m);
      for (const it of items) if ((next.get(it.artifact_id)?.rev ?? -1) <= it.rev) next.set(it.artifact_id, it);
      return next;
    });
  }, []);
  // Updates from the detail pane (or another part of this page).
  useEffect(() => onReview(remember), [remember]);

  // A new query clears the selection (its positions belong to the old order).
  const firstScope = useRef(scopeKey);
  useEffect(() => {
    if (firstScope.current === scopeKey) return;
    firstScope.current = scopeKey;
    sel.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey]);

  // Reopen an operation named in the URL (`op`): the exact selection, with revisions as now.
  useEffect(() => {
    if (!op || op === ownOp.current) return;
    ownOp.current = op;
    let live = true;
    reviewApi
      .op(caseId, op)
      .then((o) => {
        if (!live) return;
        const listed = o.items.flatMap((x) => (x.ref ? [{ artifact_id: x.artifact_id, ref: x.ref }] : []));
        sel.setItems(listed);
        remember(o.items.map((x) => x.current));
        const when = new Date(o.at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
        setStatus(`Reopened the selection of an earlier review (${DONE[o.action] ?? o.action}, ${when}): ${listed.length} items.`);
      })
      .catch(() => {
        if (!live) return;
        setStatus("That review operation is not in this case’s record, so no selection was reopened.");
        dropOp();
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [op, caseId]);

  const revOf = useCallback((row: ArtifactRow) => stateOf(row)?.rev ?? 0, [stateOf]);

  /** The selection as a bulk request (listed items or a server-resolved range). */
  const selection = (): Pick<ReviewBulkRequest, "items" | "range"> | null => {
    const s = sel.sel;
    if (s.mode === "items") {
      const items = [...s.items].map(([id, ref]) => {
        const row = rows.find((x) => x.artifact_id === id);
        return reviewItem(ref, row ? revOf(row) : (local.get(id)?.rev ?? base.get(id)?.rev ?? 0));
      });
      return { items };
    }
    if (s.mode === "range" && snapshotId) {
      const expected: Record<string, number> = {};
      for (const row of rows) if (sel.isSelected(row)) expected[row.artifact_id] = revOf(row);
      return { range: { anchor_id: s.anchor, focus_id: s.focus, scope: rangeScope, snapshot_id: snapshotId, expected_revs: expected } };
    }
    return null;
  };

  const run = async (action: ReviewAction, extra: { tag?: string; tag_id?: string; search_id?: string } = {}, target: "selection" | "current" = "selection") => {
    if (busy) return;
    if (action === "bookmark" && searchId) extra = { ...extra, search_id: searchId };
    let body: ReviewBulkRequest;
    if (target === "current") {
      if (!current) return setStatus("Choose an item first.");
      body = { action, ...extra, items: [reviewItem(current.ref, revOf(current))] };
    } else {
      const s = selection();
      if (!s) return setStatus("Nothing is selected.");
      if (s.items && s.items.length > ITEMS_MAX) return setStatus(`At most ${ITEMS_MAX} listed items at once: use a Shift-range for more.`);
      body = { action, ...extra, ...s };
    }
    setBusy(true);
    try {
      const res = await reviewApi.bulk(caseId, body);
      const items = res.results.map((x) => x.item).filter((x): x is ReviewItemState => !!x);
      remember(items);
      announceReview(items);
      setStatus(target === "current" ? `${current?.ref.file_id ?? "Item"} ${DONE[action] ?? action}.` : bulkSummary(res, DONE[action] ?? action));
      if (target === "selection") {
        ownOp.current = res.op_id;
        setOp(res.op_id);
      }
    } catch (err) {
      setStatus(failureText(err));
      if (target === "current" && current && err instanceof ApiError && err.code === "review_conflict") {
        const d = await reviewApi.item(caseId, current.artifact_id).catch(() => null);
        if (d) {
          remember([d.item]);
          announceReview([d.item]);
        }
      }
    } finally {
      setBusy(false);
    }
  };

  const toState = (action: ReviewAction) => void run(action, {}, sel.count ? "selection" : "current");
  const bookmark = () => {
    if (sel.count) return void run("bookmark");
    if (current) void run(stateOf(current)?.bookmarked ? "unbookmark" : "bookmark", {}, "current");
    else setStatus("Choose an item first.");
  };
  const startTag = () => {
    if (sel.count) {
      setTagging(true);
      requestAnimationFrame(() => document.getElementById("review-tag-input")?.focus());
    } else if (!focusById("review-detail-tag")) setStatus("Choose an item first.");
  };
  const step = (dir: 1 | -1) => {
    const at = current ? rows.findIndex((x) => x.artifact_id === current.artifact_id) : -1;
    for (let i = at + dir; i >= 0 && i < rows.length; i += dir) {
      const row = rows[i];
      if (row && !stateOf(row)?.state) {
        choose(row, true);
        return setStatus("");
      }
    }
    setStatus(dir > 0 ? "No unreviewed item after this one in the rows shown." : "No unreviewed item before this one in the rows shown.");
  };

  // Shortcuts: inactive while typing, with a modifier, or while a request runs.
  const keys = useRef<(k: globalThis.KeyboardEvent) => void>(() => undefined);
  keys.current = (k) => {
    if (k.ctrlKey || k.metaKey || k.altKey || typing(k.target)) return;
    const act: Record<string, () => void> = {
      r: () => toState("reviewed"),
      u: () => toState("needs_follow_up"),
      x: () => toState("not_relevant"),
      b: bookmark,
      t: startTag,
      n: () => {
        if (!focusById("review-note-body")) setStatus("Choose an item first.");
      },
      "]": () => step(1),
      "[": () => step(-1),
      "?": () => setHelp((h) => !h),
    };
    const f = act[k.key];
    if (!f) return;
    k.preventDefault();
    f();
  };
  useEffect(() => {
    const h = (k: globalThis.KeyboardEvent) => keys.current(k);
    document.addEventListener("keydown", h);
    return () => document.removeEventListener("keydown", h);
  }, []);

  const toolbar = (
    <div className={r.toolbar} data-testid="review-toolbar">
      <div className={r.bar} role="group" aria-label="Review selection">
        <span className={r.count} data-testid="review-count">
          {sel.count ? `${sel.count.toLocaleString("en-GB")} selected` : "Nothing selected"}
        </span>
        {sel.count > 0 && (
          <>
            <button type="button" className={r.btn} disabled={busy} onClick={() => void run("reviewed")}>
              Reviewed
            </button>
            <button type="button" className={r.btn} disabled={busy} onClick={() => void run("needs_follow_up")}>
              Follow-up
            </button>
            <button type="button" className={r.btn} disabled={busy} onClick={() => void run("not_relevant")}>
              Not relevant
            </button>
            <button type="button" className={r.btn} disabled={busy} aria-expanded={tagging} onClick={startTag}>
              Tag…
            </button>
            <button type="button" className={r.btn} disabled={busy} onClick={() => void run("bookmark")}>
              Bookmark
            </button>
            {actions}
            <button type="button" className={r.btnQuiet} onClick={() => sel.clear()}>
              Clear
            </button>
          </>
        )}
        <span className={r.spacer} />
        <button type="button" className={r.btnQuiet} onClick={() => step(-1)}>
          Previous unreviewed
        </button>
        <button type="button" className={r.btnQuiet} onClick={() => step(1)}>
          Next unreviewed
        </button>
        <button type="button" className={r.btnQuiet} aria-expanded={help} aria-controls="review-shortcuts" onClick={() => setHelp((h) => !h)}>
          Shortcuts
        </button>
      </div>
      {tagging && sel.count > 0 && (
        <form
          className={r.tagForm}
          onSubmit={(x) => {
            x.preventDefault();
            if (!tag.trim()) return;
            void run("tag", { tag }).then(() => {
              setTag("");
              setTagging(false);
            });
          }}
        >
          <label className={r.field}>
            <span>Tag for the {sel.count.toLocaleString("en-GB")} selected</span>
            <input
              id="review-tag-input"
              value={tag}
              maxLength={40}
              onChange={(x) => setTag(x.target.value)}
              onKeyDown={(x) => {
                if (x.key === "Escape") setTagging(false);
              }}
            />
          </label>
          <button type="submit" className={r.btn} disabled={busy || !tag.trim()}>
            Add tag
          </button>
          <button type="button" className={r.btnQuiet} onClick={() => setTagging(false)}>
            Cancel
          </button>
        </form>
      )}
      <p className={r.live} role="status" aria-live="polite" data-testid="review-status">
        {status}
      </p>
      {help && (
        <table className={r.keys} id="review-shortcuts" aria-label="Review keyboard shortcuts">
          <thead>
            <tr>
              <th scope="col">Key</th>
              <th scope="col">Action</th>
            </tr>
          </thead>
          <tbody>
            {SHORTCUTS.map(([k, what]) => (
              <tr key={k}>
                <td>
                  <kbd>{k}</kbd>
                </td>
                <td>{what}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );

  return {
    sel,
    stateOf,
    columns: (cols) => [selectColumn(sel), ...withReview(cols, stateOf)],
    onRowKey: (k, i) => sel.onRowKey(k, i, rows, (row) => choose(row, true)),
    onPick: (row, ev) => {
      if (ev.shiftKey) {
        window.getSelection()?.removeAllRanges();
        sel.extend(row);
      } else sel.setAnchor(row);
    },
    toolbar,
    picked: () => {
      const s = sel.sel;
      if (s.mode === "items") return { items: [...s.items.values()] };
      if (s.mode === "range" && snapshotId)
        return { range: { anchor_id: s.anchor, focus_id: s.focus, scope: rangeScope, snapshot_id: snapshotId } };
      return null;
    },
  };
}

function focusById(id: string): boolean {
  const el = document.getElementById(id);
  if (!el) return false;
  el.focus();
  return true;
}

