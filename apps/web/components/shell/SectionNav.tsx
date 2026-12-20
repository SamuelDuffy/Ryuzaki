"use client";

// Case section navigation, generated from the module registry: one row per section (its landing
// module), and under it the section's listed modules, nested by `parent`. Every row is a real
// link (copy, open in a new tab) carrying the current scope; a plain click navigates in place so
// the shell, the scope and the selection stay. Collapses to an icon rail ("[" or the button).
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useMemo, useState, type MouseEvent } from "react";
import { caseHash, type CaseParams } from "@/lib/caseScope";
import { MODULES, SECTIONS, moduleById, moduleForLocation, navModules } from "@/lib/modules/registry";
import type { ModuleDef } from "@/lib/modules/types";
import { useWorkspace } from "@/components/cases/workspace";
import { Icon, type IconName } from "@/components/ui/Icon";
import { useShortcuts } from "@/components/ui/Shortcuts";
import { useCaseShell } from "./caseShellContext";
import a from "./shell.module.css";

const NAV_KEY = "ryuzaki.sectionNav";
/** View keys that belong to one Evidence view and are dropped when leaving it. */
const VIEW_KEYS = ["vw"];

export function useModuleNavigation() {
  const w = useWorkspace();
  const { base } = useCaseShell();
  const pathname = usePathname();
  const onBase = pathname === base;

  const paramsFor = (def: ModuleDef): CaseParams => {
    const d = def.destination;
    const kept = Object.fromEntries(Object.entries(w.loc.params).filter(([k]) => !VIEW_KEYS.includes(k)));
    return d.kind === "hash" && d.params ? { ...kept, ...d.params } : kept;
  };
  const hrefFor = (def: ModuleDef): string => {
    const d = def.destination;
    if (d.kind === "route") return `${base}/${d.path}`;
    if (d.kind === "link") return d.href(w.caseData.case_id);
    if (d.kind === "hash") return `${base}${caseHash({ tab: d.tab, scope: w.loc.scope, params: paramsFor(def) }) || ""}`;
    return `${base}${caseHash({ tab: "evidence", scope: w.loc.scope, params: {} })}`;
  };
  const open = (def: ModuleDef) => {
    const d = def.destination;
    if (d.kind === "hash") w.go({ tab: d.tab, params: paramsFor(def) }, true);
  };
  /** The module shown now (hash modules on the base path; route modules by path). */
  const current: ModuleDef | undefined = onBase
    ? moduleForLocation(w.loc)
    : MODULES.find((m) => m.destination.kind === "route" && pathname === `${base}/${m.destination.path}`);
  return { hrefFor, open, current, onBase };
}

export function SectionNav() {
  const { hrefFor, open, current, onBase } = useModuleNavigation();
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => {
    try {
      setCollapsed(window.localStorage.getItem(NAV_KEY) === "collapsed");
    } catch {
      /* default */
    }
  }, []);
  const toggle = () =>
    setCollapsed((c) => {
      try {
        window.localStorage.setItem(NAV_KEY, c ? "open" : "collapsed");
      } catch {
        /* not kept */
      }
      return !c;
    });

  const shortcuts = useMemo(
    () => [
      ...SECTIONS.map((s) => ({
        keys: s.shortcut,
        label: `Go to ${s.label}`,
        group: "Case sections",
        run: () => {
          const m = moduleById(s.landing);
          if (m) open(m);
        },
      })),
      { keys: "[", label: "Collapse or expand section navigation", group: "Layout", run: toggle },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [open],
  );
  useShortcuts(shortcuts);

  const click = (e: MouseEvent, def: ModuleDef) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (def.destination.kind === "hash" && onBase) {
      e.preventDefault();
      open(def);
    }
  };

  const row = ({ def, label, icon, child, inSection }: { def: ModuleDef; label: string; icon: IconName | null; child: boolean; inSection: boolean }) => {
    const here = current?.id === def.id;
    return (
      <Link
        href={hrefFor(def)}
        className={`${a.navLink}${child ? ` ${a.navChild}` : ""}`}
        aria-current={here ? "page" : undefined}
        data-in-section={(!here && inSection) || undefined}
        title={collapsed ? label : def.summary}
        onClick={(e) => click(e, def)}
        data-module={def.id}
      >
        {icon && <Icon name={icon} size={16} />}
        <span className={a.navLabel}>{label}</span>
        {def.status.kind === "experimental" && child && (
          <span className={a.navExp} title="Experimental">
            <Icon name="experimental" size={12} />
          </span>
        )}
      </Link>
    );
  };

  const tree = (list: ModuleDef[], parent: string | undefined) =>
    list
      .filter((m) => m.parent === parent)
      .map((m) => {
        const kids = list.filter((x) => x.parent === m.id);
        return (
          <li key={m.id}>
            {row({ def: m, label: m.label, icon: null, child: true, inSection: false })}
            {kids.length > 0 && <ul className={a.navChildren}>{tree(list, m.id)}</ul>}
          </li>
        );
      });

  // Up/Down move between the links, Home/End to the first and last; Enter opens (a link).
  const onKey = (e: React.KeyboardEvent<HTMLElement>) => {
    const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
    if (!keys.includes(e.key)) return;
    const links = [...e.currentTarget.querySelectorAll<HTMLAnchorElement>("a[data-module]")].filter((x) => x.offsetParent !== null);
    const i = links.indexOf(document.activeElement as HTMLAnchorElement);
    if (i < 0) return;
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: links.length - 1 }[e.key] ?? i;
    const next = links[Math.max(0, Math.min(links.length - 1, to))];
    if (next) {
      e.preventDefault();
      next.focus();
    }
  };

  return (
    <nav className={a.nav} aria-label="Case sections" data-collapsed={collapsed || undefined} onKeyDown={onKey}>
      <div className={a.navScroll}>
        <ul className={a.navList}>
          {SECTIONS.map((s) => {
            const landing = moduleById(s.landing);
            if (!landing || landing.available !== true) return null;
            const kids = navModules(s.id);
            const inSection = current?.section === s.id;
            // A landing that is also a child (Connections > Communications) is linked by its row.
            return (
              <li key={s.id} className={a.navSection}>
                {row({ def: landing.nav === "section" ? landing : { ...landing, id: `section:${s.id}` }, label: s.label, icon: s.icon as IconName, child: false, inSection })}
                {kids.length > 0 && <ul className={a.navChildren}>{tree(kids, undefined)}</ul>}
              </li>
            );
          })}
        </ul>
      </div>
      <div className={a.navFoot}>
        <button
          type="button"
          className={`${a.switchBtn}`}
          onClick={toggle}
          aria-label={collapsed ? "Expand section navigation" : "Collapse section navigation"}
          title={collapsed ? "Expand ([)" : "Collapse ([)"}
          aria-expanded={!collapsed}
        >
          <Icon name="panel-left" size={16} />
        </button>
      </div>
    </nav>
  );
}
