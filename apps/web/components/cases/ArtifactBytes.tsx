"use client";

// Gap 6 (experimental): one window of an exported artifact's bytes as stored, opened for an
// entry, a parse error or an offset, with the highlighted span and the entry's decoded value.
// The API records the viewing in the case audit trail before it returns the bytes.
import { useEffect, useMemo, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import { exportedArtifactsApi, type BytesWant, type ExportedArtifactBytes } from "@/lib/api/exportedArtifacts";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import c from "./parserCompare.module.css";
import s from "./sqliteInspect.module.css";

/** Bytes per line: 8 bytes with their ASCII fit the narrow inspector without scrolling. */
const PER_LINE = 8;

export type BytesOpen = { want: BytesWant; title: string };

function Dump({ view }: { view: ExportedArtifactBytes }) {
  const bytes = useMemo(() => {
    const out = new Uint8Array(view.bytes_hex.length / 2);
    for (let i = 0; i < out.length; i++) out[i] = parseInt(view.bytes_hex.slice(2 * i, 2 * i + 2), 16);
    return out;
  }, [view.bytes_hex]);
  const base = view.window_offset;
  const lo = view.highlight_offset;
  const hi = lo + Math.max(1, view.highlight_length);
  const width = String(base + bytes.length).length;
  const lines = [];
  for (let row = 0; row < bytes.length; row += PER_LINE) {
    const end = Math.min(row + PER_LINE, bytes.length);
    const parts: { text: string; on: boolean }[] = [];
    const push = (text: string, on: boolean) => {
      const last = parts[parts.length - 1];
      if (last && last.on === on) last.text += text;
      else parts.push({ text, on });
    };
    let ascii = "";
    for (let i = row; i < end; i++) {
      const at = base + i;
      const b = bytes[i] ?? 0;
      push(b.toString(16).padStart(2, "0"), at >= lo && at < hi);
      push(" ", at >= lo && at + 1 < hi);
      ascii += b >= 0x20 && b < 0x7f ? String.fromCharCode(b) : ".";
    }
    const hit = lo < base + end && hi > base + row;
    lines.push(
      <span key={row} data-offset={base + row} data-hit={hit ? "yes" : undefined}>
        <span className={s.off}>{String(base + row).padStart(width, "0")}</span>
        {"  "}
        {parts.map((p, k) =>
          p.on ? (
            <mark key={k} className={s.mark}>
              {p.text}
            </mark>
          ) : (
            <span key={k}>{p.text}</span>
          ),
        )}
        {" ".repeat((PER_LINE - (end - row)) * 3)} {ascii}
        {"\n"}
      </span>,
    );
  }
  return (
    <div className={s.hexBox}>
      <pre className={s.hex} data-testid="artifact-hex">
        {lines}
      </pre>
    </div>
  );
}

export function ArtifactBytes({ caseId, fileId, open, onClose }: { caseId: string; fileId: string; open: BytesOpen; onClose: () => void }) {
  const [view, setView] = useState<ExportedArtifactBytes | null>(null);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    setView(null);
    setError(null);
    exportedArtifactsApi
      .bytes(caseId, fileId, open.want)
      .then((v) => live && setView(v))
      .catch((err) => live && setError(errorText(err, "The bytes could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, fileId, open.want]);
  useEffect(() => {
    box.current?.scrollIntoView({ block: "nearest" });
    box.current?.querySelector('[data-hit="yes"]')?.scrollIntoView({ block: "center" });
  }, [view]);
  return (
    <div ref={box} className={c.section} role="region" aria-label="Artifact bytes" data-testid="artifact-bytes">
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
      {!view && !error && <p className={m.small}>Reading the bytes…</p>}
      {view && (
        <>
          <dl className={e.meta}>
            <dt>File bytes</dt>
            <dd data-field="window">
              {view.window_offset}–{view.window_offset + view.bytes_hex.length / 2 - 1}
            </dd>
            <dt>Highlighted</dt>
            <dd data-field="highlight">
              {view.highlight_offset}
              {view.highlight_length > 1 ? `–${view.highlight_offset + view.highlight_length - 1}` : ""} ({view.highlight_length}{" "}
              {view.highlight_length === 1 ? "byte" : "bytes"})
            </dd>
            {view.entry && (
              <>
                <dt>Entry</dt>
                <dd className={a.mono} data-field="entry">
                  {view.entry.path}
                </dd>
              </>
            )}
            {view.decoded_kind && (
              <>
                <dt>Decoded</dt>
                <dd data-field="decoded">
                  <span className={a.mono}>{String(view.decoded)}</span>
                  {view.decoded_note && <span className={e.sub}>{view.decoded_note}</span>}
                </dd>
              </>
            )}
          </dl>
          <p className={m.small}>Offsets on the left are file offsets; bytes are shown as stored. Viewing is recorded in the case audit trail.</p>
          <Dump view={view} />
        </>
      )}
    </div>
  );
}
