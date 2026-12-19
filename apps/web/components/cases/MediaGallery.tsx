"use client";

// RP07: the Evidence table's Gallery view. The image artifacts in the shared scope as thumbnails,
// read from GET /artifacts (kind image, pinned to the table's snapshot). Previews are derivatives
// made on this computer (POST /artifacts/previews: ids, sizes, EXIF capture time, never pixels);
// each thumbnail's bytes come from the audited POST /artifacts/preview (recorded before they are
// sent) and live in an object URL dropped on the next read or unmount. An image with no preview
// says why. Picking a tile is the table's selection (`x`), so the detail pane and every other view
// follow it; Enter opens the original in the detail pane, as on a table row.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactsApi, locatorKey, type ArtifactRow } from "@/lib/api/artifacts";
import { PREVIEW_REASON, PREVIEWS_MAX, captureText, previewsApi, type MediaPreview } from "@/lib/api/previews";
import { scopeBounds, type CaseScope } from "@/lib/caseScope";
import { rowKey } from "./ArtifactTable";
import g from "./gallery.module.css";
import mo from "./modules.module.css";

const LIMIT = 200;
/** Thumbnails fetched at once. */
const PARALLEL = 4;
const STEP: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

type State =
  | { kind: "loading" }
  | { kind: "ready"; rows: ArtifactRow[]; n: number; previews: Map<string, MediaPreview> }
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
function useImages(caseId: string, scope: CaseScope, snapshotId: string, excluded: boolean): State {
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
        limit: LIMIT,
        snapshotId,
      });
      const previews = new Map<string, MediaPreview>();
      for (let i = 0; i < page.rows.length; i += PREVIEWS_MAX) {
        const res = await previewsApi.status(
          caseId,
          page.rows.slice(i, i + PREVIEWS_MAX).map((r) => r.ref),
        );
        for (const p of res.previews) previews.set(p.artifact_id, p);
      }
      if (run.live) setState({ kind: "ready", rows: page.rows, n: page.n_in_scope, previews });
    })().catch((err: unknown) => {
      if (!run.live) return;
      if (err instanceof ApiError && err.code === "snapshot_changed") return setState({ kind: "stale" });
      setState({ kind: "error", message: errorText(err, "The images could not be listed.") });
    });
    return () => {
      run.live = false;
    };
    // The scope's values, not its identity, decide a new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, snapshotId, fileKey, accountKey, scope.from, scope.to, scope.tz, excluded]);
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
  const t = p?.capture_time ? captureText(p.capture_time) : null;
  return (
    <dl className={g.caption}>
      <dt className={mo.srOnly}>Exhibit</dt>
      <dd className={g.ex}>{row.ref.file_id}</dd>
      <dt className={mo.srOnly}>Size</dt>
      <dd>{dims ? `${dims.width} × ${dims.height} px` : "size not read"}</dd>
      <dt className={mo.srOnly}>Capture time (EXIF)</dt>
      <dd className={g.time} title={t?.offset} data-testid="tile-capture-time">
        {t ? t.when : "no capture time"}
      </dd>
    </dl>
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
  const state = useImages(caseId, scope, snapshotId, excluded);
  const ready = state.kind === "ready" ? state : null;
  const rows = useMemo(() => ready?.rows ?? [], [ready]);
  const previews = useMemo(
    () => (ready ? rows.map((r) => ready.previews.get(r.artifact_id)).filter((p): p is MediaPreview => !!p) : []),
    [ready, rows],
  );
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

  return (
    <div className={g.wrap}>
      <p className={mo.muted}>
        {state.n} {state.n === 1 ? "image" : "images"}
        {state.n > rows.length ? ` (first ${rows.length} shown)` : ""} · previews made on this computer, originals unchanged · each preview
        shown is recorded in the case history
      </p>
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
    </div>
  );
}
