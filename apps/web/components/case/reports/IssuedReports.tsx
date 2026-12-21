"use client";

// Reports > Issued reports (FF12): the immutable export record of every examiner report issued
// from the case, newest first. Reopening one (`ir` in the URL, so it survives a reload or a
// restart) checks the kept ZIP against the SHA-256 the case history recorded, shows the retained
// document in the preview, and resolves each citation again: a record deleted, replaced or
// revoked since is listed with its reason. Downloads are the exact retained bytes (recorded).
import { useEffect, useMemo, useState } from "react";
import { errorText, retentionWarns } from "@/lib/api/client";
import {
  blobSha256,
  examinerReportApi,
  type ExaminerReportRecord,
  type ExaminerReportReopened,
} from "@/lib/api/examinerReport";
import { useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  HelpTip,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { refLabel, saveBlob } from "../findings/refs";
import f from "../findings/findings.module.css";
import r from "./reports.module.css";

const INTEGRITY: Record<string, string> = {
  verified:
    "Verified: the kept bytes have the SHA-256 recorded in the case history",
  changed:
    "Changed: the kept bytes differ from the SHA-256 recorded in the case history",
  missing: "Missing: the retained report is no longer kept with the case",
};

function included(x: ExaminerReportRecord): string {
  const parts = [
    x.note_text ? "note text" : "",
    x.n_originals
      ? `${x.n_originals} original${x.n_originals === 1 ? "" : "s"}`
      : "",
    x.n_previews
      ? `${x.n_previews} preview${x.n_previews === 1 ? "" : "s"}`
      : "",
    x.n_redacted ? `${x.n_redacted} redacted` : "",
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : "References only";
}

function citationsNow(
  opened: ExaminerReportReopened,
  nExpired: number,
): string {
  const doc = opened.document;
  if (!doc) return "Not checked: the retained report can't be read";
  if (nExpired)
    return `${nExpired} of ${opened.citations_now.length} no longer resolve in the case (the retained report is unchanged)`;
  const before = doc.n_unavailable
    ? `, except ${doc.n_unavailable} already unresolved at issue`
    : "";
  return `All ${opened.citations_now.length} still resolve as issued${before}`;
}

export function IssuedReports({
  refresh,
  opened,
  onOpened,
}: {
  refresh: number;
  opened: ExaminerReportReopened | null;
  onOpened: (x: ExaminerReportReopened | null) => void;
}) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const open = w.loc.params.ir ?? "";
  const [rows, setRows] = useState<ExaminerReportRecord[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [ack, setAck] = useState<{ text: string; part: "zip" | "html" } | null>(
    null,
  );

  useEffect(() => {
    let live = true;
    examinerReportApi
      .list(caseId)
      .then((x) => live && setRows(x.reports))
      .catch(
        (e: unknown) =>
          live &&
          setError(errorText(e, "The issued reports could not be read.")),
      );
    return () => {
      live = false;
    };
  }, [caseId, refresh, w.epoch]);

  useEffect(() => {
    if (!open) {
      onOpened(null);
      return;
    }
    let live = true;
    setNote("");
    examinerReportApi
      .reopen(caseId, open)
      .then((x) => live && onOpened(x))
      .catch(
        (e: unknown) =>
          live && setError(errorText(e, "The report could not be reopened.")),
      );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, open, refresh, w.epoch]);

  const cols: Column<ExaminerReportRecord>[] = useMemo(
    () => [
      {
        id: "issued",
        header: "Issued",
        cell: (x) => <Timestamp value={x.issued_at} />,
        sortValue: (x) => x.issued_at,
        width: "190px",
      },
      {
        id: "report",
        header: "Report",
        cell: (x) => x.report_id.slice(0, 8),
        mono: true,
        width: "90px",
      },
      {
        id: "findings",
        header: "Findings",
        cell: (x) => x.n_findings,
        align: "end",
        width: "80px",
      },
      {
        id: "records",
        header: "Cited records",
        cell: (x) => (
          <>
            {x.n_records}
            {x.n_unavailable > 0 && (
              <span className={f.warnText}>
                {" "}
                · {x.n_unavailable} unresolved at issue
              </span>
            )}
          </>
        ),
        width: "160px",
      },
      { id: "included", header: "Included", cell: (x) => included(x) },
      {
        id: "sha",
        header: "ZIP SHA-256",
        cell: (x) => x.package_sha256.slice(0, 16),
        mono: true,
        width: "150px",
      },
      {
        id: "open",
        header: "",
        headerText: "Reopen",
        cell: (x) => (
          <Button
            small
            variant={x.report_id === open ? "primary" : "ghost"}
            aria-label={`Reopen report ${x.report_id.slice(0, 8)}`}
            onClick={() =>
              w.go({ merge: { ir: x.report_id === open ? "" : x.report_id } })
            }
          >
            {x.report_id === open ? "Opened" : "Reopen"}
          </Button>
        ),
        width: "100px",
      },
    ],
    [open, w],
  );

  const download = async (part: "zip" | "html", retentionAck = false) => {
    if (!opened) return;
    setBusy(true);
    setError("");
    setNote("");
    try {
      const rec = opened.record;
      const blob = await examinerReportApi.download(
        caseId,
        rec.report_id,
        part,
        retentionAck,
      );
      const name =
        part === "zip"
          ? rec.file_name
          : rec.file_name.replace(/\.zip$/, ".html");
      saveBlob(name, blob);
      setAck(null);
      if (part === "zip") {
        const sha = await blobSha256(blob);
        setNote(
          sha === rec.package_sha256
            ? `Downloaded the retained ZIP; its SHA-256 ${sha.slice(0, 16)} is the one recorded at issue. Recorded in the case history.`
            : `The downloaded bytes do not match the recorded SHA-256.`,
        );
      } else
        setNote(
          "Downloaded the printable page from the retained report. Recorded in the case history.",
        );
    } catch (e) {
      if (retentionWarns(e))
        setAck({
          text: errorText(
            e,
            "The case's retention policy asks you to acknowledge a warning first.",
          ),
          part,
        });
      else setError(errorText(e, "The report could not be downloaded."));
    } finally {
      setBusy(false);
    }
  };

  const doc = opened?.document ?? null;
  const expired =
    opened && doc
      ? opened.citations_now.filter(
          (c, i) =>
            c.status !== "available" && doc.records[i]?.status === "available",
        )
      : [];

  return (
    <Panel
      title="Issued reports"
      titleId="issued-reports-h"
      flush
      data-testid="issued-reports"
      help={
        <HelpTip title="Issued reports">
          Every examiner report issued from this case, kept unchanged. Reopen
          one to check its bytes against the SHA-256 the case history recorded,
          see it in the preview and list citations that no longer resolve.
          Downloads are the exact retained version.
        </HelpTip>
      }
    >
      {error && (
        <p className={f.pad} role="alert">
          <span className={f.error}>{error}</span>
        </p>
      )}
      {rows === null && !error && (
        <p className={f.pad}>Reading the issued reports…</p>
      )}
      {rows && (
        <DataTable
          caption="Issued examiner reports"
          hideCaption
          columns={cols}
          rows={rows}
          rowKey={(x) => x.report_id}
          rowAttrs={(x) => ({ "data-report": x.report_id })}
          empty="No report issued yet."
        />
      )}
      {opened && (
        <section
          className={r.detail}
          aria-label="Reopened report"
          data-testid="reopened-report"
        >
          <div className={r.detailHead}>
            <h3>Report {opened.record.report_id.slice(0, 8)}</h3>
            <div className={f.actions}>
              <Button
                small
                variant="primary"
                icon="arrow-down"
                disabled={busy || !doc}
                onClick={() => void download("zip")}
              >
                Download retained ZIP
              </Button>
              <Button
                small
                disabled={busy || !doc}
                onClick={() => void download("html")}
              >
                Download printable page
              </Button>
              <Button
                small
                variant="ghost"
                onClick={() => w.go({ merge: { ir: "" } })}
              >
                Close
              </Button>
            </div>
          </div>
          <dl className={r.facts}>
            <dt>Integrity</dt>
            <dd
              data-testid="report-integrity"
              className={
                opened.integrity.status === "verified" ? undefined : f.warnText
              }
            >
              {INTEGRITY[opened.integrity.status]}
            </dd>
            <dt>Recorded SHA-256</dt>
            <dd className={u.mono} data-testid="recorded-sha">
              {opened.integrity.recorded_sha256 ?? "not in the case history"}
            </dd>
            <dt>Case history entry</dt>
            <dd>
              #{opened.record.audit.seq}{" "}
              <span className={u.mono}>
                {opened.record.audit.entry_sha256.slice(0, 16)}
              </span>
            </dd>
            <dt>report.json SHA-256</dt>
            <dd className={u.mono}>{opened.record.report_sha256}</dd>
            <dt>Exhibit manifest</dt>
            <dd className={u.mono}>{opened.record.exhibit_manifest_sha256}</dd>
            <dt>Citations now</dt>
            <dd data-testid="citations-now">
              {citationsNow(opened, expired.length)}
            </dd>
          </dl>
          {expired.length > 0 && (
            <table
              className={r.table}
              aria-label="Citations that expired since the report was issued"
            >
              <thead>
                <tr>
                  <th scope="col">Record</th>
                  <th scope="col">Reference</th>
                  <th scope="col">Now</th>
                </tr>
              </thead>
              <tbody>
                {expired.map((c) => (
                  <tr key={c.index}>
                    <td>R{c.index + 1}</td>
                    <td>{c.ref ? refLabel(c.ref) : "malformed"}</td>
                    <td className={f.warnText}>{c.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {!doc && (
            <AvailabilityState
              kind="unavailable"
              title="Download refused"
              inline
            >
              {opened.integrity.detail}
            </AvailabilityState>
          )}
          {ack && (
            <div className={f.ack} role="alert">
              <p>{ack.text}</p>
              <div className={f.actions}>
                <Button
                  variant="primary"
                  disabled={busy}
                  onClick={() => void download(ack.part, true)}
                >
                  Acknowledge and download (recorded)
                </Button>
                <Button variant="ghost" onClick={() => setAck(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}
          {note && (
            <p className={f.note} role="status">
              {note}
            </p>
          )}
        </section>
      )}
    </Panel>
  );
}
