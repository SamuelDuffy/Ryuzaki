"use client";

// Case > Reports: the comparison reports of the case (each opens its report page, which names
// its calibration population), and the record of packages and exports made from the case (from
// the case history). New evidence packages are built from a selection in Evidence through the
// audited exhibit builder.
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { CaseComparison, CaseEvent } from "@/lib/api/types";
import { describeEvent } from "@/lib/caseHistory";
import { strength } from "@/components/workspace/WorkspaceReport";
import { useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  ButtonLink,
  DataTable,
  HelpTip,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import o from "../overview/overview.module.css";

const VERDICT: Record<string, string> = {
  SUPPORTS: "Supports",
  INCONSISTENT: "Inconsistent",
  INCONCLUSIVE: "Inconclusive",
};
const EXPORTS = new Set([
  "exhibit_package_created",
  "case_exported",
  "report_exported",
  "derivative_approved",
  "findings_report_exported",
  "examiner_report_issued",
  "examiner_report_downloaded",
]);

function ExportRecord({
  withheld,
  events,
  columns,
}: {
  withheld: boolean;
  events: CaseEvent[] | null | "error";
  columns: Column<CaseEvent>[];
}) {
  if (withheld)
    return (
      <div className={o.pad}>
        <AvailabilityState
          kind="unavailable"
          title="Withheld during the review session"
          inline
        />
      </div>
    );
  if (events === null)
    return <p className={o.pad}>Reading the case history…</p>;
  if (events === "error")
    return (
      <div className={o.pad}>
        <AvailabilityState
          kind="unavailable"
          title="History unavailable"
          inline
        >
          The case history could not be read.
        </AvailabilityState>
      </div>
    );
  return (
    <DataTable
      caption="Packages and exports made from this case"
      hideCaption
      columns={columns}
      rows={events}
      rowKey={(e) => String(e.seq)}
      empty="No package or export yet."
    />
  );
}

export default function ReportsList() {
  const w = useWorkspace();
  const { review, base } = useCaseShell();
  const k = w.caseData;
  const [events, setEvents] = useState<CaseEvent[] | null | "error">(null);
  useEffect(() => {
    if (review.active) return;
    let live = true;
    api
      .getCaseHistory(k.case_id)
      .then(
        (h) =>
          live &&
          setEvents(h.events.filter((e) => EXPORTS.has(e.event)).reverse()),
      )
      .catch(() => live && setEvents("error"));
    return () => {
      live = false;
    };
  }, [k.case_id, w.epoch, review.active]);

  const href = (c: CaseComparison) => {
    const known = c.known[0]?.file_id;
    const q = new URLSearchParams({
      case: k.case_id,
      questioned: c.questioned.file_id,
      ...(known ? { known } : {}),
    });
    return `/report/${encodeURIComponent(c.job_id)}?${q}`;
  };
  const cols: Column<CaseComparison>[] = [
    {
      id: "time",
      header: "Run",
      cell: (c) => <Timestamp value={c.time} />,
      sortValue: (c) => c.time,
      width: "190px",
      nowrap: true,
    },
    {
      id: "q",
      header: "Questioned",
      cell: (c) => (
        <>
          {c.questioned.account}{" "}
          <span className={u.muted}>{c.questioned.file_id}</span>
        </>
      ),
      sortValue: (c) => c.questioned.account,
    },
    {
      id: "k",
      header: "Known",
      cell: (c) => (
        <>
          {c.known.map((x) => x.account).join(" + ")}{" "}
          <span className={u.muted}>
            {[...new Set(c.known.map((x) => x.file_id))].join(", ")}
          </span>
        </>
      ),
    },
    {
      id: "result",
      header: "Result",
      cell: (c) => (
        <>
          {VERDICT[c.decision] ?? c.decision}
          {c.log10_likelihood_ratio != null && (
            <span className={u.muted}>
              {" "}
              · {strength(c.log10_likelihood_ratio)}
            </span>
          )}
        </>
      ),
      sortValue: (c) => c.decision,
      width: "24%",
    },
    {
      id: "open",
      header: "Report",
      cell: (c) => (
        <a href={href(c)} className={u.link}>
          Open report
        </a>
      ),
      width: "110px",
    },
  ];
  const ecols: Column<CaseEvent>[] = [
    {
      id: "time",
      header: "Time",
      cell: (e) => <Timestamp value={e.time} />,
      sortValue: (e) => e.time,
      width: "190px",
      nowrap: true,
    },
    { id: "what", header: "Record", cell: (e) => describeEvent(e) },
  ];

  return (
    <div className={o.stack}>
      <Panel
        title="Comparison reports"
        titleId="reports-h"
        meta={`${k.comparisons.length}`}
        help={
          <HelpTip title="Comparison reports">
            One report per comparison run in this case. Each states its result,
            its strength and the population it was calibrated on.
          </HelpTip>
        }
        flush
      >
        <DataTable
          caption="Comparison reports of this case, newest first"
          hideCaption
          columns={cols}
          rows={k.comparisons}
          rowKey={(c) => c.job_id}
          defaultSort={{ column: "time", dir: "desc" }}
          onOpen={(c) => window.location.assign(href(c))}
          empty={
            <AvailabilityState
              kind="empty"
              title="No comparison yet"
              inline
              action={{ label: "Open Compare", href: `${base}/compare` }}
            >
              Reports appear here when a comparison is run in this case.
            </AvailabilityState>
          }
          data-testid="reports-table"
        />
      </Panel>
      <Panel
        title="Packages and exports"
        titleId="exports-h"
        actions={
          <ButtonLink href={`${base}#evidence`} small icon="evidence">
            Select evidence to package
          </ButtonLink>
        }
        help={
          <HelpTip title="Packages and exports">
            Evidence packages are built from rows you select in Evidence (Build
            exhibit), and record what they include and leave out. The record
            below comes from the case history.
          </HelpTip>
        }
        flush
      >
        <ExportRecord
          withheld={!!review.active}
          events={events}
          columns={ecols}
        />
      </Panel>
    </div>
  );
}
