"use client";

// FF10: review continuity in Case > Evidence.
// - ItemFailures: the items an operation or a reversal did not apply to, one per row, each with
//   its reason (changed in another tab, exhibit changed, no longer in the case).
// - OperationsDrawer: the case's review operations, newest first, with their scope (exhibits and
//   item count), outcome and a Reverse action. A reversal puts each item back to its own earlier
//   value; items changed since keep their newer value and are listed as conflicts.
// - ViewsDrawer: named workspace views. A view keeps the location (Evidence view, scope, filters,
//   open item), the ticked records and the last reviewed position; opening it resolves every
//   saved ref against the case as it is now, and lists the unavailable ones by reason.
// The view's name is the examiner's text: it is shown here and kept in case storage, never put
// in the URL or browser storage.
import { useCallback, useEffect, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { locatorKey, type ArtifactRef } from "@/lib/api/artifacts";
import {
  announceReview,
  bulkSummary,
  reviewApi,
  type ReviewBulkResponse,
  type ReviewItemResult,
  type ReviewItemState,
  type ReviewOpSummary,
  type WorkspaceView,
  type WorkspaceViewIn,
  type WorkspaceViewSummary,
} from "@/lib/api/review";
import { AvailabilityState, Button, Timestamp, uiClass } from "@/components/ui";
import c from "./reviewContinuity.module.css";

export const OP_NAME: Record<string, string> = {
  reviewed: "Marked reviewed",
  needs_follow_up: "Marked for follow-up",
  not_relevant: "Marked not relevant",
  unreviewed: "Marked unreviewed",
  tag: "Tagged",
  untag: "Removed a tag",
  bookmark: "Bookmarked",
  unbookmark: "Removed bookmarks",
  reverse: "Reversal",
};

const FAILURE: Record<string, string> = {
  conflict: "Changed in another tab or window after this operation: its newer value is kept",
  revision_incompatible: "Its exhibit changed since: not changed here",
  not_found: "No longer in the case: unavailable",
};

const files = (ids: string[]) => (ids.length > 4 ? `${ids.slice(0, 3).join(", ")} and ${ids.length - 3} more` : ids.join(", ") || "None");

/** A short, stable label for an item: its exhibit and locator, else its id. */
export type RefOf = (artifactId: string) => ArtifactRef | null;
function itemLabel(aid: string, refOf: RefOf): string {
  const r = refOf(aid);
  if (!r) return `item ${aid.slice(0, 8)}`;
  const l = r.locator as { kind?: string; row_index?: number; page?: number };
  if (typeof l.row_index === "number") return `${r.file_id} row ${l.row_index}`;
  if (typeof l.page === "number") return `${r.file_id} page ${l.page}`;
  return `${r.file_id} ${locatorKey(r)}`;
}

export function ItemFailures({ results, refOf, label }: { results: ReviewItemResult[]; refOf: RefOf; label: string }) {
  const failed = results.filter((r) => r.status in FAILURE);
  if (!failed.length) return null;
  return (
    <table className={c.table} aria-label={label} data-testid="review-failures">
      <thead>
        <tr>
          <th scope="col">Item</th>
          <th scope="col">Outcome</th>
          <th scope="col">Now</th>
        </tr>
      </thead>
      <tbody>
        {failed.map((r) => (
          <tr key={r.artifact_id} data-status={r.status}>
            <td>{itemLabel(r.artifact_id, refOf)}</td>
            <td>{FAILURE[r.status]}</td>
            <td>{r.item ? stateText(r.item) : "Unavailable"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const STATE_TEXT = { reviewed: "Reviewed", needs_follow_up: "Follow-up", not_relevant: "Not relevant" };

function stateText(it: ReviewItemState): string {
  const parts = [(STATE_TEXT as Record<string, string>)[it.state ?? ""] ?? "Unreviewed"];
  if (it.bookmarked) parts.push("bookmarked");
  if (it.tags.length) parts.push(`${it.tags.length} ${it.tags.length === 1 ? "tag" : "tags"}`);
  return parts.join(" · ");
}

function reverseTitle(op: ReviewOpSummary): string {
  if (op.reversible) return "Put each item back to its earlier value";
  return op.reversed_by ? "Already reversed" : "Nothing to reverse: it changed no item, or was recorded before reversal existed";
}

function reverseFailure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "op_already_reversed") return "This operation has already been reversed: the list now shows its reversal.";
    if (err.code === "op_not_reversible") return "This operation was recorded before reversal was available, so its earlier values were not kept.";
  }
  return errorText(err, "The operation could not be reversed.");
}

/** Reverse one operation and tell the page (table, detail pane, facets) what changed. */
export async function reverseOp(caseId: string, opId: string): Promise<ReviewBulkResponse> {
  const res = await reviewApi.reverse(caseId, opId);
  announceReview(res.results.flatMap((x) => (x.item ? [x.item] : [])));
  return res;
}

export function OperationsDrawer({ caseId, tz, refOf, onClose, onReopen }: { caseId: string; tz: string; refOf: RefOf; onClose: () => void; onReopen: (opId: string) => void }) {
  const [ops, setOps] = useState<ReviewOpSummary[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<{ text: string; res: ReviewBulkResponse | null }>({ text: "", res: null });
  const load = useCallback(() => {
    reviewApi
      .ops(caseId)
      .then((r) => setOps(r.ops))
      .catch((err) => setError(errorText(err, "The review operations could not be read.")));
  }, [caseId]);
  useEffect(load, [load]);

  const reverse = async (op: ReviewOpSummary) => {
    setBusy(op.op_id);
    try {
      const res = await reverseOp(caseId, op.op_id);
      setResult({ text: `Reversed “${OP_NAME[op.action] ?? op.action}”: ${bulkSummary(res, "put back")}`, res });
    } catch (err) {
      setResult({ text: reverseFailure(err), res: null });
    } finally {
      setBusy(null);
      load();
    }
  };

  return (
    <section className={c.drawer} aria-labelledby="review-ops-h" id="review-ops" data-testid="review-ops">
      <div className={c.head}>
        <h3 id="review-ops-h">Review operations</h3>
        <span className={c.muted}>Newest first. Reversing puts each item the operation changed back to its own earlier value.</span>
        <Button variant="ghost" small icon="close" onClick={onClose}>
          Close
        </Button>
      </div>
      <p className={c.live} role="status" aria-live="polite" data-testid="review-ops-status">
        {result.text}
      </p>
      {result.res && <ItemFailures results={result.res.results} refOf={refOf} label="Items the reversal did not change" />}
      {error && <AvailabilityState kind="error" title={error} inline />}
      {ops && !ops.length && <AvailabilityState kind="empty" title="No review operations in this case yet." inline />}
      {ops && ops.length > 0 && (
        <div className={c.scroll}>
          <table className={c.table} aria-label="Review operations">
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Operation</th>
                <th scope="col">Scope</th>
                <th scope="col">Outcome</th>
                <th scope="col">
                  <span className={c.sr}>Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {ops.map((op) => (
                <tr key={op.op_id} data-op={op.op_id}>
                  <td>
                    <Timestamp value={op.at} zone={tz} />
                  </td>
                  <td>
                    {OP_NAME[op.action] ?? op.action}
                    {op.tag ? ` “${op.tag}”` : ""}
                    {op.reverses_op_id && <span className={c.muted}> of an earlier operation</span>}
                  </td>
                  <td>
                    {op.n_requested.toLocaleString("en-GB")} {op.n_requested === 1 ? "item" : "items"} in {files(op.file_ids)}
                  </td>
                  <td>
                    {op.n_applied.toLocaleString("en-GB")} applied
                    {op.n_failed ? `, ${op.n_failed} not applied` : ""}
                    {op.reversed_by ? " · reversed" : ""}
                  </td>
                  <td className={c.actions}>
                    <Button small variant="ghost" onClick={() => onReopen(op.op_id)}>
                      Select its items
                    </Button>
                    <Button
                      small
                      disabled={!op.reversible || busy !== null}
                      aria-label={`Reverse: ${OP_NAME[op.action] ?? op.action}, ${op.n_requested} items`}
                      title={reverseTitle(op)}
                      onClick={() => void reverse(op)}
                    >
                      {busy === op.op_id ? "Reversing…" : "Reverse"}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

const VIEW_STATUS: Record<string, string> = {
  revision_changed: "its exhibit was re-read or replaced since",
  not_in_case: "its exhibit or row is no longer in the case",
};

export type ViewDraft = Omit<WorkspaceViewIn, "name">;

/** Saved views: save the current place, open, update or delete one. `draft` is the current
 *  place (location, ticked refs, position); `onOpen` restores an opened view. */
export function ViewsDrawer({
  caseId,
  tz,
  currentViewId,
  draft,
  onOpen,
  onClose,
}: {
  caseId: string;
  tz: string;
  currentViewId: string | null;
  draft: () => ViewDraft;
  onOpen: (v: WorkspaceView) => void;
  onClose: () => void;
}) {
  const [views, setViews] = useState<WorkspaceViewSummary[] | null>(null);
  const [name, setName] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    reviewApi
      .views(caseId)
      .then((r) => setViews(r.views))
      .catch((err) => setStatus(errorText(err, "The saved views could not be read.")));
  }, [caseId]);
  useEffect(load, [load]);

  const act = async (fn: () => Promise<string>) => {
    setBusy(true);
    try {
      setStatus(await fn());
    } catch (err) {
      if (err instanceof ApiError && err.code === "view_conflict") setStatus("This view was changed in another tab or window after you opened it, so yours was not saved. The list shows the newer version.");
      else if (err instanceof ApiError && err.code === "view_not_found") setStatus("This view was deleted in another tab or window.");
      else setStatus(errorText(err, "The view could not be saved."));
    } finally {
      setBusy(false);
      load();
    }
  };
  const save = () =>
    act(async () => {
      const v = await reviewApi.saveView(caseId, { name, ...draft() });
      setName("");
      return `Saved “${v.name}”: ${v.n_refs} ticked ${v.n_refs === 1 ? "record" : "records"}${v.position ? ", with the current position" : ""}.`;
    });
  const update = (v: WorkspaceViewSummary) =>
    act(async () => {
      const u = await reviewApi.updateView(caseId, v.view_id, { name: v.name, ...draft() }, v.rev);
      return `Updated “${u.name}” with the current place.`;
    });
  const remove = (v: WorkspaceViewSummary) =>
    act(async () => {
      await reviewApi.deleteView(caseId, v.view_id, v.rev);
      return `Deleted “${v.name}”.`;
    });
  const open = (v: WorkspaceViewSummary) =>
    act(async () => {
      const full = await reviewApi.view(caseId, v.view_id);
      onOpen(full);
      return `Opened “${full.name}”.`;
    });

  return (
    <section className={c.drawer} aria-labelledby="views-h" id="workspace-views" data-testid="workspace-views">
      <div className={c.head}>
        <h3 id="views-h">Saved views</h3>
        <span className={c.muted}>A view keeps the Evidence view, scope, filters, ticked records and the last reviewed position.</span>
        <Button variant="ghost" small icon="close" onClick={onClose}>
          Close
        </Button>
      </div>
      <form
        className={c.form}
        onSubmit={(ev) => {
          ev.preventDefault();
          if (name.trim()) void save();
        }}
      >
        <label className={uiClass.field}>
          <span>Name for the current place</span>
          <input className={uiClass.input} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
        </label>
        <Button type="submit" variant="primary" small disabled={busy || !name.trim()}>
          Save view
        </Button>
      </form>
      <p className={c.live} role="status" aria-live="polite" data-testid="views-status">
        {status}
      </p>
      {views && !views.length && <AvailabilityState kind="empty" title="No saved views in this case yet." inline />}
      {views && views.length > 0 && (
        <div className={c.scroll}>
          <table className={c.table} aria-label="Saved views">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Ticked</th>
                <th scope="col">Last position</th>
                <th scope="col">Updated</th>
                <th scope="col">
                  <span className={c.sr}>Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {views.map((v) => (
                <tr key={v.view_id} data-view={v.view_id} aria-current={v.view_id === currentViewId || undefined}>
                  <td className={c.name}>
                    {v.name}
                    {v.view_id === currentViewId && <span className={c.muted}> · open</span>}
                  </td>
                  <td>{v.n_refs.toLocaleString("en-GB")}</td>
                  <td>{v.position_at ? <Timestamp value={v.position_at} zone={tz} /> : <span className={c.muted}>None</span>}</td>
                  <td>
                    <Timestamp value={v.updated} zone={tz} />
                  </td>
                  <td className={c.actions}>
                    <Button small disabled={busy} onClick={() => void open(v)} aria-label={`Open ${v.name}`}>
                      Open
                    </Button>
                    <Button small variant="ghost" disabled={busy} onClick={() => void update(v)} aria-label={`Update ${v.name} with the current place`}>
                      Update
                    </Button>
                    <Button small variant="ghost" disabled={busy} onClick={() => void remove(v)} aria-label={`Delete ${v.name}`}>
                      Delete
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** The saved refs of an opened view that are unavailable now, one per row with the reason. */
export function UnavailableRefs({ view }: { view: WorkspaceView }) {
  const rows = [...view.refs.map((r) => ({ r, what: "Ticked record" })), ...(view.position ? [{ r: view.position, what: "Last reviewed position" }] : [])].filter(
    (x) => x.r.status !== "available",
  );
  if (!rows.length) return null;
  return (
    <div className={c.drawer} data-testid="view-unavailable">
      <p className={c.warn} role="alert">
        {rows.length === 1 ? "One saved reference is" : `${rows.length} saved references are`} unavailable now. They are not selected; nothing was substituted for them.
      </p>
      <table className={c.table} aria-label="Unavailable saved references">
        <thead>
          <tr>
            <th scope="col">Saved as</th>
            <th scope="col">Item</th>
            <th scope="col">Why it is unavailable</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ r, what }, i) => (
            <tr key={`${r.artifact_id}.${i}`} data-status={r.status}>
              <td>{what}</td>
              <td>{itemLabel(r.artifact_id, () => r.ref)}</td>
              <td>{VIEW_STATUS[r.status] ?? r.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
