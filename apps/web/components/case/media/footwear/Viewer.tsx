"use client";

// BT06: one zoomable, pannable image on its original pixel grid. Marks (points, rectangles) are an
// SVG layer in original pixels, as the BT04 measure layer: a click maps through the layer's
// bounding box, so a mark lands on the same pixel at any zoom. The view (zoom factor over the fit,
// pan in screen pixels) is the parent's, so two viewers can share it (synchronized zoom and pan).
// Drag pans; the wheel and the + / - keys zoom; arrow keys pan; 0 fits.
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type WheelEvent } from "react";
import s from "./footwear.module.css";

export type Px = { x: number; y: number };
export type View = { k: number; dx: number; dy: number };
export type Mark = { id: string; kind: "point" | "pending"; at: Px; label?: string };
export type Box = { id: string; kind: "region" | "impression" | "pending"; x0: number; y0: number; x1: number; y1: number; label?: string };
export type Overlay = { url: string; width: number; height: number; matrix: number[]; opacity: number };

export const FIT: View = { k: 1, dx: 0, dy: 0 };
const VIEW_H = 380;
const clampK = (k: number) => Math.min(16, Math.max(0.5, k));

export function zoomView(v: View, factor: number, cx = 0, cy = 0): View {
  const k = clampK(v.k * factor);
  const r = k / v.k;
  return { k, dx: cx - (cx - v.dx) * r, dy: cy - (cy - v.dy) * r };
}

export function Viewer({
  url,
  width,
  height,
  label,
  view,
  onView,
  marks = [],
  boxes = [],
  onPlace,
  overlay,
  testId,
}: {
  url: string;
  width: number;
  height: number;
  label: string;
  view: View;
  onView: (v: View) => void;
  marks?: Mark[];
  boxes?: Box[];
  /** Set when a click places a mark (otherwise a click does nothing and drag pans). */
  onPlace?: (p: Px) => void;
  overlay?: Overlay | null;
  testId?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const layer = useRef<SVGSVGElement>(null);
  const [boxW, setBoxW] = useState(480);
  const drag = useRef<{ x: number; y: number; v: View; moved: boolean } | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setBoxW(el.clientWidth || 480));
    ro.observe(el);
    setBoxW(el.clientWidth || 480);
    return () => ro.disconnect();
  }, []);

  const fit = Math.min(boxW / width, VIEW_H / height);
  const z = fit * view.k;
  const r = 5 / z;

  const down = (e: PointerEvent<HTMLDivElement>) => {
    drag.current = { x: e.clientX, y: e.clientY, v: view, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const mx = e.clientX - d.x;
    const my = e.clientY - d.y;
    if (!d.moved && Math.hypot(mx, my) < 4) return;
    d.moved = true;
    onView({ ...d.v, dx: d.v.dx + mx, dy: d.v.dy + my });
  };
  const up = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    drag.current = null;
    if (!d || d.moved || !onPlace) return;
    const b = layer.current?.getBoundingClientRect();
    if (!b?.width || !b.height) return;
    const x = Math.round(((e.clientX - b.left) / b.width) * width);
    const y = Math.round(((e.clientY - b.top) / b.height) * height);
    if (x < 0 || y < 0 || x > width || y > height) return;
    onPlace({ x, y });
  };
  const wheel = (e: WheelEvent<HTMLDivElement>) => {
    if (!e.ctrlKey && !e.metaKey && !e.altKey) return;
    e.preventDefault();
    const b = box.current?.getBoundingClientRect();
    onView(zoomView(view, e.deltaY < 0 ? 1.25 : 0.8, e.clientX - (b?.left ?? 0), e.clientY - (b?.top ?? 0)));
  };
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = 40;
    const next: Record<string, View> = {
      "+": zoomView(view, 1.25, boxW / 2, VIEW_H / 2),
      "=": zoomView(view, 1.25, boxW / 2, VIEW_H / 2),
      "-": zoomView(view, 0.8, boxW / 2, VIEW_H / 2),
      "0": FIT,
      ArrowLeft: { ...view, dx: view.dx + step },
      ArrowRight: { ...view, dx: view.dx - step },
      ArrowUp: { ...view, dy: view.dy + step },
      ArrowDown: { ...view, dy: view.dy - step },
    };
    const v = next[e.key];
    if (!v) return;
    e.preventDefault();
    e.stopPropagation();
    onView(v);
  };

  return (
    <div
      ref={box}
      className={s.viewport}
      style={{ height: VIEW_H, cursor: onPlace ? "crosshair" : "grab" }}
      tabIndex={0}
      role="group"
      aria-label={`${label}: drag to pan, Ctrl or Alt with the wheel or + and - to zoom, arrow keys pan, 0 fits`}
      data-testid={testId}
      data-zoom={view.k.toFixed(3)}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={() => (drag.current = null)}
      onWheel={wheel}
      onKeyDown={key}
    >
      <div className={s.stage} style={{ width, height, transform: `translate(${view.dx}px, ${view.dy}px) scale(${z})` }}>
        {/* An object URL of the audited bytes: next/image can't take it. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={url} width={width} height={height} alt={label} draggable={false} className={s.img} />
        {overlay && (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={overlay.url}
            width={overlay.width}
            height={overlay.height}
            alt=""
            aria-hidden
            draggable={false}
            className={s.img}
            data-testid="footwear-overlay"
            style={{ transform: `matrix(${overlay.matrix.join(",")})`, opacity: overlay.opacity }}
          />
        )}
        <svg ref={layer} className={s.layer} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden>
          {boxes.map((b) => (
            <g key={`${b.kind}-${b.id}`} className={s[b.kind]}>
              <rect x={b.x0} y={b.y0} width={Math.max(0, b.x1 - b.x0)} height={Math.max(0, b.y1 - b.y0)} />
              {b.label && (
                <text x={b.x0 + r} y={b.y0 + 3 * r} fontSize={3 * r}>
                  {b.label}
                </text>
              )}
            </g>
          ))}
          {marks.map((m) => (
            <g key={`${m.kind}-${m.id}`} className={s[m.kind]}>
              <circle cx={m.at.x} cy={m.at.y} r={r} />
              {m.label && (
                <text x={m.at.x + 1.4 * r} y={m.at.y - 1.4 * r} fontSize={3 * r}>
                  {m.label}
                </text>
              )}
            </g>
          ))}
        </svg>
      </div>
    </div>
  );
}
