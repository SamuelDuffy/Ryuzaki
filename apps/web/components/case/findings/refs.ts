// Evidence references in Findings, Leads and Reports: a plain label (ids only), the exact
// Evidence location of the record (scoped to its exhibit, the message `m` or artifact `x` key,
// so the audited viewer opens on it), and the reference status text the API reports.
import type { ArtifactRef } from "@/lib/api/artifacts";
import { artifactParam, locatorKey } from "@/lib/api/artifacts";
import type { MessageRef } from "@/lib/api/types";
import { caseHash, EMPTY_SCOPE, type CaseParams } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";

/** A reference as one line: exhibit and locator (`E8 · record 2`), never content. */
export function refLabel(r: ArtifactRef): string {
  const l = r.locator;
  switch (l.kind) {
    case "message":
      return `${r.file_id} · message ${l.row_index}`;
    case "record":
      return `${r.file_id} · record ${l.record_index}`;
    case "image":
      return `${r.file_id} · ${l.region ? "image region" : "image"}`;
    case "page":
      return `${r.file_id} · page ${l.page_index + 1}`;
    case "whole":
      return `${r.file_id} · whole exhibit`;
    case "video_frame":
      return `${r.file_id} · video frame ${locatorKey(r).slice(1)}`;
    case "audio_range":
      return `${r.file_id} · audio ${locatorKey(r).slice(1)}`;
  }
}

/** The Evidence keys that select this record. */
export function refParams(r: ArtifactRef): CaseParams {
  const l = r.locator;
  if (l.kind === "message")
    return messageParam({
      case_id: r.case_id,
      file_id: r.file_id,
      file_sha256: r.file_sha256,
      parse_revision: r.parse_revision,
      row_index: l.row_index,
    } as MessageRef);
  return { x: artifactParam(r) };
}

/** `/case/<id>#evidence?f=E1&m=…`: the exact record, scoped to its exhibit so it is listed. */
export function refHref(base: string, r: ArtifactRef): string {
  // BT03: an audio range opens the exact range in Multimedia examination > Audio.
  if (r.locator.kind === "audio_range")
    return `${base}${caseHash({ tab: "media", scope: { ...EMPTY_SCOPE, fileIds: [r.file_id] }, params: { mt: "audio", x: artifactParam(r) } })}`;
  // FF03: a video frame opens the player at that frame in Multimedia examination > Playback.
  if (r.locator.kind === "video_frame")
    return `${base}${caseHash({ tab: "media", scope: { ...EMPTY_SCOPE, fileIds: [r.file_id] }, params: { mt: "playback", x: artifactParam(r) } })}`;
  return `${base}${caseHash({ tab: "evidence", scope: { ...EMPTY_SCOPE, fileIds: [r.file_id] }, params: refParams(r) })}`;
}

/** The copyable reference (exhibit.parse_revision.locator, the Evidence `x` form; ids only). */
export const refId = (r: ArtifactRef) => artifactParam(r);

/** Stable identity of a reference (exhibit, bytes, revision and locator). */
export const refKey = (r: ArtifactRef) =>
  JSON.stringify([r.file_id, r.file_sha256, r.parse_revision, r.locator]);

export const REF_STATUS: Record<string, string> = {
  ok: "Resolves",
  source_deleted: "Exhibit deleted",
  revision_incompatible: "Exhibit changed",
  source_unavailable: "Exhibit unreadable",
  locator_unsupported: "Not readable here",
  locator_out_of_range: "No longer found",
  ref_other_case: "Another case",
};

/** Save the API's bytes as they came (the file then matches its stated hash). */
export function saveBlob(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
