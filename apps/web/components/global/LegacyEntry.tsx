"use client";

// Entry bar of the two pre-redesign routes kept until equivalent screens can restore their
// context: /workspace?case=<id> (the detailed case record: notes, account links, history, file
// details) and /report/<job>?case=<id> (one comparison's report). The bar names where the page
// sits (Cases > case > Case record | Reports > Comparison report) and returns to the case. A link
// that names no valid case says so; nothing is redirected, so every old bookmark still opens.
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import { ButtonLink, Icon } from "@/components/ui";
import g from "./global.module.css";

const CASE_ID = /^[0-9a-f]{32}$/;

export function LegacyEntry() {
  const path = usePathname();
  const q = useSearchParams();
  const raw = q.get("case");
  const caseId = raw && CASE_ID.test(raw) ? raw : null;
  const [name, setName] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    setName(null);
    setGone(false);
    if (!caseId) return;
    api
      .getCase(caseId)
      .then((c) => setName(c.name))
      .catch(() => setGone(true));
  }, [caseId]);

  const report = path.startsWith("/report/");
  const here = report ? "Comparison report" : "Case record";
  const ok = !!caseId && !gone;
  const back = caseId ? `/case/${caseId}${report ? "#reports" : ""}` : "/";
  return (
    <div className={g.entry} data-testid="legacy-entry">
      <nav className={g.crumbs} aria-label="Breadcrumb" style={{ borderBottom: 0, minHeight: 0, padding: 0 }}>
        <Link href="/">Cases</Link>
        {ok && (
          <>
            <Icon name="chevron-right" size={12} />
            <Link href={`/case/${caseId}`}>{name ?? `Case ${caseId.slice(0, 8)}`}</Link>
          </>
        )}
        {report && ok && (
          <>
            <Icon name="chevron-right" size={12} />
            <Link href={back}>Reports</Link>
          </>
        )}
        <Icon name="chevron-right" size={12} />
        <b aria-current="page">{here}</b>
      </nav>
      <span className={g.entryNote}>{entryNote(report, raw, caseId, gone)}</span>
      <ButtonLink href={ok ? back : "/"} small icon="arrow-left">
        {backLabel(report, ok)}
      </ButtonLink>
    </div>
  );
}

function backLabel(report: boolean, ok: boolean): string {
  if (!ok) return "Choose a case";
  return report ? "Return to the case's reports" : "Return to the case";
}

function entryNote(report: boolean, raw: string | null, caseId: string | null, gone: boolean): string {
  if (raw && !caseId) return "This link named a case that is not valid.";
  if (!caseId) return report ? "Opened without a case: the report is shown on its own." : "No case named in this link: the record below is not tied to a case you opened.";
  if (gone) return "The case named by this link is not available on this computer.";
  return report ? "Listed in the case under Reports." : "The detailed case record: notes, account links, history and file details.";
}
