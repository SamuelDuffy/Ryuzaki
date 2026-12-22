"use client";

// An image artifact's native detail (RP03): dimensions, hash and size from the manifest row;
// the pixels only after "Show image", through the audited POST /artifacts/content (recorded
// before the bytes are sent). The bytes live in an object URL held by this component and are
// dropped on reselect or unmount. Regions are drawn as SVG on the original pixel grid
// (viewBox = width x height), so a polygon maps exactly whatever the displayed size.
import { useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactsApi, type ArtifactRow } from "@/lib/api/artifacts";
import { PreviewFacts } from "./PreviewFacts";
import { PreviewView } from "./PreviewView";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import { buttonClass } from "@/components/ui/primitives";
import { MeasureTool } from "./MeasureTool";

// The row's time is the image reader's EXIF capture time (one reading with the preview facts).
const IMAGE_TIME: Record<string, string> = {
  explicit: "placed on the case clock by the offset the file records",
  assumed: "no offset recorded: read as UTC (assumed), counted only with assumed times",
  absent: "no capture time in the file",
  unreadable: "capture time unreadable: not placed",
};

type Shown = { status: "idle" } | { status: "loading" } | { status: "shown"; url: string } | { status: "failed"; message: string };

function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "revision_incompatible") return "This exhibit changed since the list was read: the image can’t be shown.";
    if (err.code === "source_unavailable" || err.code === "source_deleted") return "This image’s exhibit can’t be read now.";
    if (err.code === "content_unsupported") return "This file can’t be shown as an image.";
  }
  return errorText(err, "The image could not be shown.");
}

export function ImageView({ caseId, row, openSignal, measureOpen = false }: { caseId: string; row: ArtifactRow; openSignal: number; measureOpen?: boolean }) {
  const [shown, setShown] = useState<Shown>({ status: "idle" });
  const urlRef = useRef<string | null>(null);
  const live = useRef(true);
  const dims = row.dimensions;
  const loc = row.ref.locator;
  const region = loc.kind === "image" ? (loc.region ?? null) : null;
  const previewOnly = row.image?.format === "tiff" || row.image?.format === "heic";

  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
    };
  }, []);

  const show = async () => {
    setShown({ status: "loading" });
    try {
      const blob = await artifactsApi.content(caseId, row.ref);
      if (!live.current) return;
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = URL.createObjectURL(blob);
      setShown({ status: "shown", url: urlRef.current });
    } catch (err) {
      if (live.current) setShown({ status: "failed", message: failure(err) });
    }
  };

  // Enter on the table row asks for the view (the same audited request as the button). The
  // panel resets the signal on every new selection, so a reload or reselect never fetches.
  const handled = useRef(0);
  useEffect(() => {
    if (openSignal <= handled.current) return;
    handled.current = openSignal;
    void show();
    // `show` is recreated each render; only a new signal asks again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSignal]);

  return (
    <>
      <dl className={e.meta}>
        <dt>Size</dt>
        <dd>{dims ? `${dims.width} × ${dims.height} px` : "not read"}</dd>
        <dt>Type</dt>
        <dd>{row.media_type ?? "not recorded"}</dd>
        <dt>Bytes</dt>
        <dd>{row.n_bytes?.toLocaleString("en-GB") ?? "–"}</dd>
        <dt>Time</dt>
        <dd>
          {IMAGE_TIME[row.time_status] ?? "not read"}
          <span className={e.sub}>From the image’s EXIF, the reading the capture time below shows.</span>
        </dd>
        <dt>SHA-256</dt>
        <dd className={a.mono}>{row.file_sha256}</dd>
        {region && (
          <>
            <dt>Region</dt>
            <dd>{region.points.length}-point polygon in original pixels</dd>
          </>
        )}
      </dl>
      <PreviewFacts caseId={caseId} row={row} />
      {/* FF02: TIFF and HEIC originals are not shown by browsers: a view-size preview is. */}
      {previewOnly && <PreviewView caseId={caseId} row={row} openSignal={openSignal} />}
      {!previewOnly &&
        (shown.status === "shown" && dims ? (
          <div className={e.text} data-testid="artifact-image">
            <MeasureTool caseId={caseId} row={row} width={dims.width} height={dims.height} initiallyOpen={measureOpen}>
              {/* An object URL of the audited bytes: next/image can't take it. */}
              {/* The stored grid, never turned by an EXIF tag, so regions and measurements line up. */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={shown.url} width={dims.width} height={dims.height} alt={`${row.ref.file_id} image`} style={{ imageOrientation: "none" }} />
              <svg
                className={a.overlay}
                viewBox={`0 0 ${dims.width} ${dims.height}`}
                preserveAspectRatio="none"
                aria-hidden={!region}
                role={region ? "img" : undefined}
                aria-label={region ? "Region on the image" : undefined}
                data-testid="region-overlay"
              >
                {region && <polygon points={region.points.map((p) => `${p.x},${p.y}`).join(" ")} />}
              </svg>
            </MeasureTool>
            <span className={e.sub}>
              Original bytes, shown unchanged
              {row.image?.orientation && row.image.orientation !== 1 ? " on the stored grid (orientation tag not applied)" : ""}. Recorded in the case history.
            </span>
          </div>
        ) : (
          <div className={e.openRow}>
            <button
              type="button"
              className={buttonClass("primary", { small: true })}
              data-inspector-open="true"
              onClick={() => void show()}
              disabled={shown.status === "loading"}
            >
              {shown.status === "loading" ? "Opening…" : "Show image"}
            </button>
            <span className={e.sub}>Showing is recorded in the case history.</span>
          </div>
        ))}
      {shown.status === "failed" && (
        <p className={e.warn} role="alert">
          {shown.message}
        </p>
      )}
    </>
  );
}
