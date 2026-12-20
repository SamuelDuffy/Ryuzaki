"use client";

// The frame of the global destinations (Processing, Settings): the same layout and interaction
// model as a case: a collapsible left navigation (Up/Down between links, "[" collapses it), the
// central workspace (the page renders its own <main id="main">), and the shared inspector pane at
// right, which pages fill with <Inspector>. Navigation items are real links; the current page is
// marked with aria-current.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import { InspectorPane, InspectorProvider } from "@/components/ui/Inspector";
import { useShortcuts } from "@/components/ui/Shortcuts";
import g from "./global.module.css";

export type GlobalNavItem = {
  href: string;
  label: string;
  icon?: IconName;
  /** One line shown as the link's tooltip. */
  summary?: string;
  match: (path: string) => boolean;
  children?: GlobalNavItem[];
};

const COLLAPSE_KEY = "ryuzaki.globalNav";

export function GlobalFrame({ label, items, children }: { label: string; items: GlobalNavItem[]; children: ReactNode }) {
  const path = usePathname() ?? "";
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => {
    try {
      setCollapsed(window.localStorage.getItem(COLLAPSE_KEY) === "collapsed");
    } catch {
      /* default */
    }
  }, []);
  const toggle = () =>
    setCollapsed((c) => {
      try {
        window.localStorage.setItem(COLLAPSE_KEY, c ? "open" : "collapsed");
      } catch {
        /* not kept */
      }
      return !c;
    });
  const shortcuts = useMemo(() => [{ keys: "[", label: `Collapse or expand ${label} navigation`, group: "Layout", run: toggle }], [label]);
  useShortcuts(shortcuts);

  // The deepest item that matches is current; its ancestors are marked as "in section".
  const current = useMemo(() => {
    let best: GlobalNavItem | null = null;
    const walk = (list: GlobalNavItem[]) => {
      for (const i of list) {
        if (i.match(path)) best = i;
        if (i.children) walk(i.children);
      }
    };
    walk(items);
    return best as GlobalNavItem | null;
  }, [items, path]);

  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
    if (!keys.includes(e.key)) return;
    const links = [...e.currentTarget.querySelectorAll<HTMLAnchorElement>("a[data-nav]")].filter((x) => x.offsetParent !== null);
    const i = links.indexOf(document.activeElement as HTMLAnchorElement);
    if (i < 0) return;
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: links.length - 1 }[e.key] ?? i;
    const next = links[Math.max(0, Math.min(links.length - 1, to))];
    if (next) {
      e.preventDefault();
      next.focus();
    }
  };

  const row = (i: GlobalNavItem, child: boolean) => {
    const here = current === i;
    const inside = !here && !!i.children?.some((c) => c === current || c.children?.includes(current as GlobalNavItem));
    return (
      <Link
        href={i.href}
        className={`${g.navLink}${child ? ` ${g.navChild}` : ""}`}
        aria-current={here ? "page" : undefined}
        data-in-section={inside || undefined}
        data-nav=""
        title={collapsed ? i.label : i.summary}
      >
        {i.icon && <Icon name={i.icon} size={16} />}
        <span className={g.navLabel}>{i.label}</span>
      </Link>
    );
  };

  return (
    <InspectorProvider>
      <div className={g.frame}>
        <nav className={g.nav} aria-label={label} data-collapsed={collapsed || undefined} onKeyDown={onKey}>
          <div className={g.navTitle} aria-hidden="true">
            {label}
          </div>
          <div className={g.navScroll}>
            <ul className={g.navList}>
              {items.map((i) => (
                <li key={i.href}>
                  {row(i, false)}
                  {i.children && i.children.length > 0 && (
                    <ul className={g.navChildren}>
                      {i.children.map((c) => (
                        <li key={c.href}>{row(c, true)}</li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          </div>
          <div className={g.navFoot}>
            <button
              type="button"
              className={g.footBtn}
              onClick={toggle}
              aria-label={collapsed ? `Expand ${label} navigation` : `Collapse ${label} navigation`}
              title={collapsed ? "Expand ([)" : "Collapse ([)"}
              aria-expanded={!collapsed}
            >
              <Icon name="panel-left" size={16} />
            </button>
          </div>
        </nav>
        <div className={g.workspace} id="global-workspace">
          {children}
        </div>
        <InspectorPane />
      </div>
    </InspectorProvider>
  );
}
