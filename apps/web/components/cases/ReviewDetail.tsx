"use client";

// RP05: the "Review" section of the detail pane: the current item's review state, bookmark,
// tags and notes. Notes are anchored to the whole item, to a region of an image (in original
// pixels, drawn on a plan of the pixel grid, never on the pixels: those stay behind "Show
// image"), or to a span of a message's viewed text. Every edit carries the revision it was read
// at; a change made meanwhile in another tab is refused and the current record is shown.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import type { ArtifactRow, Polygon } from "@/lib/api/artifacts";
import {
  announceReview,
  onReview,
  REVIEW_STATES,
  reviewApi,
  reviewItem,
  STATE_NAME,
  type ReviewAction,
  type ReviewAnchor,
  type ReviewItemDetail,
  type ReviewNote,
  type ReviewStateFilter,
} from "@/lib/api/review";
import r from "./review.module.css";

/** The opened message's view, for a note on a span of its text. */
export type ViewedText = { view_sha256: string; text: string };

type AnchorKind = "whole" | "region" | "span";
type Box = { x: number; y: number; w: number; h: number };

const box = (p: Polygon) => {
  const xs = p.points.map((q) => q.x);
  const ys = p.points.map((q) => q.y);
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
};

function anchorText(a: ReviewAnchor): string {
  const loc = a.ref.locator;
  if (a.span) return `Text, characters ${a.span.start}–${a.span.end}`;
  if ((loc.kind === "image" || loc.kind === "page") && loc.region) {
    const b = box(loc.region);
    return `Region x ${b.x0}–${b.x1}, y ${b.y0}–${b.y1} px`;
  }
  return "Whole item";
}

function Plan({ width, height, region, label }: { width: number; height: number; region: Polygon; label: string }) {
  return (
    <svg className={r.plan} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label} data-testid="note-region-plan">
      <rect x={0} y={0} width={width} height={height} />
      <polygon points={region.points.map((p) => `${p.x},${p.y}`).join(" ")} />
    </svg>
  );
}

/** The span of the page's text selection inside the opened message text, in UTF-16 units. */
function selectedSpan(view: ViewedText | null): { start: number; end: number } | null {
  const el = document.querySelector('[data-testid="evidence-text"] p');
  const s = window.getSelection();
  if (!view || !el || !s || s.rangeCount === 0 || s.isCollapsed) return null;
  const range = s.getRangeAt(0);
  if (!el.contains(range.startContainer) || !el.contains(range.endContainer) || el.textContent !== view.text) return null;
  const pre = document.createRange();
  pre.selectNodeContents(el);
  pre.setEnd(range.startContainer, range.startOffset);
  const start = pre.toString().length;
  const end = start + range.toString().length;
  return end > start ? { start, end } : null;
}

export function ReviewDetail({
  caseId,
  row,
  viewed,
  searchId = null,
}: {
  caseId: string;
  row: ArtifactRow;
  viewed: ViewedText | null;
  /** RP04: the open search run (`s`); a bookmark made here keeps its breadcrumb. */
  searchId?: string | null;
}) {
  const [detail, setDetail] = useState<ReviewItemDetail | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [tag, setTag] = useState("");
  const [body, setBody] = useState("");
  const [kind, setKind] = useState<AnchorKind>("whole");
  const dims = row.dimensions;
  const [region, setRegion] = useState<Box>({ x: 0, y: 0, w: dims ? Math.ceil(dims.width / 2) : 1, h: dims ? Math.ceil(dims.height / 2) : 1 });
  const [span, setSpan] = useState<{ start: number; end: number } | null>(null);
  const [editing, setEditing] = useState<{ id: string; body: string } | null>(null);
  const aid = row.artifact_id;

  const load = useCallback(() => {
    reviewApi
      .item(caseId, aid)
      .then(setDetail)
      .catch((err: unknown) => setStatus(errorText(err, "The review of this item could not be read.")));
  }, [caseId, aid]);
  useEffect(load, [load]);
  const detailRef = useRef(detail);
  detailRef.current = detail;
  // Kept in step with the toolbar's bulk actions on this item. A bookmark made from the toolbar
  // also records the search breadcrumb, which only the item read carries: read it again then
  // (full-site review: the breadcrumb was missing until the item was reopened).
  useEffect(
    () =>
      onReview((items) => {
        const it = items.find((x) => x.artifact_id === aid);
        if (!it) return;
        const was = detailRef.current?.item;
        if (was && it.rev >= was.rev && it.bookmarked !== was.bookmarked) load();
        setDetail((d) => (d && it.rev >= d.item.rev ? { ...d, item: it } : d));
      }),
    [aid, load],
  );

  const item = detail?.item;
  const act = async (action: ReviewAction, extra: { tag?: string; tag_id?: string; search_id?: string } = {}) => {
    if (!item || busy) return;
    if (action === "bookmark" && searchId) extra = { ...extra, search_id: searchId };
    setBusy(true);
    try {
      const res = await reviewApi.bulk(caseId, { action, ...extra, items: [reviewItem(row.ref, item.rev)] });
      const it = res.results[0]?.item;
      if (it) {
        setDetail((d) => (d ? { ...d, item: it } : d));
        announceReview([it]);
      }
      if (action === "bookmark" || action === "unbookmark") load();
      setStatus("");
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.code === "review_conflict") {
        setStatus("This item was changed in another tab or window, so your change was not saved. Its current review is shown now.");
        const d = await reviewApi.item(caseId, aid).catch(() => null);
        if (d) {
          setDetail(d);
          announceReview([d.item]);
        }
      } else setStatus(errorText(err, "The review could not be saved."));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const anchor = (): ReviewAnchor | null => {
    if (kind === "region" && dims) {
      const x1 = Math.min(dims.width, region.x + region.w);
      const y1 = Math.min(dims.height, region.y + region.h);
      const points = [
        { x: region.x, y: region.y },
        { x: x1, y: region.y },
        { x: x1, y: y1 },
        { x: region.x, y: y1 },
      ];
      return { ref: { ...row.ref, locator: { kind: "image", region: { points } } } };
    }
    if (kind === "span" && viewed && span) return { ref: row.ref, span: { view_sha256: viewed.view_sha256, ...span } };
    return { ref: row.ref };
  };

  const noteFailure = (err: unknown) => {
    if (err instanceof ApiError && err.code === "note_conflict")
      return "This note was changed in another tab or window, so yours was not saved. Copy your text; the newer note is shown now.";
    if (err instanceof ApiError && err.code === "ref_not_found") return "That region is outside the image.";
    return errorText(err, "The note could not be saved.");
  };

  const addNote = async () => {
    const a = anchor();
    if (!a || !body.trim() || busy) return;
    setBusy(true);
    try {
      const n = await reviewApi.addNote(caseId, a, body);
      setDetail((d) => (d ? { item: { ...d.item, n_notes: d.item.n_notes + 1 }, notes: [...d.notes, n] } : d));
      if (item) announceReview([{ ...item, n_notes: item.n_notes + 1 }]);
      setBody("");
      setStatus("Note saved.");
    } catch (err) {
      setStatus(noteFailure(err));
    } finally {
      setBusy(false);
    }
  };

  const saveEdit = async (n: ReviewNote) => {
    if (!editing || !editing.body.trim()) return;
    try {
      const saved = await reviewApi.editNote(caseId, n.note_id, editing.body, n.rev);
      setDetail((d) => (d ? { ...d, notes: d.notes.map((x) => (x.note_id === n.note_id ? saved : x)) } : d));
      setEditing(null);
      setStatus("Note saved.");
    } catch (err) {
      setStatus(noteFailure(err));
      load();
    }
  };

  const remove = async (n: ReviewNote) => {
    try {
      await reviewApi.deleteNote(caseId, n.note_id, n.rev);
      setDetail((d) => (d ? { item: { ...d.item, n_notes: Math.max(0, d.item.n_notes - 1) }, notes: d.notes.filter((x) => x.note_id !== n.note_id) } : d));
      if (item) announceReview([{ ...item, n_notes: Math.max(0, item.n_notes - 1) }]);
      setStatus("Note deleted.");
    } catch (err) {
      setStatus(noteFailure(err));
      load();
    }
  };

  const current: ReviewStateFilter = item?.state ?? "unreviewed";
  const draft = anchor();
  const draftRegion = draft && (draft.ref.locator.kind === "image" ? draft.ref.locator.region : null);

  return (
    <section className={r.section} aria-labelledby="review-detail-h" data-testid="review-detail">
      <h3 id="review-detail-h">Review</h3>
      {!detail ? (
        <p className={r.live}>Reading the review…</p>
      ) : (
        <>
          <div className={r.states} role="group" aria-label="Review state">
            {REVIEW_STATES.map((s) => (
              <button
                key={s}
                type="button"
                className={r.btn}
                aria-pressed={current === s}
                disabled={busy}
                onClick={() => current !== s && void act(s)}
              >
                {STATE_NAME[s]}
              </button>
            ))}
          </div>
          <div className={r.inline}>
            <button type="button" className={r.btn} aria-pressed={!!item?.bookmarked} disabled={busy} onClick={() => void act(item?.bookmarked ? "unbookmark" : "bookmark")}>
              {item?.bookmarked ? "Bookmarked" : "Bookmark"}
            </button>
          </div>
          {item?.bookmarked && detail.breadcrumb && (
            <p className={r.live} data-testid="bookmark-breadcrumb">
              Found by search{detail.breadcrumb.rank ? `, result ${detail.breadcrumb.rank}` : ""} · run{" "}
              {new Date(detail.breadcrumb.created_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })} · snapshot{" "}
              {detail.breadcrumb.snapshot_id.slice(0, 8)}
            </p>
          )}

          <h4>Tags</h4>
          {item?.tags.length ? (
            <ul className={r.list} aria-label="Tags of this item">
              {item.tags.map((t) => (
                <li key={t.tag_id}>
                  <span>{t.tag}</span>
                  <button type="button" className={r.btnQuiet} onClick={() => void act("untag", { tag_id: t.tag_id })} aria-label={`Remove tag ${t.tag}`}>
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className={r.live}>No tags.</p>
          )}
          <form
            className={r.inline}
            onSubmit={(x) => {
              x.preventDefault();
              if (tag.trim()) void act("tag", { tag }).then((ok) => ok && setTag(""));
            }}
          >
            <label className={r.field}>
              <span>Add a tag</span>
              <input id="review-detail-tag" value={tag} maxLength={40} onChange={(x) => setTag(x.target.value)} />
            </label>
            <button type="submit" className={r.btn} disabled={busy || !tag.trim()}>
              Add
            </button>
          </form>

          <h4>Notes</h4>
          {detail.notes.length ? (
            <div aria-label="Notes on this item" role="list">
              {detail.notes.map((n) => {
                const loc = n.anchor.ref.locator;
                const reg = loc.kind === "image" ? loc.region : null;
                return (
                  <div key={n.note_id} className={r.note} role="listitem" data-testid="review-note">
                    <span className={r.noteMeta}>
                      {anchorText(n.anchor)}
                      {n.stale ? " · stale anchor: the exhibit changed since" : ""} · {new Date(n.updated).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}
                    </span>
                    {reg && dims && <Plan width={dims.width} height={dims.height} region={reg} label="Note region on the image’s pixel grid" />}
                    {editing?.id === n.note_id ? (
                      <>
                        <label className={r.field}>
                          <span>Note</span>
                          <textarea value={editing.body} maxLength={4000} onChange={(x) => setEditing({ id: n.note_id, body: x.target.value })} />
                        </label>
                        <span className={r.noteActions}>
                          <button type="button" className={r.btn} onClick={() => void saveEdit(n)}>
                            Save
                          </button>
                          <button type="button" className={r.btnQuiet} onClick={() => setEditing(null)}>
                            Cancel
                          </button>
                        </span>
                      </>
                    ) : (
                      <>
                        <p>{n.body}</p>
                        <span className={r.noteActions}>
                          <button type="button" className={r.btnQuiet} onClick={() => setEditing({ id: n.note_id, body: n.body })}>
                            Edit
                          </button>
                          <button type="button" className={r.btnQuiet} onClick={() => void remove(n)}>
                            Delete
                          </button>
                        </span>
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <p className={r.live}>No notes.</p>
          )}

          <form
            className={r.section}
            onSubmit={(x) => {
              x.preventDefault();
              void addNote();
            }}
          >
            <fieldset className={r.anchorPick}>
              <legend>Note on</legend>
              <label>
                <input type="radio" name="note-anchor" checked={kind === "whole"} onChange={() => setKind("whole")} />
                This item
              </label>
              {row.kind === "image" && dims && (
                <label>
                  <input type="radio" name="note-anchor" checked={kind === "region"} onChange={() => setKind("region")} />
                  This region
                </label>
              )}
              {row.kind === "message" && (
                <label>
                  <input type="radio" name="note-anchor" checked={kind === "span"} disabled={!viewed} onChange={() => setKind("span")} />
                  This span of the text{viewed ? "" : " (open the message first)"}
                </label>
              )}
            </fieldset>
            {kind === "region" && dims && (
              <>
                <div className={r.region}>
                  {(["x", "y", "w", "h"] as const).map((k) => (
                    <label key={k} className={r.field}>
                      <span>{{ x: "Left", y: "Top", w: "Width", h: "Height" }[k]} (px)</span>
                      <input
                        type="number"
                        min={k === "w" || k === "h" ? 1 : 0}
                        max={k === "x" || k === "w" ? dims.width : dims.height}
                        value={region[k]}
                        onChange={(x) => setRegion({ ...region, [k]: Math.max(0, Math.round(Number(x.target.value) || 0)) })}
                      />
                    </label>
                  ))}
                </div>
                {draftRegion && <Plan width={dims.width} height={dims.height} region={draftRegion} label="Region for the new note" />}
              </>
            )}
            {kind === "span" && (
              <div className={r.inline}>
                <button type="button" className={r.btn} onClick={() => setSpan(selectedSpan(viewed))}>
                  Use selected text
                </button>
                <span className={r.live}>{span ? `Characters ${span.start}–${span.end}` : "Select words in the message text, then use them."}</span>
              </div>
            )}
            <label className={r.field}>
              <span>New note</span>
              <textarea id="review-note-body" value={body} maxLength={4000} onChange={(x) => setBody(x.target.value)} />
            </label>
            <div className={r.inline}>
              <button type="submit" className={r.btn} disabled={busy || !body.trim() || (kind === "span" && !span)}>
                Add note
              </button>
            </div>
          </form>
        </>
      )}
      <p className={r.live} role="status" aria-live="polite">
        {status}
      </p>
    </section>
  );
}
