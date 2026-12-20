"use client";

// The evidence inspector: the right-hand pane of the case layout. The shell renders
// <InspectorPane/> once; a module puts content into it by rendering <Inspector title=…> anywhere
// in its tree (a portal). The pane appears while content is mounted, can be collapsed to a rail
// without unmounting the content (the selection is kept), is resizable, and on narrow screens
// opens as an overlay panel. Closing it calls the module's onClose (which clears its selection)
// and returns focus to the control that opened it.
//
// Additions (redesign-inspector, all optional):
// - `widenable`: a Widen / Narrow toggle in the head. The wide mode gives wide content (SQLite
//   pages, byte views, tables) most of the workspace; it is remembered per viewer.
// - `fallback`: content shown only while no other inspector content is mounted. The shell's
//   selection inspector uses it, so a module's own inspector always wins.
// - InspectorSection: `id`, `help`, `meta`, `collapsible` (remembered per viewer), `testId`.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./Icon";
import { ResizeHandle, usePaneSize } from "./SplitPane";
import { Button } from "./primitives";
import i from "./inspector.module.css";

type Ctx = {
  target: HTMLElement | null;
  setTarget: (el: HTMLElement | null) => void;
  collapsed: boolean;
  setCollapsed: (c: boolean | ((c: boolean) => boolean)) => void;
  mounted: number;
  setMounted: (fn: (n: number) => number) => void;
  /** Mounted fallback contents (counted apart from `mounted`). */
  fallbacks: number;
  setFallbacks: (fn: (n: number) => number) => void;
  wide: boolean;
  setWide: (w: boolean) => void;
};
const InspectorContext = createContext<Ctx | null>(null);

const WIDE_KEY = "ryuzaki.inspector.wide";
const readStore = (k: string) => {
  try {
    return window.localStorage.getItem(k);
  } catch {
    return null;
  }
};
const writeStore = (k: string, v: string | null) => {
  try {
    if (v === null) window.localStorage.removeItem(k);
    else window.localStorage.setItem(k, v);
  } catch {
    /* storage unavailable: a convenience that is just not remembered */
  }
};

export function InspectorProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [mounted, setMounted] = useState(0);
  const [fallbacks, setFallbacks] = useState(0);
  const [wide, setWideState] = useState(false);
  useEffect(() => setWideState(readStore(WIDE_KEY) === "1"), []);
  const setWide = useCallback((w: boolean) => {
    setWideState(w);
    writeStore(WIDE_KEY, w ? "1" : null);
  }, []);
  const value = useMemo(
    () => ({ target, setTarget, collapsed, setCollapsed, mounted, setMounted, fallbacks, setFallbacks, wide, setWide }),
    [target, collapsed, mounted, fallbacks, wide, setWide],
  );
  return <InspectorContext.Provider value={value}>{children}</InspectorContext.Provider>;
}

export function useInspectorState() {
  const c = useContext(InspectorContext);
  return {
    open: !!c && c.mounted + c.fallbacks > 0,
    /** A module's own content is mounted, so fallback content is not shown. */
    covered: !!c && c.mounted > 0,
    collapsed: c?.collapsed ?? false,
    wide: c?.wide ?? false,
    toggle: () => c?.setCollapsed((x) => !x),
    setCollapsed: (v: boolean) => c?.setCollapsed(v),
    setWide: (v: boolean) => c?.setWide(v),
  };
}

/** The pane itself (rendered by the case shell, right of the workspace). */
export function InspectorPane() {
  const c = useContext(InspectorContext);
  const pane = usePaneSize("inspector", 380, 300, 720);
  const open = !!c && c.mounted + c.fallbacks > 0;
  const collapsed = !!c?.collapsed;
  const wide = open && !collapsed && c.wide;
  const setTarget = c?.setTarget;
  const targetRef = useCallback((el: HTMLDivElement | null) => setTarget?.(el), [setTarget]);
  return (
    <aside
      className={i.pane}
      data-open={open || undefined}
      data-collapsed={collapsed || undefined}
      data-wide={wide || undefined}
      style={open && !collapsed ? ({ width: pane.size, "--inspector-size": `${pane.size}px` } as React.CSSProperties) : undefined}
      aria-label="Inspector"
      data-inspector-pane=""
      hidden={!open}
    >
      {open && !collapsed && !wide && <ResizeHandle label="Resize inspector" pane={pane} edge="start" />}
      {open && collapsed && (
        <button type="button" className={i.rail} onClick={() => c.setCollapsed(false)} aria-label="Expand inspector" title="Expand inspector (])">
          <Icon name="panel-right" />
        </button>
      )}
      <div className={i.inner} ref={targetRef} hidden={collapsed} />
    </aside>
  );
}

/** Module side: content for the inspector. `onClose` clears the module's selection. */
export function Inspector({
  title,
  subtitle,
  actions,
  onClose,
  children,
  widenable,
  fallback,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  onClose?: () => void;
  children: ReactNode;
  /** Offer the wide mode (wide tables, byte views, image comparison). */
  widenable?: boolean;
  /** Shown only while no other inspector content is mounted. */
  fallback?: boolean;
}) {
  const c = useContext(InspectorContext);
  const opener = useRef<HTMLElement | null>(null);
  // The control that showed this content (re-read when the content changes, e.g. the next row).
  useLayoutEffect(() => {
    const el = document.activeElement as HTMLElement | null;
    if (el && el !== document.body && !el.closest("[data-inspector-pane]")) opener.current = el;
  }, [title, c?.target]);
  useEffect(() => {
    const onFocus = (e: FocusEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && el !== document.body && typeof el.closest === "function" && !el.closest("[data-inspector-pane]")) opener.current = el;
    };
    document.addEventListener("focusin", onFocus);
    return () => document.removeEventListener("focusin", onFocus);
  }, []);
  useEffect(() => {
    const count = fallback ? c?.setFallbacks : c?.setMounted;
    count?.((n) => n + 1);
    return () => count?.((n) => n - 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fallback]);
  const close = useCallback(() => {
    const back = opener.current;
    onClose?.();
    window.setTimeout(() => back?.isConnected && back.focus(), 0);
  }, [onClose]);
  const shown = !!c?.target && !(fallback && c.mounted > 0);
  useEffect(() => {
    if (!shown) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && c.target?.contains(document.activeElement)) {
        e.preventDefault();
        close();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close, c?.target, shown]);
  if (!c?.target || !shown) return null;
  return createPortal(
    <div className={i.content} data-wide={(widenable && c.wide) || undefined}>
      <div className={i.head}>
        <div className={i.titles}>
          <h2 className={i.title}>{title}</h2>
          {subtitle && <p className={i.subtitle}>{subtitle}</p>}
        </div>
        <div className={i.actions}>
          {actions}
          {widenable && (
            <Button
              variant="ghost"
              small
              icon={c.wide ? "narrow" : "widen"}
              label={c.wide ? "Narrow the inspector (w)" : "Widen the inspector (w)"}
              aria-pressed={c.wide}
              onClick={() => c.setWide(!c.wide)}
            />
          )}
          <Button variant="ghost" small icon="panel-right" label="Collapse inspector" onClick={() => c.setCollapsed(true)} />
          {onClose && <Button variant="ghost" small icon="close" label="Close inspector" onClick={close} />}
        </div>
      </div>
      <div className={i.body}>{children}</div>
    </div>,
    c.target,
  );
}

const SECTION_KEY = (id: string) => `ryuzaki.inspector.section.${id}`;

/** A labelled block inside the inspector body. With `collapsible` (needs `id`) the heading is a
 *  toggle; the content stays mounted while collapsed (its state is kept) and the choice is
 *  remembered per viewer. */
export function InspectorSection({
  title,
  children,
  actions,
  id,
  help,
  meta,
  collapsible,
  defaultOpen = true,
  testId,
}: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
  id?: string;
  help?: ReactNode;
  meta?: ReactNode;
  collapsible?: boolean;
  defaultOpen?: boolean;
  testId?: string;
}) {
  const canFold = !!collapsible && !!id;
  const [open, setOpen] = useState(defaultOpen);
  useEffect(() => {
    if (!canFold || !id) return;
    const v = readStore(SECTION_KEY(id));
    if (v === "open") setOpen(true);
    if (v === "closed") setOpen(false);
  }, [canFold, id]);
  const flip = () => {
    const next = !open;
    setOpen(next);
    const value = next ? "open" : "closed";
    if (id) writeStore(SECTION_KEY(id), next === defaultOpen ? null : value);
  };
  const bodyId = id ? `inspector-sec-${id}` : undefined;
  return (
    <section className={i.section} aria-label={title} data-section={id} data-open={canFold ? String(open) : undefined} data-testid={testId}>
      <div className={i.sectionHead}>
        {canFold ? (
          <button type="button" className={i.sectionToggle} aria-expanded={open} aria-controls={bodyId} onClick={flip}>
            <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />
            <h3 className={i.sectionTitle}>{title}</h3>
          </button>
        ) : (
          <h3 className={i.sectionTitle}>{title}</h3>
        )}
        {help}
        {meta != null && meta !== false && <span className={i.sectionMeta}>{meta}</span>}
        {actions && <div className={i.sectionActions}>{actions}</div>}
      </div>
      <div className={i.sectionBody} id={bodyId} hidden={canFold && !open}>
        {children}
      </div>
    </section>
  );
}
