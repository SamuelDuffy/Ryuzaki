"use client";

// RP05: the sidebar's review facets (the ScopeSidebar `sections` slot), on the Evidence tab:
// how many items of the current scope are unreviewed, reviewed, for follow-up or not relevant,
// how many are bookmarked, and each tag's count, one per row. Ticking them filters the artifact
// table through the URL keys `rv` (states), `bm=1` and `tg` (a tag id: a digest, never its
// label). Counts are the table's over the scope with the review filters removed.
import { useEffect, useState } from "react";
import { artifactsApi } from "@/lib/api/artifacts";
import { onReview, REVIEW_STATES, STATE_NAME, type ReviewFacets as Facets, type ReviewStateFilter } from "@/lib/api/review";
import { scopeBounds } from "@/lib/caseScope";
import m from "./modules.module.css";
import r from "./review.module.css";
import { useWorkspace } from "./workspace";

export function ReviewFacets() {
  const { caseData, loc, go, epoch } = useWorkspace();
  const caseId = caseData.case_id;
  const sc = loc.scope;
  const bounds = scopeBounds(sc);
  const enabled = loc.tab === "evidence";
  const key = JSON.stringify([sc.fileIds, sc.accountRefs, sc.kinds, bounds.start ?? "", bounds.end ?? "", epoch]);
  const [facets, setFacets] = useState<Facets | null>(null);
  const [again, setAgain] = useState(0);

  useEffect(() => onReview(() => setAgain((n) => n + 1)), []);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    const [fileIds, accountRefs, kinds, start, end] = JSON.parse(key) as [string[], string[], (typeof sc.kinds)[number][], string, string];
    artifactsApi
      .page(caseId, { fileIds, accountRefs, kinds, start: start || undefined, end: end || undefined, limit: 1 })
      .then((p) => live && setFacets(p.review ?? null))
      .catch(() => live && setFacets(null));
    return () => {
      live = false;
    };
  }, [caseId, key, enabled, again]);

  if (!enabled) return null;
  const states = (loc.params.rv ?? "").split(",").filter(Boolean) as ReviewStateFilter[];
  const flip = (s: ReviewStateFilter) => {
    const next = states.includes(s) ? states.filter((x) => x !== s) : [...states, s];
    go({ merge: { rv: next.length ? [...next].sort().join(",") : undefined, op: undefined } });
  };
  const tg = loc.params.tg ?? "";
  const n = (s: ReviewStateFilter) => (facets ? (facets.states[s] ?? 0).toLocaleString("en-GB") : "–");

  return (
    <section className={m.sideSec} role="group" aria-label="Review" data-testid="review-facets">
      <p className={m.listHead}>
        <span>Review</span>
        <span className={m.listCount}>{facets ? facets.n_rows.toLocaleString("en-GB") : "–"}</span>
      </p>
      <ul className={m.rows}>
        {REVIEW_STATES.map((s) => (
          <li key={s}>
            <label className={r.facetRow}>
              <input type="checkbox" checked={states.includes(s)} onChange={() => flip(s)} aria-label={STATE_NAME[s]} />
              <span className={r.facetName}>{STATE_NAME[s]}</span>
              <span className={r.facetNum} data-review-count={s}>
                {n(s)}
              </span>
            </label>
          </li>
        ))}
        <li>
          <label className={r.facetRow}>
            <input
              type="checkbox"
              checked={loc.params.bm === "1"}
              onChange={() => go({ merge: { bm: loc.params.bm === "1" ? undefined : "1", op: undefined } })}
              aria-label="Bookmarked only"
            />
            <span className={r.facetName}>Bookmarked</span>
            <span className={r.facetNum} data-review-count="bookmarked">
              {facets ? facets.n_bookmarked.toLocaleString("en-GB") : "–"}
            </span>
          </label>
        </li>
      </ul>
      {facets && facets.tags.length > 0 && (
        <>
          <p className={m.listHead}>
            <span>Record tags</span>
            <span className={m.listCount}>{facets.tags.length}</span>
          </p>
          <ul className={m.rows} aria-label="Record tags">
            <li>
              <label className={r.facetRow}>
                <input type="radio" name="review-tag" checked={!tg} onChange={() => go({ merge: { tg: undefined, op: undefined } })} />
                <span className={r.facetName}>Any tag or none</span>
              </label>
            </li>
            {facets.tags.map((t) => (
              <li key={t.tag_id}>
                <label className={r.facetRow}>
                  <input type="radio" name="review-tag" checked={tg === t.tag_id} onChange={() => go({ merge: { tg: t.tag_id, op: undefined } })} />
                  <span className={r.facetName}>{t.tag}</span>
                  <span className={r.facetNum}>{t.n_rows.toLocaleString("en-GB")}</span>
                </label>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
