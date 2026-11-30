"use client";

import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "@/lib/api/client";
import type { PlanReviewRequest, PlanReviewResponse } from "@/lib/api/types";
import s from "./workspace.module.css";

/**
 * Skeptical reviewer (A7). Asks POST /v1/plan-review once per distinct request and returns its
 * warnings. Warnings never block Compare and never change a choice: they are shown next to the
 * checks for the examiner to weigh. If the service can't be reached nothing is shown (the
 * deterministic gate checks stay as they are). With a saved case, each distinct review is
 * recorded once in the case history (ids only).
 */
export function usePlanReview(
  req: PlanReviewRequest | null,
  client: ApiClient,
): PlanReviewResponse | null {
  const key = req ? JSON.stringify(req) : "";
  /** Requests already sent (so a pair is reviewed, and recorded, once). */
  const asked = useRef(new Set<string>());
  const [done, setDone] = useState<Record<string, PlanReviewResponse>>({});

  useEffect(() => {
    if (!key || asked.current.has(key)) return;
    asked.current.add(key);
    client
      .planReview(JSON.parse(key) as PlanReviewRequest)
      .then((res) => setDone((m) => ({ ...m, [key]: res })))
      // Service off or demo mode: no warnings, nothing made up; ask again next time.
      .catch(() => asked.current.delete(key));
  }, [key, client]);

  return key ? (done[key] ?? null) : null;
}

/** The warnings as items of a checks list, in the existing check style (hollow dot: to weigh,
 *  not a problem that blocks). */
export function ReviewItems({
  review,
  lead,
}: {
  review: PlanReviewResponse | null;
  /** Visible lead-in, used where the items sit among the gate checks. */
  lead?: string;
}) {
  if (!review) return null;
  return (
    <>
      {review.warnings.map((w) => (
        <li key={w.id} className={s.check} data-testid="review-warning" data-warning-id={w.id}>
          <span className={s.dot_todo} aria-hidden="true" />
          <span>
            <span className={s.srOnly}>Reviewer warning, does not block: </span>
            {lead ? `${lead} ` : ""}
            {w.text} <span className={s.factNote}>{w.action}</span>
          </span>
        </li>
      ))}
    </>
  );
}
