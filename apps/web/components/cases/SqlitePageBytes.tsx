"use client";

// LOWLEVEL (experimental): one SQLite page's bytes in the Inspect section, from the main file or
// one WAL frame, with the chosen cell or unallocated range highlighted. The API records the
// viewing in the case audit trail before it returns the bytes.
import { useEffect, useMemo, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import { sqliteInspectApi, type PageWant, type SqlitePageView } from "@/lib/api/sqliteInspect";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import c from "./parserCompare.module.css";
import s from "./sqliteInspect.module.css";

/** Bytes per line: the detail pane is narrow, so 8 bytes with their ASCII fit without scrolling. */
const PER_LINE = 8;

export type Highlight = { offset: number; length: number | null; label: string };
export type Open = { want: PageWant; highlight: Highlight | null; title: string };

export const ROLE: Record<string, string> = {
  schema: "Schema",
  table: "Table b-tree",
  index: "Index b-tree",
  overflow: "Overflow",
  freelist_trunk: "Freelist trunk",
  freelist_leaf: "Freelist leaf",
  unaccounted: "Not reached",
  unreadable: "Unreadable",
};

function pad(n: number, w: number): string {
  return String(n).padStart(w, "0");
}

function HexDump({ view, highlight }: { view: SqlitePageView; highlight: Highlight | null }) {
  const bytes = useMemo(() => {
    const out = new Uint8Array(view.bytes_hex.length / 2);
    for (let i = 0; i < out.length; i++) out[i] = parseInt(view.bytes_hex.slice(2 * i, 2 * i + 2), 16);
    return out;
  }, [view.bytes_hex]);
  const region = highlight
    ? view.regions.find((r) => r.offset === highlight.offset && r.kind !== "page_header") ?? null
    : null;
  const lo = highlight?.offset ?? -1;
  const hi = highlight ? lo + (highlight.length ?? region?.length ?? 1) : -1;
  const width = String(view.page_size - 1).length;
  const lines = [];
  for (let row = 0; row < bytes.length; row += PER_LINE) {
    const parts: { text: string; on: boolean }[] = [];
    const push = (text: string, on: boolean) => {
      const last = parts[parts.length - 1];
      if (last && last.on === on) last.text += text;
      else parts.push({ text, on });
    };
    for (let i = row; i < Math.min(row + PER_LINE, bytes.length); i++) {
      push((bytes[i] ?? 0).toString(16).padStart(2, "0"), i >= lo && i < hi);
      push(" ", i + 1 >= lo && i + 1 < hi && i >= lo);
    }
    let ascii = "";
    for (let i = row; i < Math.min(row + PER_LINE, bytes.length); i++) {
      const b = bytes[i] ?? 0;
      ascii += b >= 0x20 && b < 0x7f ? String.fromCharCode(b) : ".";
    }
    const hit = lo < row + PER_LINE && hi > row;
    lines.push(
      <span key={row} data-offset={row} data-hit={hit ? "yes" : undefined}>
        <span className={s.off}>{pad(row, width)}</span>{"  "}
        {parts.map((p, k) =>
          p.on ? (
            <mark key={k} className={s.mark}>
              {p.text}
            </mark>
          ) : (
            <span key={k}>{p.text}</span>
          ),
        )}
        {" ".repeat(Math.max(0, PER_LINE - Math.min(PER_LINE, bytes.length - row)) * 3)} {ascii}
        {"\n"}
      </span>,
    );
  }
  return (
    <div className={s.hexBox}>
      <pre className={s.hex} data-testid="sqlite-hex">
        {lines}
      </pre>
    </div>
  );
}

export function PageBytes({
  caseId,
  fileId,
  wal,
  open,
  onClose,
}: {
  caseId: string;
  fileId: string;
  wal: string | null;
  open: Open;
  onClose: () => void;
}) {
  const [view, setView] = useState<SqlitePageView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    setView(null);
    setError(null);
    sqliteInspectApi
      .page(caseId, fileId, wal, open.want)
      .then((v) => live && setView(v))
      .catch((err) => live && setError(errorText(err, "The page could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, fileId, wal, open.want]);
  useEffect(() => {
    box.current?.scrollIntoView({ block: "nearest" });
    if (!view || !open.highlight) return;
    const hit = box.current?.querySelector('[data-hit="yes"]');
    hit?.scrollIntoView({ block: "center" });
  }, [view, open.highlight]);
  const hl = open.highlight;
  const region = view && hl ? view.regions.find((r) => r.offset === hl.offset) : null;
  const length = open.highlight?.length ?? region?.length ?? null;
  return (
    <div ref={box} className={c.section} role="region" aria-label="Page bytes" data-testid="sqlite-page">
      <div className={m.head}>
        <h4 className={c.sub}>{open.title}</h4>
        <div className={m.headTools}>
          <button type="button" className={a.pivot} onClick={onClose}>
            Close
          </button>
        </div>
      </div>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {!view && !error && <p className={m.small}>Reading the page…</p>}
      {view && (
        <>
          <dl className={e.meta}>
            <dt>Source</dt>
            <dd data-field="source">
              {view.source === "wal" ? `WAL ${view.file_id}, frame ${view.frame}, page ${view.page}` : `${view.file_id}, page ${view.page}`}
            </dd>
            <dt>File bytes</dt>
            <dd data-field="file-range">
              {view.file_offset}–{view.file_offset + view.page_size - 1}
            </dd>
            <dt>Page role</dt>
            <dd>{ROLE[view.role] ?? view.role}</dd>
            {open.highlight && (
              <>
                <dt>Highlighted</dt>
                <dd data-field="highlight">
                  {open.highlight.label}: page bytes {open.highlight.offset}
                  {length != null ? `–${open.highlight.offset + length - 1}` : ""} (file byte {view.file_offset + open.highlight.offset})
                </dd>
              </>
            )}
          </dl>
          <p className={m.small}>Offsets on the left are inside the page. Viewing is recorded in the case audit trail.</p>
          <HexDump view={view} highlight={open.highlight ? { ...open.highlight, length } : null} />
        </>
      )}
    </div>
  );
}
