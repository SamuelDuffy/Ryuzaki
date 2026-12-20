"use client";

// Small pieces shared by the Processing pages: run and request status words with their tone, a
// progress bar (committed and failed shares of a run or batch), and the links into a case.
import Link from "next/link";
import { RUN_LABEL, STATE_LABEL, type RequestState, type RunStatus } from "@/lib/api/lab";
import { Icon, type IconName } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import g from "@/components/global/global.module.css";

const RUN_TONE: Record<RunStatus, { tone?: string; icon: IconName }> = {
  awaiting_input: { tone: "muted", icon: "history" },
  running: { icon: "refresh" },
  succeeded: { tone: "ok", icon: "check" },
  completed_with_errors: { tone: "danger", icon: "warning" },
  cancelled: { tone: "muted", icon: "close" },
  abandoned: { tone: "muted", icon: "close" },
};

export function RunState({ status, testId }: { status: RunStatus; testId?: string }) {
  const t = RUN_TONE[status];
  return (
    <span className={g.state} data-tone={t.tone} data-testid={testId}>
      <Icon name={t.icon} size={13} />
      {RUN_LABEL[status]}
    </span>
  );
}

export function RequestStateText({ state }: { state: RequestState }) {
  return (
    <span className={g.state} data-tone={state === "closed" ? "muted" : undefined}>
      {STATE_LABEL[state]}
    </span>
  );
}

/** Committed and failed shares of `total`, as a thin bar with the counts in words. */
export function Progress({ done, failed, total, label }: { done: number; failed: number; total: number; label?: string }) {
  const pct = (n: number) => (total ? `${(100 * n) / total}%` : "0%");
  return (
    <span className={g.progress}>
      <span className={g.track} aria-hidden="true">
        <span className={g.fillOk} style={{ width: pct(done) }} />
        <span className={g.fillBad} style={{ width: pct(failed) }} />
      </span>
      <span className={g.progressText}>
        {label ?? `${done} of ${total} added`}
        {failed > 0 ? `, ${failed} failed` : ""}
      </span>
    </span>
  );
}

export const caseHref = (caseId: string) => `/case/${caseId}`;

/** The exhibit in the case's Evidence, scoped to it (the shape old links use, still routable). */
export const exhibitHref = (caseId: string, fileId: string) => `/case/${caseId}#evidence?f=${fileId}`;

export function CaseLink({ caseId, name }: { caseId: string; name: string }) {
  return (
    <Link href={caseHref(caseId)} className={u.link} onClick={(e) => e.stopPropagation()}>
      {name}
    </Link>
  );
}

export function ExhibitLink({ caseId, fileId }: { caseId: string; fileId: string }) {
  return (
    <Link href={exhibitHref(caseId, fileId)} className={`${u.link} ${g.mono}`} onClick={(e) => e.stopPropagation()}>
      {fileId}
    </Link>
  );
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
