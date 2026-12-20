"use client";

// Resizable panes. `usePaneSize` keeps a pane's width (per viewer, local storage: a convenience,
// never state that matters); `ResizeHandle` is the separator between two panes (drag, or focus
// it and use Left/Right, Home/End; double click restores the default). `SplitPane` puts two
// panes side by side with a handle between them.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import s from "./split.module.css";

const read = (k: string) => {
  try {
    return window.localStorage.getItem(k);
  } catch {
    return null;
  }
};
const write = (k: string, v: string) => {
  try {
    window.localStorage.setItem(k, v);
  } catch {
    /* storage unavailable: the size is just not remembered */
  }
};

export function usePaneSize(id: string, initial: number, min: number, max: number) {
  const [size, setSize] = useState(initial);
  useEffect(() => {
    const v = Number(read(`ryuzaki.pane.${id}`));
    if (v >= min && v <= max) setSize(v);
  }, [id, min, max]);
  const set = useCallback(
    (v: number) => {
      const c = Math.round(Math.max(min, Math.min(max, v)));
      setSize(c);
      write(`ryuzaki.pane.${id}`, String(c));
    },
    [id, min, max],
  );
  return { size, setSize: set, min, max, initial };
}

/** `edge`: which side of the resized pane the handle sits on ("end" = the pane is to the left
 *  of the handle and grows to the right; "start" = the pane is to the right, an inspector). */
export function ResizeHandle({
  label,
  pane,
  edge = "end",
}: {
  label: string;
  pane: ReturnType<typeof usePaneSize>;
  edge?: "start" | "end";
}) {
  const drag = useRef<{ x: number; w: number } | null>(null);
  const sign = edge === "end" ? 1 : -1;
  const onMove = useCallback(
    (e: PointerEvent) => {
      if (!drag.current) return;
      pane.setSize(drag.current.w + sign * (e.clientX - drag.current.x));
    },
    [pane, sign],
  );
  const stop = useCallback(() => {
    drag.current = null;
    document.body.style.removeProperty("cursor");
    document.body.style.removeProperty("user-select");
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", stop);
  }, [onMove]);
  useEffect(() => stop, [stop]);
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={pane.size}
      aria-valuemin={pane.min}
      aria-valuemax={pane.max}
      tabIndex={0}
      className={s.handle}
      data-edge={edge}
      onPointerDown={(e) => {
        e.preventDefault();
        drag.current = { x: e.clientX, w: pane.size };
        document.body.style.cursor = "col-resize";
        document.body.style.userSelect = "none";
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", stop);
      }}
      onDoubleClick={() => pane.setSize(pane.initial)}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 64 : 16;
        if (e.key === "ArrowLeft") pane.setSize(pane.size - sign * step);
        else if (e.key === "ArrowRight") pane.setSize(pane.size + sign * step);
        else if (e.key === "Home") pane.setSize(pane.min);
        else if (e.key === "End") pane.setSize(pane.max);
        else return;
        e.preventDefault();
      }}
    />
  );
}

export function SplitPane({
  id,
  start,
  end,
  initial = 360,
  min = 220,
  max = 720,
  label = "Resize panes",
}: {
  id: string;
  start: ReactNode;
  end: ReactNode;
  initial?: number;
  min?: number;
  max?: number;
  label?: string;
}) {
  const pane = usePaneSize(id, initial, min, max);
  return (
    <div className={s.split} style={{ gridTemplateColumns: `${pane.size}px auto minmax(0, 1fr)` }}>
      <div className={s.pane}>{start}</div>
      <ResizeHandle label={label} pane={pane} />
      <div className={s.pane}>{end}</div>
    </div>
  );
}
