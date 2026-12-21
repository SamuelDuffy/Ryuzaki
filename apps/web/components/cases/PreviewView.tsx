"use client";

// FF02: the detail view of an image the browser can't show from its original bytes (TIFF, HEIC).
// It shows the view-size preview derivative (1,600 px) of one page, made on this computer and
// recorded as viewed before its bytes are sent; a TIFF steps through its pages, each named by a
// page ref. A HEIC (no decoder on this computer) says so. The original is kept unchanged and is
// never shown by this view; the object URL is dropped on the next page or unmount.
import { useEffect, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { PREVIEW_REASON, previewsApi, type MediaPreview } from "@/lib/api/previews";
import { buttonClass } from "@/components/ui/primitives";
import e from "./evidence.module.css";

type Shown = { status: "idle" } | { status: "loading" } | { status: "shown"; url: string; p: MediaPreview } | { status: "unavailable"; why: string };

export function PreviewView({ caseId, row, openSignal }: { caseId: string; row: ArtifactRow; openSignal: number }) {
  const facts = row.image;
  const nPages = facts?.n_pages ?? 1;
  const [page, setPage] = useState(0);
  const [shown, setShown] = useState<Shown>({ status: "idle" });
  const urlRef = useRef<string | null>(null);
  const live = useRef(true);
  const alive = () => live.current;
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
    };
  }, []);

  const show = async (index: number) => {
    setPage(index);
    setShown({ status: "loading" });
    const ref = facts?.format === "tiff" ? { ...row.ref, locator: { kind: "page" as const, page_index: index } } : row.ref;
    try {
      const p = (await previewsApi.status(caseId, [ref], "view")).previews[0];
      if (!alive()) return;
      if (!p || p.status !== "ready") {
        setShown({
          status: "unavailable",
          why: PREVIEW_REASON[p?.reason ?? "corrupt"],
        });
        return;
      }
      const blob = await previewsApi.content(caseId, p);
      if (!alive()) return;
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = URL.createObjectURL(blob);
      setShown({ status: "shown", url: urlRef.current, p });
    } catch (err) {
      if (alive())
        setShown({
          status: "unavailable",
          why: errorText(err, "the preview could not be read"),
        });
    }
  };

  const handled = useRef(0);
  useEffect(() => {
    if (openSignal <= handled.current) return;
    handled.current = openSignal;
    void show(0);
    // Only a new signal asks again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSignal]);

  const pager =
    nPages > 1 ? (
      <div className={e.openRow} role="group" aria-label="Pages">
        <button
          type="button"
          className={buttonClass("secondary", { small: true })}
          disabled={page === 0 || shown.status === "loading"}
          onClick={() => void show(page - 1)}
        >
          Previous page
        </button>
        <span data-testid="page-position">
          Page {page + 1} of {nPages}
          {facts?.pages[page]?.reduced_resolution ? " (reduced-resolution copy)" : ""}
        </span>
        <button
          type="button"
          className={buttonClass("secondary", { small: true })}
          disabled={page >= nPages - 1 || shown.status === "loading"}
          onClick={() => void show(page + 1)}
        >
          Next page
        </button>
      </div>
    ) : null;

  if (shown.status === "idle" || shown.status === "loading")
    return (
      <div className={e.openRow}>
        <button
          type="button"
          className={buttonClass("primary", { small: true })}
          data-inspector-open="true"
          onClick={() => void show(page)}
          disabled={shown.status === "loading"}
        >
          {shown.status === "loading" ? "Opening…" : "Show preview"}
        </button>
        <span className={e.sub}>This format is shown from a preview made on this computer. Showing is recorded in the case history.</span>
      </div>
    );
  if (shown.status === "unavailable")
    return (
      <>
        {pager}
        <p className={e.warn} role="alert" data-testid="view-unavailable">
          No preview: {shown.why}
        </p>
      </>
    );
  const p = shown.p;
  return (
    <div className={e.text} data-testid="artifact-preview-view">
      {pager}
      {/* An object URL of the audited preview bytes: next/image can't take it. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={shown.url}
        width={p.width ?? undefined}
        height={p.height ?? undefined}
        alt={`${row.ref.file_id} page ${page + 1} preview`}
        style={{ maxWidth: "100%", height: "auto" }}
      />
      <span className={e.sub}>
        Preview of page {page + 1} ({p.width} × {p.height} px from {p.source_width} × {p.source_height} px), not the original bytes. Recorded in the case
        history.
      </span>
    </div>
  );
}
