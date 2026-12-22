"use client";

// The two global destinations and their navigation. Processing: lab requests and their runs,
// and the intake queue of every case. Settings: preferences, storage and retention, models and
// tools, deployment, Methods and validation (the research pages: how the installed method was
// validated, every number traced to a file under artifacts/runs), About. Old paths (/lab,
// /research/*, /about) are the destinations themselves, so bookmarks keep working.
import Link from "next/link";
import type { ReactNode } from "react";
import { Icon } from "@/components/ui/Icon";
import { GlobalFrame, type GlobalNavItem } from "./GlobalFrame";
import g from "./global.module.css";

const exact = (p: string) => (path: string) => path === p;
const under = (p: string) => (path: string) => path === p || path.startsWith(`${p}/`);

export const PROCESSING_NAV: GlobalNavItem[] = [
  {
    href: "/lab",
    label: "Requests",
    icon: "requests",
    summary: "Examination requests from every case, in queue order",
    // A request's own page (/lab/<case>/<request>) belongs to Requests.
    match: (p) => p === "/lab" || /^\/lab\/[0-9a-f]{32}\//.test(p),
  },
  { href: "/lab/runs", label: "Runs", icon: "refresh", summary: "Processing runs of open requests: progress, failures, retry", match: exact("/lab/runs") },
  { href: "/lab/intake", label: "Intake", icon: "intake", summary: "Files being added to every case: progress, failed stages, retry", match: exact("/lab/intake") },
  { href: "/lab/jobs", label: "Jobs", icon: "history", summary: "Every intake batch and lab run: status, attempts, timings", match: exact("/lab/jobs") },
  { href: "/lab/custody", label: "Custody", icon: "package", summary: "Holder, location, transfers and receipts of every item", match: exact("/lab/custody") },
  { href: "/lab/holds", label: "Holds", icon: "lock", summary: "Legal holds, retention expiry, purge and restore", match: exact("/lab/holds") },
];

export const SETTINGS_NAV: GlobalNavItem[] = [
  { href: "/settings", label: "Preferences", icon: "settings", summary: "Theme, density and display zone, in this browser", match: exact("/settings") },
  { href: "/settings/storage", label: "Storage and retention", icon: "storage", summary: "Where cases are kept, retention defaults and limits", match: exact("/settings/storage") },
  { href: "/settings/models", label: "Models and tools", icon: "model", summary: "Installed model profiles and optional local tools", match: exact("/settings/models") },
  { href: "/settings/deployment", label: "Deployment", icon: "server", summary: "Build, audit trail and service details", match: exact("/settings/deployment") },
  { href: "/settings/integrity", label: "Integrity", icon: "lock", summary: "Verify the audit trail and every case's custody and lifecycle logs", match: exact("/settings/integrity") },
  {
    href: "/research",
    label: "Methods and validation",
    icon: "method",
    summary: "Validation runs of the installed method (read-only)",
    match: exact("/research"),
    children: [
      { href: "/research/run", label: "Run dashboard", summary: "One run's metrics with intervals and sample sizes", match: exact("/research/run") },
      { href: "/research/compare", label: "Compare runs", summary: "Two runs side by side", match: exact("/research/compare") },
      { href: "/research/errors", label: "Error explorer", summary: "Where the model went wrong on validation pairs", match: exact("/research/errors") },
      { href: "/research/failures", label: "Method failures", summary: "Documented failures and null results (experimental)", match: exact("/research/failures") },
      { href: "/research/investigator-gate", label: "Investigator release gate", summary: "Agent investigator gate run on synthetic case families (experimental)", match: exact("/research/investigator-gate") },
      { href: "/research/multiple-authors", label: "Multiple authors", summary: "Phase 06 boundary research results and their release gate (experimental)", match: exact("/research/multiple-authors") },
      { href: "/research/accommodation", label: "Accommodation (ER08)", summary: "Exploratory accommodation pilot results (experimental)", match: exact("/research/accommodation") },
      { href: "/research/precedents", label: "Precedents", summary: "Published decisions held locally", match: under("/research/precedents") },
      { href: "/research/fusion", label: "Evidence-channel fusion", summary: "Lexical against lexical + timing + reply (experimental, gate not met)", match: exact("/research/fusion") },
    ],
  },
  { href: "/about", label: "About", icon: "info", summary: "What Ryuzaki does and does not conclude", match: exact("/about") },
];

export function ProcessingFrame({ children }: { children: ReactNode }) {
  return (
    <GlobalFrame label="Processing" items={PROCESSING_NAV}>
      {children}
    </GlobalFrame>
  );
}

export function SettingsFrame({ children }: { children: ReactNode }) {
  return (
    <GlobalFrame label="Settings" items={SETTINGS_NAV}>
      {children}
    </GlobalFrame>
  );
}

/** The breadcrumb row at the top of a global page: Destination / Page [/ item]. */
export function Crumbs({ trail, note }: { trail: { label: string; href?: string }[]; note?: ReactNode }) {
  return (
    <nav className={g.crumbs} aria-label="Breadcrumb">
      {trail.map((t, i) => (
        <span key={i} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          {i > 0 && <Icon name="chevron-right" size={12} />}
          {t.href ? <Link href={t.href}>{t.label}</Link> : <b aria-current="page">{t.label}</b>}
        </span>
      ))}
      {note && <span className={g.crumbNote}>{note}</span>}
    </nav>
  );
}
