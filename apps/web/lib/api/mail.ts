// FF08: mail and containers. Listings are metadata only (no body text, no subject); the HTML view
// and the bytes download are audited reads that name the exhibit's SHA-256.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type MailContainersResponse = S["MailContainersResponse"];
export type MailContainer = S["MailContainer"];
export type MailExhibit = S["MailExhibit"];
export type MailRecord = S["MailRecord"];
export type MailPart = S["MailPart"];
export type MailPointer = S["MailPointer"];
export type ArchiveListing = S["ArchiveListing"];
export type ArchiveMember = S["ArchiveMember"];
export type RepeatGroup = S["RepeatGroup"];
export type HtmlReport = S["HtmlReport"];
export type MailHtmlResponse = S["MailHtmlResponse"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const mailApi = {
  containers(caseId: string, fileIds: string[]): Promise<MailContainersResponse> {
    const p = new URLSearchParams();
    for (const f of fileIds) p.append("file_id", f);
    const qs = p.toString();
    return request<MailContainersResponse>("GET", path(caseId, `/mail/containers${qs ? `?${qs}` : ""}`));
  },
  exhibit(caseId: string, fileId: string): Promise<MailExhibit> {
    return request<MailExhibit>("GET", path(caseId, `/mail/exhibits/${encodeURIComponent(fileId)}`));
  },
  html(caseId: string, pointer: MailPointer, sha256: string): Promise<MailHtmlResponse> {
    return request<MailHtmlResponse>("POST", path(caseId, "/mail/html"), { pointer, file_sha256: sha256 });
  },
  bytes(caseId: string, pointer: MailPointer, sha256: string): Promise<Blob> {
    return request<Blob>("POST", path(caseId, "/mail/bytes"), { pointer, file_sha256: sha256 }, true);
  },
};

/** Ancestry as the examiner reads it: record, part path, then archive members by name. */
export function pointerText(p: MailPointer, names: (string | null)[] = []): string {
  const out: string[] = [p.file_id];
  if (p.item != null) out.push(`record ${p.item}`);
  if (p.part) out.push(`part ${p.part}`);
  (p.members ?? []).forEach((m, i) => out.push(names[i] ? `member ${m} (${names[i]})` : `member ${m}`));
  return out.join(" > ");
}
