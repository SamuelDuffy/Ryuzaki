"use client";

// RP05: review on the artifact table. `useReview` gives the Evidence panel its selection and
// review columns, the row keys (Space, Shift+Arrow), the Shift-click handler and the toolbar:
// the Evidence selection row: "N selected · Reviewed · Follow-up · Not relevant · Tag… · Bookmark",
// then the view's own selection actions (export, exhibit, compare, pivots) and Clear, with
// "Previous unreviewed · Next unreviewed" at the end. Results, including partial failures
// (conflicts from another tab, changed exhibits, vanished items), are read out in a live region.
// Shortcuts (r u x b t n j k) are registered with the shell, so the "?" overlay lists them; they
// are inactive while typing in a field, and each has a button.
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
  type ReviewItemResult,
  type ReviewItemState,
  type ReviewRangeScope,
} from "@/lib/api/review";
import { ItemFailures, reverseOp } from "./ReviewContinuity";
import type { ArtifactColumn } from "./ArtifactTable";
import { selectColumn, withReview } from "./reviewColumns";
import { useRangeSelection, type RangeSelection } from "./useRangeSelection";
import { Button, uiClass, useShortcuts, type Shortcut } from "@/components/ui";
import x from "@/components/case/evidence/evidence.module.css";

/** The review keys, registered with the shell (the "?" overlay lists them with the table's
 *  row keys). */
export const SHORTCUTS: [string, string][] = [
  ["r", "Mark reviewed (the selection, else the open item)"],
  ["u", "Mark for follow-up"],
  ["x", "Mark not relevant"],
  ["b", "Bookmark (or remove the bookmark of the open item)"],
  ["t", "Add a tag"],
  ["n", "Write a note on the open item"],
  ["j", "Next unreviewed item"],
  ["k", "Previous unreviewed item"],
];

const DONE: Partial<Record<string, string>> = {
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
  /** The row with other selection actions (built after the caller knows the selection). */
  render: (actions?: ReactNode, persistent?: ReactNode) => ReactNode;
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
  idle,
  memo,
  listed,
  onReviewed,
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
  /** Keep the selection in memory under this name (per query) across sections and Back. */
  memo?: string;
  /** A complete list (Conversations): ranges become listed items. */
  listed?: ArtifactRow[] | null;
  /** Shown at the end of the row while nothing is selected. */
  idle?: ReactNode;
  /** FF10: called with the row the examiner reviewed (the open row, else the first applied one). */
  onReviewed?: (ref: ArtifactRef) => void;
}): ReviewTable {
  const [local, setLocal] = useState<Map<string, ReviewItemState>>(new Map());
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [tagging, setTagging] = useState(false);
  const [tag, setTag] = useState("");
  const [last, setLast] = useState<{ opId: string; results: ReviewItemResult[]; reversed: boolean } | null>(null);
  const ownOp = useRef<string | null>(null);
  const setOpRef = useRef(setOp);
  setOpRef.current = setOp;
  const dropOp = useCallback(() => {
    ownOp.current = null;
    setOpRef.current(undefined);
  }, []);
  const sel = useRangeSelection(posOf, dropOp, { memo: memo ? `${caseId}|${memo}|${scopeKey}` : undefined, listed });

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
      // FF10: the last operation can be reversed from here; its per-item failures are listed.
      setLast({ opId: res.op_id, results: res.results, reversed: false });
      const applied = res.results.find((r) => r.status === "applied");
      const at = current ?? rows.find((r) => r.artifact_id === applied?.artifact_id) ?? null;
      if (at) onReviewed?.(at.ref);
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

  /** FF10: reverse the last operation made here (each item back to its own earlier value). */
  const undo = async () => {
    if (!last || busy) return;
    setBusy(true);
    try {
      const res = await reverseOp(caseId, last.opId);
      remember(res.results.flatMap((r) => (r.item ? [r.item] : [])));
      setStatus(`Reversed: ${bulkSummary(res, "put back")}`);
      setLast({ opId: res.op_id, results: res.results, reversed: true });
    } catch (err) {
      setStatus(errorText(err, "The operation could not be reversed."));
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

  // Shortcuts: listed in the shell's "?" overlay; inactive while typing or while a request runs.
  const act = useRef<Record<string, () => void>>({});
  act.current = {
    r: () => toState("reviewed"),
    u: () => toState("needs_follow_up"),
    x: () => toState("not_relevant"),
    b: bookmark,
    t: startTag,
    n: () => {
      if (!focusById("review-note-body")) setStatus("Choose an item first.");
    },
    j: () => step(1),
    k: () => step(-1),
  };
  const shortcuts = useMemo<Shortcut[]>(
    () => SHORTCUTS.map(([k, label]) => ({ keys: k, label, group: "Evidence review", run: () => act.current[k]?.() })),
    [],
  );
  useShortcuts(shortcuts);

  const render = (actions?: ReactNode, persistent?: ReactNode) => (
    <div>
      <div className={x.selRow} data-active={sel.count > 0 || undefined} data-testid="review-toolbar" role="group" aria-label="Review selection">
        <span className={x.selCount} data-testid="review-count">
          {sel.count ? `${sel.count.toLocaleString("en-GB")} selected` : "Nothing selected"}
        </span>
        {sel.count > 0 && (
          <>
            <Button small disabled={busy} onClick={() => void run("reviewed")}>
              Reviewed
            </Button>
            <Button small disabled={busy} onClick={() => void run("needs_follow_up")}>
              Follow-up
            </Button>
            <Button small disabled={busy} onClick={() => void run("not_relevant")}>
              Not relevant
            </Button>
            <Button small icon="tag" disabled={busy} aria-expanded={tagging} onClick={startTag}>
              Tag…
            </Button>
            <Button small icon="bookmark" disabled={busy} onClick={() => void run("bookmark")}>
              Bookmark
            </Button>
            {actions && <span className={x.selSep} aria-hidden="true" />}
            {actions}
            <Button variant="ghost" small icon="close" onClick={() => sel.clear()}>
              Clear
            </Button>
          </>
        )}
        {persistent && <span className={x.selSep} aria-hidden="true" />}
        {persistent}
        <span className={x.selSpacer} />
        {!sel.count && idle}
        <Button variant="ghost" small onClick={() => step(-1)} title="Previous unreviewed item (k)">
          Previous unreviewed
        </Button>
        <Button variant="ghost" small onClick={() => step(1)} title="Next unreviewed item (j)">
          Next unreviewed
        </Button>
      </div>
      {tagging && sel.count > 0 && (
        <form
          className={x.tagForm}
          onSubmit={(ev) => {
            ev.preventDefault();
            if (!tag.trim()) return;
            void run("tag", { tag }).then(() => {
              setTag("");
              setTagging(false);
            });
          }}
        >
          <label className={uiClass.field}>
            <span>Tag for the {sel.count.toLocaleString("en-GB")} selected</span>
            <input
              id="review-tag-input"
              className={uiClass.input}
              value={tag}
              maxLength={40}
              onChange={(ev) => setTag(ev.target.value)}
              onKeyDown={(ev) => {
                if (ev.key === "Escape") setTagging(false);
              }}
            />
          </label>
          <Button type="submit" variant="primary" small disabled={busy || !tag.trim()}>
            Add tag
          </Button>
          <Button variant="ghost" small onClick={() => setTagging(false)}>
            Cancel
          </Button>
        </form>
      )}
      <div className={x.lastOp}>
        <p className={x.live} role="status" aria-live="polite" data-testid="review-status">
          {status}
        </p>
        {last && !last.reversed && status && (
          <Button small variant="ghost" icon="reset" disabled={busy} onClick={() => void undo()} data-testid="review-undo">
            Reverse this
          </Button>
        )}
      </div>
      {last && (
        <ItemFailures
          results={last.results}
          refOf={(aid) => rows.find((r) => r.artifact_id === aid)?.ref ?? null}
          label={last.reversed ? "Items the reversal did not change" : "Items the operation did not change"}
        />
      )}
    </div>
  );
  const toolbar = render(actions);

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
    render,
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

