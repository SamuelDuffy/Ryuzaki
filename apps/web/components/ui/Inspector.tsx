"use client";

// The evidence inspector: the right-hand pane of the case layout. The shell renders
// <InspectorPane/> once; a module puts content into it by rendering <Inspector title=…> anywhere
// in its tree (a portal). The pane appears while content is mounted, can be collapsed to a rail
// without unmounting the content (the selection is kept), is resizable, and on narrow screens
// opens as an overlay panel. Closing it calls the module's onClose (which clears its selection)
// and returns focus to the control that opened it.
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
};
const InspectorContext = createContext<Ctx | null>(null);

export function InspectorProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [mounted, setMounted] = useState(0);
  const value = useMemo(() => ({ target, setTarget, collapsed, setCollapsed, mounted, setMounted }), [target, collapsed, mounted]);
  return <InspectorContext.Provider value={value}>{children}</InspectorContext.Provider>;
}

export function useInspectorState() {
  const c = useContext(InspectorContext);
  return {
    open: !!c && c.mounted > 0,
    collapsed: c?.collapsed ?? false,
    toggle: () => c?.setCollapsed((x) => !x),
    setCollapsed: (v: boolean) => c?.setCollapsed(v),
  };
}

/** The pane itself (rendered by the case shell, right of the workspace). */
export function InspectorPane() {
  const c = useContext(InspectorContext);
  const pane = usePaneSize("inspector", 380, 300, 720);
  const open = !!c && c.mounted > 0;
  const collapsed = !!c?.collapsed;
  const setTarget = c?.setTarget;
  const targetRef = useCallback((el: HTMLDivElement | null) => setTarget?.(el), [setTarget]);
  return (
    <aside
      className={i.pane}
      data-open={open || undefined}
      data-collapsed={collapsed || undefined}
      style={open && !collapsed ? { width: pane.size } : undefined}
      aria-label="Inspector"
      hidden={!open}
    >
      {open && !collapsed && <ResizeHandle label="Resize inspector" pane={pane} edge="start" />}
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
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  onClose?: () => void;
  children: ReactNode;
}) {
  const c = useContext(InspectorContext);
  const opener = useRef<HTMLElement | null>(null);
  // The control that showed this content (re-read when the content changes, e.g. the next row).
  useLayoutEffect(() => {
    const el = document.activeElement as HTMLElement | null;
    if (el && el !== document.body && !c?.target?.contains(el)) opener.current = el;
  }, [title, c?.target]);
  useEffect(() => {
    c?.setMounted((n) => n + 1);
    return () => c?.setMounted((n) => n - 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const close = useCallback(() => {
    const back = opener.current;
    onClose?.();
    window.setTimeout(() => back?.isConnected && back.focus(), 0);
  }, [onClose]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && c?.target?.contains(document.activeElement)) {
        e.preventDefault();
        close();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close, c?.target]);
  if (!c?.target) return null;
  return createPortal(
    <div className={i.content}>
      <div className={i.head}>
        <div className={i.titles}>
          <h2 className={i.title}>{title}</h2>
          {subtitle && <p className={i.subtitle}>{subtitle}</p>}
        </div>
        <div className={i.actions}>
          {actions}
          <Button variant="ghost" small icon="panel-right" label="Collapse inspector" onClick={() => c.setCollapsed(true)} />
          {onClose && <Button variant="ghost" small icon="close" label="Close inspector" onClick={close} />}
        </div>
      </div>
      <div className={i.body}>{children}</div>
    </div>,
    c.target,
  );
}

/** A labelled block inside the inspector body. */
export function InspectorSection({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className={i.section} aria-label={title}>
      <div className={i.sectionHead}>
        <h3 className={i.sectionTitle}>{title}</h3>
        {actions}
      </div>
      {children}
    </section>
  );
}
