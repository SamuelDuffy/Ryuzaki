"use client";

// RP07: an image's preview facts in the detail pane, from the metadata-only status route: the EXIF
// capture time as device metadata with its offset status (never placed on UTC without an offset),
// and the preview derivative that is linked to this original (its id, size and pixel mapping), or
// why there is none. No pixels are fetched here.
import { useEffect, useState } from "react";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { PREVIEW_REASON, captureText, previewsApi, type MediaPreview } from "@/lib/api/previews";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";

export function PreviewFacts({ caseId, row }: { caseId: string; row: ArtifactRow }) {
  const [p, setP] = useState<MediaPreview | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const run = { live: true };
    previewsApi
      .status(caseId, [row.ref])
      .then((r) => run.live && setP(r.previews[0] ?? null))
      .catch(() => run.live && setFailed(true));
    return () => {
      run.live = false;
    };
  }, [caseId, row.ref]);
  if (failed) return null;
  if (!p) return <p className={e.sub}>Reading the image metadata…</p>;
  const t = p.capture_time ? captureText(p.capture_time) : null;
  return (
    <dl className={e.meta} data-testid="preview-facts">
      <dt>Capture time</dt>
      <dd data-testid="capture-time">
        {t ? t.when : "none recorded"}
        <span className={e.sub}>
          {t ? `EXIF ${p.capture_time?.tag}, device clock: ${t.offset}` : "The file has no readable EXIF capture time."}
        </span>
        {p.capture_time?.utc && (
          <span className={e.sub}>{`UTC by that offset: ${p.capture_time.utc.replace("T", " ").replace("Z", "")}`}</span>
        )}
      </dd>
      <dt>Preview</dt>
      {p.status === "ready" && p.derivative ? (
        <dd>
          {p.width} × {p.height} px, made from this original
          <span className={e.sub}>
            1 preview pixel ≈ {((p.source_width ?? 0) / (p.width ?? 1)).toFixed(2)} original pixels · derivative{" "}
            <span className={a.mono}>{p.derivative.derivative_id.slice(0, 12)}</span>
          </span>
        </dd>
      ) : (
        <dd data-testid="preview-unavailable">Unavailable: {PREVIEW_REASON[p.reason ?? "corrupt"]}</dd>
      )}
    </dl>
  );
}
