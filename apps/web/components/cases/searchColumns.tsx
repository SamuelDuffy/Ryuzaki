"use client";

// The Evidence table as a search's result list (RP04): the "Hits" column (match sources, fields
// and span count of each row, from the artifact page's `search` part), the hit panel above the
// selected item (spans as offsets and words, OCR provenance, the audited context with the spans
// marked, and revoking an OCR derivative), and the note shown when the run can't be listed.
// Nothing here holds text except the context the examiner asked for, which is dropped on the
// next selection.
import { useState } from "react";
import { artifactParam, type ArtifactRow, type Polygon } from "@/lib/api/artifacts";
import { sampleSeconds } from "@/lib/api/audio";
import { caseHash, EMPTY_SCOPE } from "@/lib/caseScope";
import { errorText } from "@/lib/api/client";
import { searchApi, sourceName, type RowHits, type SearchContext, type SearchHit } from "@/lib/api/search";
import a from "./artifacts.module.css";
import type { ArtifactColumn } from "./ArtifactTable";
import e from "./evidence.module.css";
import sr from "./search.module.css";
import { forgetRuns, useCaseSearch } from "./useCaseSearch";
import { useWorkspace } from "./workspace";

const SHORT: Record<string, string> = {
  "original:text": "text",
  "derivative:text_ocr": "OCR",
  "derivative:text_transcript": "transcript",
  "derivative:text_translation": "translation",
};
const short = (m: string) => SHORT[m] ?? m.replace(/^original:field:/, "");

/** The Hits column: span count, then where they matched (text, a record field, OCR). */
export function searchColumns(hits: Map<string, RowHits>): ArtifactColumn[] {
  return [
    {
      key: "hits",
      head: "Hits",
      className: sr.hits,
      title: (r) => {
        const h = hits.get(r.artifact_id);
        return h ? h.match_sources.map(sourceName).join(", ") : undefined;
      },
      cell: (r) => {
        const h = hits.get(r.artifact_id);
        if (!h) return "–";
        return (
          <>
            {h.n_spans} <span>{[...new Set(h.match_sources.map(short))].join(" · ")}</span>
          </>
        );
      },
    },
  ];
}

/** The bounding box of word polygons, as one region on the original pixel grid. */
export function boundingRegion(polys: Polygon[]): Polygon | null {
  const pts = polys.flatMap((p) => p.points);
  if (!pts.length) return null;
  const xs = pts.map((p) => p.x);
  const ys = pts.map((p) => p.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  return { points: [{ x: x0, y: y0 }, { x: x1, y: y0 }, { x: x1, y: y1 }, { x: x0, y: y1 }] };
}

/** The selected row with its chosen OCR hit's region in its ref, so the image view draws it. */
export function withRegion(row: ArtifactRow | null, region: Polygon | null): ArtifactRow | null {
  if (!row || !region || row.ref.locator.kind !== "image") return row;
  return { ...row, ref: { ...row.ref, locator: { kind: "image", region } } };
}

function Marked({ text, spans }: { text: string; spans: { start: number; end: number }[] }) {
  const out: (string | { t: string })[] = [];
  let at = 0;
  for (const s of [...spans].sort((x, y) => x.start - y.start)) {
    if (s.start < at) continue;
    out.push(text.slice(at, s.start), { t: text.slice(s.start, s.end) });
    at = s.end;
  }
  out.push(text.slice(at));
  return (
    <>
      {out.map((x, i) => (typeof x === "string" ? <span key={i}>{x}</span> : <mark key={i}>{x.t}</mark>))}
    </>
  );
}

/** The selected row's hits: where they matched, OCR provenance and regions, the audited context. */
export function SearchHitDetail({
  row,
  region,
  onRegion,
}: {
  row: ArtifactRow;
  region: number;
  onRegion: (i: number) => void;
}) {
  const { caseData, loc, go } = useWorkspace();
  const run = useCaseSearch();
  const [ctx, setCtx] = useState<{ status: "idle" | "loading" } | { status: "shown"; view: SearchContext } | { status: "failed"; message: string }>({
    status: "idle",
  });
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const s = loc.params.s;
  if (run.kind !== "ready" || !s) return null;
  const hits = run.run.hits.filter((h) => h.artifact_id === row.artifact_id);
  if (!hits.length) return null;
  const ocr = hits.filter((h) => h.derivative?.kind === "text_ocr");
  const prov = ocr[0]?.derivative ?? null;
  // LE10: a transcript or translation hit names its original clip (native sample range).
  const clipHref = (h: SearchHit) =>
    h.segment_ref
      ? `/case/${caseData.case_id}${caseHash({ tab: "media", scope: { ...EMPTY_SCOPE, fileIds: [h.segment_ref.file_id] }, params: { mt: "audio", x: artifactParam(h.segment_ref) } })}`
      : null;
  const clipText = (h: SearchHit) => {
    const l = h.segment_ref?.locator;
    return l?.kind === "audio_range" ? `${sampleSeconds(l.sample_start, l.sample_rate)}–${sampleSeconds(l.sample_end, l.sample_rate)} s` : "";
  };

  const show = async () => {
    setCtx({ status: "loading" });
    try {
      setCtx({ status: "shown", view: await searchApi.context(caseData.case_id, s, row.artifact_id) });
    } catch (err) {
      setCtx({ status: "failed", message: errorText(err, "The matches could not be shown.") });
    }
  };

  const revoke = async () => {
    if (!prov) return;
    setBusy(true);
    try {
      await searchApi.revoke(caseData.case_id, prov.derivative_id);
      forgetRuns();
      const again = await searchApi.rerun(caseData.case_id, s);
      go({ merge: { s: again.search_id } });
    } catch (err) {
      setMsg(errorText(err, "The derivative could not be revoked."));
    } finally {
      setBusy(false);
      setConfirm(false);
    }
  };

  const label = (h: SearchHit) => (h.word_indexes?.length ? `words ${h.word_indexes.map((i) => i + 1).join(", ")}` : `characters ${h.start + 1}–${h.end}`);
  return (
    <section className={sr.hit} aria-label="Search hits in this item" data-testid="search-hit-detail">
      <h3>
        {hits.length} {hits.length === 1 ? "match" : "matches"} in this item
      </h3>
      <ul className={sr.spans}>
        {hits.map((h) => (
          <li key={`${h.match_source}|${h.segment_index ?? ""}|${h.start}`} data-match-source={h.match_source}>
            <span>{sourceName(h.match_source)}</span>
            {h.regions?.length ? (
              <button
                type="button"
                className={sr.spanBtn}
                aria-pressed={ocr.indexOf(h) === region}
                onClick={() => onRegion(ocr.indexOf(h))}
                data-testid="ocr-span"
              >
                {label(h)}
              </button>
            ) : (
              <span className={e.sub}>{label(h)}</span>
            )}
            {clipHref(h) && (
              <a href={clipHref(h) ?? undefined} className={sr.link} data-testid="speech-hit-clip">
                Open the original clip {clipText(h)}
              </a>
            )}
          </li>
        ))}
      </ul>
      {prov && (
        <dl className={sr.prov} data-testid="ocr-provenance">
          <dt>Source</dt>
          <dd>OCR derivative, not the original pixels</dd>
          <dt>Method</dt>
          <dd>
            {prov.method} · {prov.engine} {prov.engine_version}
          </dd>
          <dt>Approved</dt>
          <dd>case history entry {prov.approved_seq}</dd>
          <dt>SHA-256</dt>
          <dd className={a.mono}>{prov.derivative_sha256}</dd>
        </dl>
      )}
      {ctx.status === "shown" ? (
        <div className={sr.context} data-testid="search-context">
          {ctx.view.units.map((u) => (
            <div key={`${u.match_source}|${u.field}|${u.segment_index ?? ""}`}>
              <span className={sr.unitHead}>{sourceName(u.match_source)}</span>
              <p className={sr.unit}>
                <Marked text={u.text} spans={u.spans} />
              </p>
            </div>
          ))}
          <span className={e.sub}>Shown because you asked. Recorded in the case history.</span>
        </div>
      ) : (
        <div className={sr.actions}>
          <button type="button" className={e.action} onClick={() => void show()} disabled={ctx.status === "loading"}>
            {ctx.status === "loading" ? "Opening…" : "Show matches in context"}
          </button>
          <span className={e.sub}>Showing is recorded in the case history.</span>
        </div>
      )}
      {ctx.status === "failed" && (
        <p className={e.warn} role="alert">
          {ctx.message}
        </p>
      )}
      {prov && (
        <div className={sr.actions}>
          {confirm ? (
            <>
              <span>Revoke this OCR derivative? Its words leave the index.</span>
              <button type="button" className={e.action} onClick={() => void revoke()} disabled={busy}>
                Revoke
              </button>
              <button type="button" className={sr.link} onClick={() => setConfirm(false)}>
                Cancel
              </button>
            </>
          ) : (
            <button type="button" className={sr.link} onClick={() => setConfirm(true)}>
              Revoke this OCR derivative
            </button>
          )}
        </div>
      )}
      {msg && (
        <p className={e.warn} role="alert">
          {msg}
        </p>
      )}
    </section>
  );
}

/** Why the Evidence list can't show a search's hits, with the way out. */
export function SearchUnavailable({ code }: { code: string }) {
  const { caseData, loc, go } = useWorkspace();
  const [busy, setBusy] = useState(false);
  const s = loc.params.s;
  const clear = () => go({ merge: { s: undefined, sq: undefined } });
  const again = async () => {
    if (!s) return;
    setBusy(true);
    try {
      const r = await searchApi.rerun(caseData.case_id, s);
      forgetRuns();
      go({ merge: { s: r.search_id } });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className={e.state} data-state="search" role="alert">
      {code === "search_stale" ? (
        <>
          <b>The case changed since this search ran.</b>
          <span>Its hits are not mixed with the current exhibits.</span>
          <button type="button" className={e.action} onClick={() => void again()} disabled={busy}>
            Run it again
          </button>
        </>
      ) : (
        <>
          <b>{code === "search_other_case" ? "This search belongs to another case." : "This search is not in this case."}</b>
          <button type="button" className={e.action} onClick={clear}>
            Clear search
          </button>
        </>
      )}
    </div>
  );
}
