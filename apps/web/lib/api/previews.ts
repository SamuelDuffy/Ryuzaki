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

/** Refs the status route takes in one request. */
export const PREVIEWS_MAX = 100;

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const previewsApi = {
  status(caseId: string, refs: ArtifactRef[]): Promise<PreviewsResponse> {
    return request("POST", path(caseId, "/artifacts/previews"), { refs });
  },
  /** One preview's PNG bytes, recorded as viewed before they are returned. */
  content(caseId: string, p: MediaPreview): Promise<Blob> {
    return request("POST", path(caseId, "/artifacts/preview"), { ref: { ...p.ref, derivative: p.derivative } }, true);
  },
};

/** Why an image has no preview, in plain words. */
export const PREVIEW_REASON: Record<PreviewReason, string> = {
  format_unsupported: "not a PNG: only PNG previews are made here",
  corrupt: "the file is damaged or incomplete",
  dimensions_exceeded: "too large to preview safely (a side over 8,192 px)",
  pixels_exceeded: "too large to preview safely (over 4.2 megapixels)",
  inflate_exceeded: "its data is larger than its header allows",
  interlaced_unsupported: "interlaced PNG is not supported",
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
