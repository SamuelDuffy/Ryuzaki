"use client";

// RP05: the artifact table's review columns, given through ArtifactTable's `columns`: a
// selection checkbox (click toggles, Shift-click extends a range) and the row's review record in
// words ("Reviewed · bookmarked · 2 tags · 1 note") under the row's notes. No chips.
import type { ArtifactRow } from "@/lib/api/artifacts";
import { STATE_NAME, type ReviewItemState } from "@/lib/api/review";
import { locatorKey } from "@/lib/api/artifacts";
import type { ArtifactColumn } from "./ArtifactTable";
import type { RangeSelection } from "./useRangeSelection";
import r from "./review.module.css";
import x from "@/components/case/evidence/evidence.module.css";

export function reviewText(it: ReviewItemState | undefined): string {
  if (!it) return "";
  const parts: string[] = [];
  if (it.state) parts.push(STATE_NAME[it.state]);
  if (it.bookmarked) parts.push("bookmarked");
  const nTags = it.tags.length;
  if (nTags) parts.push(nTags === 1 ? "1 tag" : `${nTags} tags`);
  if (it.n_notes) parts.push(it.n_notes === 1 ? "1 note" : `${it.n_notes} notes`);
  return parts.join(" · ");
}

export function selectColumn(sel: RangeSelection): ArtifactColumn {
  return {
    key: "select",
    head: <span className={r.srOnly}>Selected for review</span>,
    className: x.cSelect,
    cell: (row: ArtifactRow) => (
      <input
        type="checkbox"
        className={r.check}
        checked={sel.isSelected(row)}
        tabIndex={-1}
        onClick={(x) => {
          x.stopPropagation();
          if (x.shiftKey) sel.extend(row);
          else sel.toggle(row);
        }}
        onChange={() => undefined}
        aria-label={`Select ${row.ref.file_id} ${locatorKey(row.ref)}`}
      />
    ),
  };
}

/** The row's review record, in the table's Notes column (it wraps, so the table keeps its
 *  width), or as a column of its own when there is no Notes column. */
export function withReview(cols: ArtifactColumn[], stateOf: (row: ArtifactRow) => ReviewItemState | undefined): ArtifactColumn[] {
  const text = (row: ArtifactRow) => {
    const it = stateOf(row);
    return (
      <span className={r.review} data-review-state={it?.state ?? "unreviewed"}>
        {reviewText(it)}
      </span>
    );
  };
  const title = (row: ArtifactRow) => {
    const tags = stateOf(row)?.tags ?? [];
    return tags.length ? `Tags: ${tags.map((t) => t.tag).join(", ")}` : undefined;
  };
  if (!cols.some((c) => c.key === "notes")) return [...cols, { key: "review", head: "Review", cell: text, title }];
  return cols.map((c) =>
    c.key === "notes"
      ? {
          ...c,
          head: "Notes · review",
          title,
          cell: (row: ArtifactRow) => (
            <>
              {c.cell(row)}
              {text(row)}
            </>
          ),
        }
      : c,
  );
}
