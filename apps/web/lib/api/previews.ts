// RP07: image previews for the Evidence gallery. The status route is metadata only (derivative
// ids, sizes, the EXIF capture time as device metadata); the bytes come from the audited preview
// route, which records the viewing before it answers, and live only in an object URL.
import { request } from "./client";
import type { ArtifactRef } from "./artifacts";
import type { components } from "./schema";

type S = components["schemas"];
export type MediaPreview = S["MediaPreview"];
export type PreviewsResponse = S["PreviewsResponse"];
export type ExifCaptureTime = S["ExifCaptureTime"];
export type PreviewReason = NonNullable<MediaPreview["reason"]>;
export type ImageFormatSupport = S["ImageFormatSupport"];
export type ImageFormatFacts = S["ImageFormatFacts"];
/** FF02: a thumbnail (256 px, the gallery) or a view (1,600 px, the inspector). */
export type PreviewSize = "thumb" | "view";

/** Refs the status route takes in one request. */
export const PREVIEWS_MAX = 100;

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const previewsApi = {
  status(caseId: string, refs: ArtifactRef[], size: PreviewSize = "thumb"): Promise<PreviewsResponse> {
    return request("POST", path(caseId, "/artifacts/previews"), { refs, size });
  },
  /** One preview's PNG bytes, recorded as viewed before they are returned. */
  content(caseId: string, p: MediaPreview): Promise<Blob> {
    return request("POST", path(caseId, "/artifacts/preview"), { ref: { ...p.ref, derivative: p.derivative }, size: p.size }, true);
  },
};

/** Why an image has no preview, in plain words. */
export const PREVIEW_REASON: Record<PreviewReason, string> = {
  format_unsupported: "no preview is made for this format",
  corrupt: "the file is damaged or incomplete",
  dimensions_exceeded: "too large to preview safely (a side over 8,192 px)",
  pixels_exceeded: "too large to preview safely (over 4.2 megapixels)",
  inflate_exceeded: "its data is larger than its header allows",
  interlaced_unsupported: "interlaced PNG is not supported",
  codec_unavailable: "no decoder for this format on this computer: metadata read, original kept",
  codec_unsupported: "its compression is not decoded here: metadata read, original kept",
  mode_unsupported: "its sample format (32-bit or floating point) is not previewed",
  animated_unsupported: "animated image: not previewed",
  not_an_image: "not an image",
  ref_other_case: "belongs to another case",
  source_deleted: "its exhibit was removed",
  revision_incompatible: "its exhibit changed since the list was read",
  source_unavailable: "its exhibit can’t be read now",
  locator_unsupported: "this reference can’t name an image",
  ref_not_found: "no image has this reference",
};

/** The EXIF capture time as metadata: the wall time as written and whether its offset is known. */
export function captureText(t: ExifCaptureTime): {
  when: string;
  offset: string;
} {
  const when = t.local.replace("T", " ");
  return t.offset
    ? {
        when: `${when} (UTC${t.offset})`,
        offset: "offset recorded in the file",
      }
    : { when, offset: "no offset recorded: zone unknown, not placed on UTC" };
}

/** EXIF orientation values in words: how the picture is turned from the stored grid. */
export const ORIENTATION_TEXT: Record<number, string> = {
  1: "as stored",
  2: "mirrored left to right",
  3: "turned 180°",
  4: "mirrored top to bottom",
  5: "mirrored and turned 90° anticlockwise",
  6: "turned 90° clockwise",
  7: "mirrored and turned 90° clockwise",
  8: "turned 90° anticlockwise",
};

/** The orientation the file declares, in words, with where it came from; null when none. */
export function orientationText(f: ImageFormatFacts | null | undefined): string | null {
  if (!f) return null;
  if (f.orientation_status === "unreadable") return "orientation tag unreadable: shown as stored";
  if (f.orientation == null) return null;
  const src = f.orientation_source === "heif_transform" ? "HEIF transform" : "EXIF";
  return `${ORIENTATION_TEXT[f.orientation] ?? "unknown"} (${src} ${f.orientation})`;
}

/** Short format line: "JPEG · progressive dct" or "TIFF · lzw · 3 pages". */
export function formatText(f: ImageFormatFacts | null | undefined): string | null {
  if (!f) return null;
  const parts = [f.format.toUpperCase(), f.codec.replaceAll("_", " ")];
  if (f.n_pages > 1) parts.push(`${f.n_pages} pages`);
  if (f.animated) parts.push("animated");
  return parts.join(" · ");
}
