"use client";

// The pinned case header: case identity with the recent-case switcher, the case search (RP04,
// every section), the active scope in plain words with Reset, and the case actions (review
// session, inspector). Switching case resets the scope: the other case opens on its own URL.
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { EMPTY_SCOPE, fmtDay, scopeBounds, zoneName, type CaseScope } from "@/lib/caseScope";
import { recentCases, type RecentCase } from "@/lib/prefs";
import { CaseSearchBar } from "@/components/cases/CaseSearchBar";
import { useWorkspace } from "@/components/cases/workspace";
import { Icon } from "@/components/ui/Icon";
import { useInspectorState } from "@/components/ui/Inspector";
import { Button } from "@/components/ui/primitives";
import { useShortcuts } from "@/components/ui/Shortcuts";
import { useCaseShell } from "./caseShellContext";
import a from "./shell.module.css";

const KIND_TEXT: Record<string, string> = {
  message: "messages",
  record: "records",
  image: "images",
  document: "documents",
  video: "video",
  audio: "audio",
  unsupported: "unsupported files",
};

/** The active restrictions in plain words (ids and dates only), or null when nothing narrows. */
export function scopeText(s: CaseScope, accountLabel: (ref: string) => string | null): string[] | null {
  const parts: string[] = [];
  if (s.fileIds.length) parts.push(`${s.fileIds.length === 1 ? "Exhibit" : "Exhibits"} ${s.fileIds.join(", ")}`);
  if (s.accountRefs.length) {
    const names = s.accountRefs.map(accountLabel).filter((x): x is string => !!x);
    parts.push(names.length === s.accountRefs.length && names.length <= 2 ? names.join(", ") : `${s.accountRefs.length} accounts`);
  }
  if (s.from || s.to) {
    const b = scopeBounds(s);
    const from = b.start ? fmtDay(b.start, s.tz) : "start";
    const to = s.to ? fmtDay(`${s.to}T12:00:00Z`, "UTC") : "now";
    parts.push(`${from} to ${to} (${zoneName(s.tz)})`);
  }
  if (s.kinds.length) parts.push(`Only ${s.kinds.map((k) => KIND_TEXT[k] ?? k).join(", ")}`);
  if (s.assumed) parts.push("Assumed times included");
  if (s.coverage.length) parts.push(`${s.coverage.length} coverage ${s.coverage.length === 1 ? "declaration" : "declarations"}`);
  return parts.length ? parts : null;
}

function CaseSwitcher() {
  const w = useWorkspace();
  const [open, setOpen] = useState(false);
  const [recent, setRecent] = useState<RecentCase[]>([]);
  const box = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    setRecent(recentCases().filter((c) => c.id !== w.caseData.case_id));
    const down = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        btn.current?.focus();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        const items = [...(box.current?.querySelectorAll<HTMLElement>("[data-menuitem]") ?? [])];
        const i = items.indexOf(document.activeElement as HTMLElement);
        const n = items[(i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length];
        if (n) {
          e.preventDefault();
          n.focus();
        }
      }
    };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key);
    };
  }, [open, w.caseData.case_id]);

  return (
    <div className={a.identity} ref={box}>
      <div className={a.identityText}>
        <h1 className={a.caseName} title={w.caseData.name}>
          {w.caseData.name}
        </h1>
        <span className={a.caseId} title={`Case ${w.caseData.case_id}`}>
          Case {w.caseData.case_id.slice(0, 8)}
        </span>
      </div>
      <button
        ref={btn}
        type="button"
        className={a.switchBtn}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Switch case"
        title="Switch case"
        onClick={() => setOpen((x) => !x)}
      >
        <Icon name="chevrons-up-down" size={15} />
      </button>
      {open && (
        <div className={a.menu} role="menu" aria-label="Switch case">
          <p className={a.menuLabel}>Recent cases</p>
          {recent.length === 0 && <p className={a.menuNone}>No other case opened recently in this browser.</p>}
          {recent.map((c) => (
            <Link key={c.id} href={`/case/${c.id}`} className={a.menuItem} role="menuitem" data-menuitem onClick={() => setOpen(false)}>
              <Icon name="cases" size={14} />
              <span>{c.name}</span>
            </Link>
          ))}
          <hr className={a.menuRule} />
          <Link href="/" className={a.menuItem} role="menuitem" data-menuitem onClick={() => setOpen(false)}>
            <Icon name="all" size={14} />
            <span>All cases</span>
          </Link>
        </div>
      )}
    </div>
  );
}

export function CaseHeader({ planning, onPlan }: { planning: boolean; onPlan: () => void }) {
  const w = useWorkspace();
  const { review } = useCaseShell();
  const inspector = useInspectorState();
  const s = w.loc.scope;
  const label = (ref: string) => w.accounts?.list.find((x) => x.ref === ref)?.label ?? null;
  const parts = scopeText(s, label);
  const reset = () => w.go({ scope: { ...EMPTY_SCOPE, tz: s.tz } });

  const shortcuts = useMemo(
    () => [
      {
        keys: "/",
        label: "Search this case",
        group: "Case",
        run: () => document.querySelector<HTMLInputElement>('input[name="case-search"]')?.focus(),
      },
      { keys: "]", label: "Collapse or expand the inspector", group: "Layout", run: () => inspector.toggle() },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [inspector.open],
  );
  useShortcuts(shortcuts);

  return (
    <section className={a.header} aria-label="Case header">
      <CaseSwitcher />
      <div className={a.search}>
        <CaseSearchBar />
      </div>
      {parts && (
        <div className={a.scope} data-testid="active-scope">
          <Icon name="filter" size={13} />
          <span className={a.scopeText} title={parts.join(" · ")}>
            <b>Scope</b> {parts.join(" · ")}
          </span>
          <Button variant="ghost" small icon="reset" onClick={reset}>
            Reset scope
          </Button>
        </div>
      )}
      <div className={a.headerActions}>
        {!review.active && review.loaded && (
          <Button small icon="blind" aria-expanded={planning} onClick={onPlan}>
            Review session
          </Button>
        )}
        {inspector.open && (
          <Button
            variant="ghost"
            small
            icon="panel-right"
            label={inspector.collapsed ? "Expand inspector" : "Collapse inspector"}
            aria-pressed={!inspector.collapsed}
            onClick={inspector.toggle}
          />
        )}
      </div>
    </section>
  );
}
