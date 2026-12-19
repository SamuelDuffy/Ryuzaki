// RP06: context views. The selected message's thread (POST /context/thread, refs in the body)
// and the exhibit-scoped contacts and explicit calls (GET /context/contacts). Metadata only:
// no message text, and nothing is merged across exhibits.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseThreadResponse = S["CaseThreadResponse"];
export type ThreadPayload = S["ThreadPayload"];
export type ThreadItem = S["ThreadItem"];
export type AttachmentEntry = S["AttachmentEntry"];
export type CaseContactsResponse = S["CaseContactsResponse"];
export type ContactRecord = S["ContactRecord"];
export type CallRecord = S["CallRecord"];
export type MessageRef = S["MessageRef"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const contextApi = {
  thread(caseId: string, ref: MessageRef, snapshotId: string): Promise<CaseThreadResponse> {
    return request<CaseThreadResponse>("POST", path(caseId, "/context/thread"), { ref, snapshot_id: snapshotId });
  },
  contacts(caseId: string, q: { fileIds?: string[]; snapshotId?: string }): Promise<CaseContactsResponse> {
    const p = new URLSearchParams();
    for (const f of q.fileIds ?? []) p.append("file_id", f);
    if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
    const qs = p.toString();
    return request<CaseContactsResponse>("GET", path(caseId, `/context/contacts${qs ? `?${qs}` : ""}`));
  },
};
