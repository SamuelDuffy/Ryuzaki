"use client";

// RP07: the Evidence table's Gallery view. The image artifacts in the shared scope as thumbnails,
// read from GET /artifacts (kind image, pinned to the table's snapshot). Previews are derivatives
// made on this computer (POST /artifacts/previews: ids, sizes, EXIF capture time, never pixels);
// each thumbnail's bytes come from the audited POST /artifacts/preview (recorded before they are
// sent) and live in an object URL dropped on the next read or unmount. An image with no preview
// says why. Picking a tile is the table's selection (`x`), so the detail pane and every other view
// follow it; Enter opens the original in the detail pane, as on a table row.
// FF02: JPEG, WebP, TIFF and HEIC as well as PNG; thumbnails are paged (PAGE tiles a page, read by
// the table's cursor), so a 2,000-photo case reads and previews one page at a time; each tile says
// its format and whether its thumbnail was turned upright; "Image formats on this computer" is the
// host coverage table the status route returns.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactsApi, locatorKey, type ArtifactRow } from "@/lib/api/artifacts";
import { PREVIEW_REASON, PREVIEWS_MAX, captureText, formatText, previewsApi, type ImageFormatSupport, type MediaPreview } from "@/lib/api/previews";
import { scopeBounds, type CaseScope } from "@/lib/caseScope";
import { rowKey } from "./ArtifactTable";
import g from "./gallery.module.css";
import mo from "./modules.module.css";

/** Tiles on one page (one artifacts page and one preview-status batch). */
const PAGE = 60;
/** Thumbnails fetched at once. */
const PARALLEL = 4;
const STEP: Record<string, number> = {
  ArrowRight: 1,
  ArrowDown: 1,
  ArrowLeft: -1,
  ArrowUp: -1,
};

type State =
  | { kind: "loading" }
  | {
      kind: "ready";
      rows: ArtifactRow[];
      n: number;
      previews: Map<string, MediaPreview>;
      next: string | null;
      support: ImageFormatSupport[];
    }
  | { kind: "stale" }
  | { kind: "error"; message: string };

/** Table | Gallery, in the Evidence table's header (kept in the URL as `vm=gallery`). */
export function ViewToggle({ gallery, onChange }: { gallery: boolean; onChange: (gallery: boolean) => void }) {
  return (
    <div className={g.toggle} role="group" aria-label="Evidence view">
      <button type="button" aria-pressed={!gallery} onClick={() => onChange(false)}>
        Table
      </button>
      <button type="button" aria-pressed={gallery} onClick={() => onChange(true)}>
        Gallery
      </button>
    </div>
  );
}

/** The thumbnails' object URLs (audited fetches, a few at a time), dropped on change or unmount. */
function useThumbs(caseId: string, previews: MediaPreview[]) {
  const [urls, setUrls] = useState<Map<string, string>>(new Map());
  const [failed, setFailed] = useState<Map<string, string>>(new Map());
  const key = previews.map((p) => p.derivative?.derivative_id ?? "").join(",");
  useEffect(() => {
    const run = { live: true };
    const live = () => run.live;
    const made: string[] = [];
    setUrls(new Map());
    setFailed(new Map());
    const queue = previews.filter((p) => p.status === "ready");
    const worker = async () => {
      for (let p = queue.shift(); p && live(); p = queue.shift()) {
        const id = p.artifact_id;
        try {
          const blob = await previewsApi.content(caseId, p);
          if (!live()) return;
          const url = URL.createObjectURL(blob);
          made.push(url);
          setUrls((m) => new Map(m).set(id, url));
        } catch (err) {
          if (!live()) return;
          const changed = err instanceof ApiError && err.code === "derivative_changed";
          const why = changed ? "the preview changed since it was listed" : errorText(err, "the preview could not be read");
          setFailed((m) => new Map(m).set(id, why));
        }
      }
    };
    void Promise.all(Array.from({ length: PARALLEL }, worker));
    return () => {
      run.live = false;
      for (const u of made) URL.revokeObjectURL(u);
    };
    // The derivatives listed decide a new read, not the array's identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, key]);
  return { urls, failed };
}

/** The image rows of the scope (pinned to the table's snapshot) and their preview status. */
function useImages(caseId: string, scope: CaseScope, snapshotId: string, at: { excluded: boolean; cursor: string | null }): State {
  const { excluded, cursor } = at;
  const [state, setState] = useState<State>({ kind: "loading" });
  const fileKey = scope.fileIds.join(",");
  const accountKey = scope.accountRefs.join(",");
  useEffect(() => {
    if (excluded) return;
    const run = { live: true };
    setState({ kind: "loading" });
    (async () => {
      const page = await artifactsApi.page(caseId, {
        fileIds: scope.fileIds,
        accountRefs: scope.accountRefs,
        kinds: ["image"],
        ...scopeBounds(scope),
        undated: "include",
        limit: PAGE,
        snapshotId,
        cursor: cursor ?? undefined,
      });
      const previews = new Map<string, MediaPreview>();
      let support: ImageFormatSupport[] = [];
      for (let i = 0; i < page.rows.length; i += PREVIEWS_MAX) {
        const res = await previewsApi.status(
          caseId,
          page.rows.slice(i, i + PREVIEWS_MAX).map((r) => r.ref),
        );
        for (const p of res.previews) previews.set(p.artifact_id, p);
        support = res.support ?? support;
      }
      if (run.live)
        setState({
          kind: "ready",
          rows: page.rows,
          n: page.n_in_scope,
          previews,
          next: page.next_cursor ?? null,
          support,
        });
    })().catch((err: unknown) => {
      if (!run.live) return;
      if (err instanceof ApiError && err.code === "snapshot_changed") return setState({ kind: "stale" });
      setState({
        kind: "error",
        message: errorText(err, "The images could not be listed."),
      });
    });
    return () => {
      run.live = false;
    };
    // The scope's values, not its identity, decide a new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, snapshotId, fileKey, accountKey, scope.from, scope.to, scope.tz, excluded, cursor]);
  return state;
}

function Thumb({ row, p, url, why }: { row: ArtifactRow; p?: MediaPreview; url?: string; why?: string }) {
  if (url && p?.width && p.height)
    // An object URL of the audited preview bytes: next/image can't take it.
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={url} width={p.width} height={p.height} alt={`Preview of ${row.ref.file_id}`} />;
  if (why)
    return (
      <span className={g.none} data-testid="preview-unavailable">
        <b>Preview unavailable</b>
        <span>{why}</span>
      </span>
    );
  return <span className={g.none}>Reading…</span>;
}

function Caption({ row, p }: { row: ArtifactRow; p?: MediaPreview }) {
  const dims = row.dimensions;
  const fmt = formatText(row.image);
  const turned = p?.orientation_applied && p.orientation_applied !== 1;
  const t = p?.capture_time ? captureText(p.capture_time) : null;
  return (
    <dl className={g.caption}>
      <dt className={mo.srOnly}>Exhibit</dt>
      <dd className={g.ex}>{row.ref.file_id}</dd>
      <dt className={mo.srOnly}>Size</dt>
      <dd>{dims ? `${dims.width} × ${dims.height} px` : "size not read"}</dd>
      {fmt && (
        <>
          <dt className={mo.srOnly}>Format</dt>
          <dd data-testid="tile-format">
            {fmt}
            {turned ? " · shown upright" : ""}
          </dd>
        </>
      )}
      <dt className={mo.srOnly}>Capture time (EXIF)</dt>
      <dd className={g.time} title={t?.offset} data-testid="tile-capture-time">
        {t ? t.when : "no capture time"}
      </dd>
    </dl>
  );
}

/** Previous | 61–120 of 2,000 | Next, when the scope has more images than one page. */
function Pager({ index, shown, n, onBack, onNext }: { index: number; shown: number; n: number; onBack: () => void; onNext: (() => void) | null }) {
  if (n <= PAGE) return null;
  const first = index * PAGE + 1;
  return (
    <div className={g.pager} role="group" aria-label="Gallery pages">
      <button type="button" className={g.link} disabled={index === 0} onClick={onBack}>
        Previous
      </button>
      <span data-testid="gallery-range">
        {first.toLocaleString("en-GB")}–{(first + shown - 1).toLocaleString("en-GB")} of {n.toLocaleString("en-GB")}
      </span>
      <button type="button" className={g.link} disabled={!onNext} onClick={() => onNext?.()}>
        Next
      </button>
    </div>
  );
}

/** This computer's image coverage: which formats get previews, with which pinned decoder. */
function Support({ rows }: { rows: ImageFormatSupport[] }) {
  if (!rows.length) return null;
  return (
    <details className={g.support} data-testid="image-support">
      <summary>Image formats on this computer</summary>
      <table>
        <caption className={mo.srOnly}>Image formats on this computer</caption>
        <thead>
          <tr>
            <th scope="col">Format</th>
            <th scope="col">Metadata</th>
            <th scope="col">Preview</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.format} data-format={r.format}>
              <th scope="row">{r.format.toUpperCase()}</th>
              <td>read</td>
              <td>
                {r.preview === "available" ? (r.decoder ?? "available") : PREVIEW_REASON[(r.reason ?? "codec_unavailable") as keyof typeof PREVIEW_REASON]}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

/** The index a navigation key moves to, or null for any other key. */
function moveTo(key: string, i: number, n: number): number | null {
  if (key === "Home") return 0;
  if (key === "End") return n - 1;
  const step = STEP[key];
  return step === undefined ? null : Math.max(0, Math.min(n - 1, i + step));
}

export function MediaGallery({
  caseId,
  scope,
  snapshotId,
  isCurrent,
  onPick,
  onEnter,
  onRefresh,
}: {
  caseId: string;
  scope: CaseScope;
  /** The table's snapshot: the gallery never mixes two versions of the case. */
  snapshotId: string;
  isCurrent: (row: ArtifactRow) => boolean;
  onPick: (row: ArtifactRow) => void;
  onEnter: (row: ArtifactRow) => void;
  onRefresh: () => void;
}) {
  const excluded = scope.kinds.length > 0 && !scope.kinds.includes("image");
  // The cursors of the pages read so far (index 0: the first page); back is the previous one.
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const scopeKey = `${snapshotId}|${scope.fileIds.join(",")}|${scope.accountRefs.join(",")}|${scope.from}|${scope.to}`;
  const [seenKey, setSeenKey] = useState(scopeKey);
  if (seenKey !== scopeKey) {
    setSeenKey(scopeKey);
    setCursors([null]);
  }
  const pageIndex = cursors.length - 1;
  const state = useImages(caseId, scope, snapshotId, {
    excluded,
    cursor: cursors[pageIndex] ?? null,
  });
  const ready = state.kind === "ready" ? state : null;
  const rows = useMemo(() => ready?.rows ?? [], [ready]);
  const previews = useMemo(() => (ready ? rows.map((r) => ready.previews.get(r.artifact_id)).filter((p): p is MediaPreview => !!p) : []), [ready, rows]);
  const { urls, failed } = useThumbs(caseId, previews);
  const tiles = useRef(new Map<string, HTMLLIElement>());
  const current = Math.max(0, rows.findIndex(isCurrent));

  const onKey = (k: KeyboardEvent<HTMLLIElement>, i: number) => {
    const here = rows[i];
    const to = moveTo(k.key, i, rows.length);
    const target = to === null ? undefined : rows[to];
    if (target) {
      k.preventDefault();
      onPick(target);
      tiles.current.get(rowKey(target))?.focus();
    } else if (here && (k.key === " " || k.key === "Enter")) {
      k.preventDefault();
      if (k.key === "Enter") onEnter(here);
      else onPick(here);
    }
  };

  if (excluded) return <p className={mo.muted}>The evidence types filter leaves out images.</p>;
  if (state.kind === "loading") return <p className={mo.muted}>Reading the images…</p>;
  if (state.kind === "stale")
    return (
      <div className={g.state} role="alert">
        <b>The exhibits changed since this list was read.</b>
        <button type="button" className={g.link} onClick={onRefresh}>
          Read the current exhibits
        </button>
      </div>
    );
  if (state.kind === "error")
    return (
      <p className={g.state} role="alert">
        {state.message}
      </p>
    );
  if (!rows.length) return <p className={mo.muted}>No images in this selection.</p>;

  const next = state.next;
  const pager = (
    <Pager
      index={pageIndex}
      shown={rows.length}
      n={state.n}
      onBack={() => setCursors((c) => c.slice(0, -1))}
      onNext={next ? () => setCursors((c) => [...c, next]) : null}
    />
  );

  return (
    <div className={g.wrap}>
      <p className={mo.muted}>
        {state.n.toLocaleString("en-GB")} {state.n === 1 ? "image" : "images"} · previews made on this computer, originals unchanged · each preview shown is
        recorded in the case history
      </p>
      <Support rows={state.support} />
      {pager}
      <ul className={g.grid} role="listbox" aria-label="Images in this selection" data-testid="media-gallery">
        {rows.map((row, i) => {
          const p = state.previews.get(row.artifact_id);
          const why = p?.status === "unavailable" ? PREVIEW_REASON[p.reason ?? "corrupt"] : failed.get(row.artifact_id);
          return (
            <li
              key={rowKey(row)}
              ref={(el) => {
                if (el) tiles.current.set(rowKey(row), el);
                else tiles.current.delete(rowKey(row));
              }}
              role="option"
              aria-selected={isCurrent(row)}
              tabIndex={i === current ? 0 : -1}
              className={g.tile}
              onClick={() => onPick(row)}
              onKeyDown={(k) => onKey(k, i)}
              data-testid="gallery-tile"
              data-artifact={`${row.ref.file_id}:${locatorKey(row.ref)}`}
              data-preview={p?.status ?? "unknown"}
            >
              <div className={g.thumb}>
                <Thumb row={row} p={p} url={urls.get(row.artifact_id)} why={why} />
              </div>
              <Caption row={row} p={p} />
            </li>
          );
        })}
      </ul>
      {pager}
    </div>
  );
}
