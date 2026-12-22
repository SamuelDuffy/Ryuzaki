"use client";

// FF04: a document unit's detail in the inspector (a PDF page, a slide, a paragraph, a workbook
// cell, or the whole file when no unit could be read). From the row: format, unit, processing
// status and issues. Content only on request, each through an audited route:
//   - "Show text layer": the ORIGINAL text layer. A page or slide is drawn as a traceable
//     preview: each run placed at the position its content stream states, in a substitute font.
//   - "Show page image": the image a scanned page draws, as stored (the pixel grid OCR uses).
//   - "Show OCR derivative": the page's OCR words, outlined dashed over the page image and
//     labelled as a derivative with its engine and approval. It never replaces the original.
//   - "Download original": the exhibit's bytes, unchanged.
// Below: every unit of the document with its status, so a failed page is listed beside the
// readable ones and its original stays one click away. Content is dropped on reselect.
import { useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactParam, type ArtifactRow, type Polygon } from "@/lib/api/artifacts";
import {
  documentsApi,
  FORMAT_NAME,
  ISSUE_SHORT,
  UNIT_STATUS,
  unitText,
  type DocumentOcrView,
  type DocumentStructure,
  type DocumentUnitInfo,
  type DocumentUnitMeta,
  type DocumentView as TextView,
} from "@/lib/api/documents";
import { DataTable, type Column } from "@/components/ui";
import { buttonClass } from "@/components/ui/primitives";
import { useWorkspace } from "./workspace";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import d from "./documents.module.css";

type Load<T> = { status: "idle" } | { status: "loading" } | { status: "shown"; value: T } | { status: "failed"; message: string };
const OCR_STATE: Record<string, string> = { none: "none", pending: "pending review", approved: "approved", revoked: "revoked" };

function failure(err: unknown, what: string): string {
  if (err instanceof ApiError) {
    if (err.code === "revision_incompatible") return `This exhibit changed since the list was read: the ${what} can’t be shown.`;
    if (err.code === "source_unavailable" || err.code === "source_deleted") return "This document’s exhibit can’t be read now.";
    if (err.code === "derivative_not_found") return "This page has no OCR derivative.";
    if (err.code === "content_unsupported") return `This ${what} can’t be extracted here.`;
  }
  return errorText(err, `The ${what} could not be shown.`);
}

/** One audited fetch held by this selection only. */
function useLoad<T>(): [Load<T>, (f: () => Promise<T>, what: string) => Promise<void>] {
  const [state, setState] = useState<Load<T>>({ status: "idle" });
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const run = async (f: () => Promise<T>, what: string) => {
    setState({ status: "loading" });
    try {
      const value = await f();
      if (live.current) setState({ status: "shown", value });
    } catch (err) {
      if (live.current) setState({ status: "failed", message: failure(err, what) });
    }
  };
  return [state, run];
}

function Facts({ info, me, structure }: { info: DocumentUnitInfo; me: DocumentUnitMeta | undefined; structure: Load<DocumentStructure> }) {
  const sentence = (c: string) => (structure.status === "shown" ? (structure.value.issue_text.find((t) => t.code === c)?.text ?? c) : (ISSUE_SHORT[c] ?? c));
  return (
    <dl className={e.meta}>
      <dt>Format</dt>
      <dd>{FORMAT_NAME[info.format] ?? info.format}</dd>
      <dt>Unit</dt>
      <dd>
        {unitText(info)}
        {structure.status === "shown" && info.unit !== "whole" && <span className={e.sub}>of {structure.value.units.length} in this document</span>}
      </dd>
      <dt>Processing</dt>
      <dd data-testid="document-status">
        {UNIT_STATUS[info.status] ?? info.status}
        <span className={e.sub}>Document: {info.document_status}</span>
      </dd>
      {(info.issues ?? []).length > 0 && (
        <>
          <dt>Issues</dt>
          <dd data-testid="document-issues">
            {(info.issues ?? []).map((c) => (
              <span key={c} className={d.issue} data-issue={c}>
                {sentence(c)}
              </span>
            ))}
          </dd>
        </>
      )}
      {me && me.ocr !== "none" && (
        <>
          <dt>OCR</dt>
          <dd data-testid="document-ocr-state">
            Derivative {OCR_STATE[me.ocr]}
            <span className={e.sub}>Kept apart from the original; searched only once approved.</span>
          </dd>
        </>
      )}
    </dl>
  );
}

type PreviewProps = { info: DocumentUnitInfo; me: DocumentUnitMeta | undefined; text: TextView | null; ocr: DocumentOcrView | null; imgUrl: string | null; region: Polygon | null };

/** The page or slide box with the original runs and/or the page image (and OCR overlay). */
function PagePreview({ info, me, text, ocr, imgUrl, region }: PreviewProps) {
  const pageW = text?.width ?? me?.width ?? 612;
  const pageH = text?.height ?? me?.height ?? 792;
  const image = me?.image ?? null;
  const [bx0 = 0, by0 = 0, bx1 = 0, by1 = 0] = image?.box ?? [];
  const pct = (v: number, of: number) => `${(v / of) * 100}%`;
  return (
    <>
      <figure className={d.page} style={{ aspectRatio: `${pageW} / ${pageH}` }} data-testid="document-page" aria-label={`${unitText(info)} preview`}>
        {imgUrl && image && (
          <div className={d.scan} style={{ left: pct(bx0, pageW), top: pct(by0, pageH), width: pct(bx1 - bx0, pageW), height: pct(by1 - by0, pageH) }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={imgUrl} alt={`Image drawn on ${unitText(info)}`} data-testid="document-page-image" />
            {(ocr || region) && (
              <svg className={a.overlay} viewBox={`0 0 ${image.width} ${image.height}`} preserveAspectRatio="none" aria-hidden="true">
                {ocr?.words.map((w, i) => <polygon key={i} className={d.ocrWord} points={w.polygon.map((p) => `${p.x},${p.y}`).join(" ")} />)}
                {region && <polygon className={d.hit} points={region.points.map((p) => `${p.x},${p.y}`).join(" ")} data-testid="ocr-hit-region" />}
              </svg>
            )}
          </div>
        )}
        {text?.lines.map((ln, i) => (
          <span key={i} className={d.run} style={{ left: pct(ln.x, pageW), top: pct(ln.y - ln.size, pageH), fontSize: `${(ln.size / pageW) * 100}cqw` }}>
            {ln.text}
          </span>
        ))}
      </figure>
      <span className={e.sub}>
        {text && "Traceable preview: each run of the original text layer at the position the file states, in a substitute font. "}
        {imgUrl && "The page image as stored in the file. "}
        {ocr && "Dashed boxes: the OCR derivative’s words, not the original. "}
        Recorded in the case history.
      </span>
    </>
  );
}

function TextBlocks({ text, ocr }: { text: TextView | null; ocr: DocumentOcrView | null }) {
  return (
    <>
      {text && (
        <div className={e.text} data-testid="document-text">
          <span className={d.label}>Original text layer{text.truncated ? " (cut)" : ""}</span>
          <p>{text.text || <span className={e.sub}>No text in the original layer.</span>}</p>
          {text.formula && (
            <span className={e.sub}>
              Formula as written: <span className={a.mono}>{text.formula}</span>
            </span>
          )}
          {(text.fonts_missing ?? []).length > 0 && <span className={e.sub}>Fonts not embedded: {(text.fonts_missing ?? []).join(", ")}.</span>}
        </div>
      )}
      {ocr && (
        <div className={e.text} data-testid="document-ocr">
          <span className={d.label}>
            OCR derivative, not the original · {ocr.engine} {ocr.engine_version} · {ocr.status}
            {ocr.approved_seq != null ? ` (case history entry ${ocr.approved_seq})` : ""}
          </span>
          <p>{ocr.words.map((w) => w.text).join(" ")}</p>
        </div>
      )}
    </>
  );
}

const UNIT_COLUMNS: Column<DocumentUnitMeta>[] = [
  { id: "unit", header: "Unit", cell: (u) => unitText(u), sortValue: (u) => u.index, nowrap: true },
  { id: "status", header: "Status", cell: (u) => UNIT_STATUS[u.status] ?? u.status, sortValue: (u) => u.status },
  { id: "issues", header: "Issues", cell: (u) => ((u.issues ?? []).length ? (u.issues ?? []).map((i) => ISSUE_SHORT[i] ?? i).join(", ") : <span className={e.sub}>none</span>) },
  { id: "ocr", header: "OCR", cell: (u) => (u.unit === "page" && u.image ? OCR_STATE[u.ocr] : <span className={e.sub}>–</span>) },
];

function UnitList({ s, active }: { s: DocumentStructure; active: string }) {
  const { go } = useWorkspace();
  return (
    <div className={d.units}>
      {s.failures.length > 0 && (
        <p className={e.sub} data-testid="document-failures">
          Parts that failed: {s.failures.map((f) => `${f.part} (${ISSUE_SHORT[f.code] ?? f.code})`).join("; ")}. The original file is kept unchanged.
        </p>
      )}
      {s.units.length > 0 && (
        <DataTable
          caption={`Units of ${s.file_id}`}
          columns={UNIT_COLUMNS}
          rows={s.units.slice(0, 500)}
          rowKey={(u) => u.artifact_id}
          activeKey={active}
          onActiveChange={(_, u) => {
            if (u && u.artifact_id !== active) go({ merge: { x: artifactParam(u.ref) } });
          }}
          rowAttrs={(u) => ({ "data-unit-status": u.status, "data-unit": String(u.index) })}
          maxHeight="260px"
          data-testid="document-units"
        />
      )}
    </div>
  );
}

function useStructure(caseId: string, fileId: string): Load<DocumentStructure> {
  const [structure, setStructure] = useState<Load<DocumentStructure>>({ status: "idle" });
  useEffect(() => {
    let stop = false;
    setStructure({ status: "loading" });
    documentsApi
      .structure(caseId, fileId)
      .then((v) => !stop && setStructure({ status: "shown", value: v }))
      .catch((err: unknown) => !stop && setStructure({ status: "failed", message: failure(err, "document structure") }));
    return () => {
      stop = true;
    };
  }, [caseId, fileId]);
  return structure;
}

/** The page image as an object URL held by this selection, revoked on reselect or unmount. */
function useImage(): [Load<string>, (f: () => Promise<Blob>) => Promise<void>] {
  const [img, setImg] = useState<Load<string>>({ status: "idle" });
  const url = useRef<string | null>(null);
  useEffect(
    () => () => {
      if (url.current) URL.revokeObjectURL(url.current);
      url.current = null;
    },
    [],
  );
  const run = async (f: () => Promise<Blob>) => {
    setImg({ status: "loading" });
    try {
      const blob = await f();
      if (url.current) URL.revokeObjectURL(url.current);
      url.current = URL.createObjectURL(blob);
      setImg({ status: "shown", value: url.current });
    } catch (err) {
      setImg({ status: "failed", message: failure(err, "page image") });
    }
  };
  return [img, run];
}

const shownValue = <T,>(s: Load<T>): T | null => (s.status === "shown" ? s.value : null);

export function DocumentView({ caseId, row, openSignal }: { caseId: string; row: ArtifactRow; openSignal: number }) {
  const info = row.document;
  const structure = useStructure(caseId, row.ref.file_id);
  const [text, showText] = useLoad<TextView>();
  const [ocr, showOcr] = useLoad<DocumentOcrView>();
  const [img, showImg] = useImage();
  const [msg, setMsg] = useState("");
  const loc = row.ref.locator;
  const region = loc.kind === "page" ? (loc.region ?? null) : null;
  // A search hit's region only marks the page: content is always asked for the whole unit.
  const ref = loc.kind === "page" && loc.region ? { ...row.ref, locator: { kind: "page" as const, page_index: loc.page_index } } : row.ref;
  const me = shownValue(structure)?.units.find((u) => u.artifact_id === row.artifact_id);
  const isPage = info?.unit === "page" || info?.unit === "slide";

  const openText = () => showText(() => documentsApi.view(caseId, ref), "text layer");
  const openImage = () => showImg(() => documentsApi.pageImage(caseId, ref));
  const download = async () => {
    setMsg("");
    try {
      const blob = await documentsApi.original(caseId, ref);
      const u = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = u;
      link.download = `${row.ref.file_id}-original.${info?.format === "office_encrypted" ? "bin" : (info?.format ?? "bin")}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(u), 10_000);
      setMsg("Original downloaded, unchanged. Recorded in the case history.");
    } catch (err) {
      setMsg(failure(err, "original"));
    }
  };

  // Enter on the row asks for the unit's main view (text layer, or the scanned page image).
  const handled = useRef(0);
  useEffect(() => {
    if (openSignal <= handled.current) return;
    handled.current = openSignal;
    if (info?.status === "text") void openText();
    else if (info?.status === "image_only") void openImage();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSignal]);

  if (!info) return null;
  const textV = shownValue(text);
  const ocrV = shownValue(ocr);
  const imgV = shownValue(img);
  return (
    <div className={d.root} data-testid="document-view" data-unit-status={info.status}>
      <Facts info={info} me={me} structure={structure} />
      <div className={d.actions} role="group" aria-label="Document content">
        {info.status === "text" && (
          <button type="button" className={buttonClass("primary", { small: true })} data-inspector-open="true" onClick={() => void openText()} disabled={text.status === "loading"}>
            {text.status === "loading" ? "Opening…" : "Show text layer"}
          </button>
        )}
        {isPage && me?.image && (
          <button
            type="button"
            className={buttonClass(info.status === "image_only" ? "primary" : "secondary", { small: true })}
            data-inspector-open={info.status === "image_only" ? "true" : undefined}
            onClick={() => void openImage()}
            disabled={img.status === "loading"}
          >
            {img.status === "loading" ? "Opening…" : "Show page image"}
          </button>
        )}
        {me && me.ocr !== "none" && (
          <button type="button" className={buttonClass("secondary", { small: true })} onClick={() => void showOcr(() => documentsApi.ocr(caseId, ref), "OCR derivative")} disabled={ocr.status === "loading"} data-testid="show-ocr">
            {ocr.status === "loading" ? "Opening…" : "Show OCR derivative"}
          </button>
        )}
        <button type="button" className={buttonClass("ghost", { small: true })} onClick={() => void download()} data-testid="download-original">
          Download original
        </button>
        <span className={e.sub}>Each view is recorded in the case history.</span>
      </div>
      {msg && (
        <p className={e.sub} role="status">
          {msg}
        </p>
      )}
      {isPage && (textV || imgV) && <PagePreview info={info} me={me} text={textV} ocr={ocrV} imgUrl={imgV} region={region} />}
      <TextBlocks text={textV} ocr={ocrV} />
      {[text, ocr, img, structure].map((s, i) =>
        s.status === "failed" ? (
          <p key={i} className={e.warn} role="alert">
            {s.message}
          </p>
        ) : null,
      )}
      {structure.status === "shown" && <UnitList s={structure.value} active={row.artifact_id} />}
    </div>
  );
}
