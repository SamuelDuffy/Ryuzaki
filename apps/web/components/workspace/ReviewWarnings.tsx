"use client";

import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "@/lib/api/client";
import type { PlanReviewRequest, PlanReviewResponse } from "@/lib/api/types";
import s from "./workspace.module.css";

/** `off`: no pair to check. `running`: asked, no answer yet. `unavailable`: the service could
 *  not be reached (or refused), so the checks didn't run. `done`: `review` holds the answer. */
export type ReviewState = "off" | "running" | "unavailable" | "done";

export type PlanReview = { review: PlanReviewResponse | null; state: ReviewState };

export const REVIEW_UNAVAILABLE = "Automatic checks didn’t run: the Ryuzaki service isn’t available.";
export const REVIEW_RUNNING = "Running the automatic checks…";
export const REVIEW_NONE = "None of the fixed pre-compare checks fired. This is not a check of the writing.";

/**
 * Automatic pre-compare checks (A7). Asks POST /v1/plan-review once per distinct request and
 * returns its warnings with the state of the request. Warnings never block Compare and never
 * change a choice: they are shown next to the checks for the examiner to weigh. With a saved
 * case, each distinct review is recorded once in the case history (ids only).
 */
export function usePlanReview(req: PlanReviewRequest | null, client: ApiClient): PlanReview {
  const key = req ? JSON.stringify(req) : "";
  /** Requests already sent (so a pair is reviewed, and recorded, once). */
  const asked = useRef(new Set<string>());
  const [done, setDone] = useState<Record<string, PlanReviewResponse>>({});
  const [failed, setFailed] = useState<Record<string, true>>({});

  useEffect(() => {
    if (!key || asked.current.has(key)) return;
    asked.current.add(key);
    client
      .planReview(JSON.parse(key) as PlanReviewRequest)
      .then((res) => {
        setDone((m) => ({ ...m, [key]: res }));
        setFailed((m) => {
          if (!m[key]) return m;
          const next = { ...m };
          delete next[key];
          return next;
        });
      })
      // Service off or demo mode: no warnings, nothing made up; ask again next time.
      .catch(() => {
        asked.current.delete(key);
        setFailed((m) => ({ ...m, [key]: true }));
      });
  }, [key, client]);

  if (!key) return { review: null, state: "off" };
  if (done[key]) return { review: done[key], state: "done" };
  return { review: null, state: failed[key] ? "unavailable" : "running" };
}

/** One short line for a screen reader's status region: the count, not each warning. */
export function reviewStatusText({ review, state }: PlanReview): string {
  if (state === "running") return REVIEW_RUNNING;
  if (state === "unavailable") return REVIEW_UNAVAILABLE;
  if (state !== "done" || !review) return "";
  const n = review.warnings.length;
  return n === 0 ? "No automatic checks flagged" : `${n} automatic check${n === 1 ? "" : "s"} flagged`;
}

/** The warnings as items of a checks list, in the existing check style (hollow dot: to weigh,
 *  not a problem that blocks). Items are not announced one by one: pair them with a status line
 *  that gives the count (`reviewStatusText`). */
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
        <li
          key={w.id}
          className={s.check}
          data-testid="review-warning"
          data-warning-id={w.id}
          aria-live="off"
        >
          <span className={s.dot_todo} aria-hidden="true" />
          <span>
            {lead ? `${lead} ` : <span className={s.srOnly}>Automatic check, does not block: </span>}
            {w.text} <span className={s.factNote}>{w.action}</span>
          </span>
        </li>
      ))}
    </>
  );
}
