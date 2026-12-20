"use client";

// Case > Reports: the findings report (preview, print, structured download) above the comparison
// reports and the record of packages and exports.
import { FindingsReport } from "./FindingsReport";
import ReportsList from "./ReportsList";
import f from "../findings/findings.module.css";

export default function ReportsView() {
  return (
    <div className={`${f.container} ${f.stack}`}>
      <FindingsReport />
      <div className={f.noPrint}>
        <ReportsList />
      </div>
    </div>
  );
}
