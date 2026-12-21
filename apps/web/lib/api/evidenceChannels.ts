// P07 evidence channels. Case side: which channels each scoped message has (descriptive facts
// from the Timeline's projection and the Thread view's attachments; never a score). Research
// side: Codex's aggregate fusion benchmark, every number as the file states it.
import { request, type ModuleQuery } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseEvidenceChannelsResponse = S["CaseEvidenceChannelsResponse"];
export type EvidenceChannelsPayload = S["EvidenceChannelsPayload"];
export type ChannelItem = S["ChannelItem"];
export type ChannelCoverage = S["ChannelCoverage"];
export type ChannelName = ChannelCoverage["channel"];
export type ChannelState = ChannelItem["states"]["timing"];
export type FusionBenchmark = S["FusionBenchmark"];
export type FusionArm = S["FusionArm"];

export const CHANNELS: ChannelName[] = ["lexical_text", "timing", "reply_structure", "media_attachments"];

export const CHANNEL_NAME: Record<ChannelName, string> = {
  lexical_text: "Lexical text",
  timing: "Timing",
  reply_structure: "Reply structure",
  media_attachments: "Media attachments",
};

export const STATE_TEXT: Record<ChannelState, string> = {
  text_eligible: "eligible text",
  text_excluded: "text excluded",
  time_explicit: "explicit time",
  time_assumed: "assumed time (zoneless, read as UTC)",
  time_unknown: "no usable time",
  reply_resolved: "replies to a message",
  replied_to_only: "replied to only",
  reply_ambiguous: "reply target ambiguous",
  reply_target_missing: "reply target not in the export",
  reply_not_stated: "no reply link stated",
  attachments_linked: "attachments linked",
  attachments_none_linked: "none linked",
  attachments_unsupported_by_reader: "reader states no attachments",
  attachments_context_unreadable: "exhibit context unreadable",
};

export type ChannelFilter = { channel: ChannelName; mode: "available" | "missing" };

export const evidenceChannelsApi = {
  read(caseId: string, q: ModuleQuery & { filter?: ChannelFilter | null; offset?: number; limit?: number }): Promise<CaseEvidenceChannelsResponse> {
    const p = new URLSearchParams();
    for (const f of q.fileIds ?? []) p.append("file_id", f);
    for (const a of q.accountRefs ?? []) p.append("account_ref", a);
    if (q.start) p.set("start", q.start);
    if (q.end) p.set("end", q.end);
    if (q.filter) {
      p.set("channel", q.filter.channel);
      p.set("filter", q.filter.mode);
    }
    if (q.offset) p.set("offset", String(q.offset));
    p.set("limit", String(q.limit ?? 50));
    if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/evidence-channels?${p.toString()}`);
  },
  benchmark(): Promise<FusionBenchmark> {
    return request("GET", "/v1/research/fusion-benchmark");
  },
};
