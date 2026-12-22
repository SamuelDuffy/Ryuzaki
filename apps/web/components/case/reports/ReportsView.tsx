"use client";

// Case > Reports: the examiner report (choices, preview, print, issue) and the reports issued
// from the case (reopen, re-download the retained version), above the comparison reports and the
// record of packages and exports.
import { useState } from "react";
import type { ExaminerReportReopened } from "@/lib/api/examinerReport";
import { useWorkspace } from "@/components/cases/workspace";
import { FindingsReport } from "./FindingsReport";
import { IssuedReports } from "./IssuedReports";
import ReportsList from "./ReportsList";
import f from "../findings/findings.module.css";

export default function ReportsView() {
  const w = useWorkspace();
  const [opened, setOpened] = useState<ExaminerReportReopened | null>(null);
  const [refresh, setRefresh] = useState(0);
  return (
    <div className={`${f.container} ${f.stack}`}>
      <FindingsReport
        retained={opened}
        onIssued={(rec) => {
          setRefresh((n) => n + 1);
          w.go({ merge: { ir: rec.report_id } });
        }}
        onCloseRetained={() => w.go({ merge: { ir: "" } })}
      />
      <div className={f.noPrint}>
        <IssuedReports refresh={refresh} opened={opened} onOpened={setOpened} />
      </div>
      <div className={f.noPrint}>
        <ReportsList />
      </div>
    </div>
  );
}
