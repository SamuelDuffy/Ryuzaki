// RP11: the combined timeline (every evidence type in one Timeline), the rows behind a count,
// and where one selected item sits. Metadata only; the routes never return content.
import type { ArtifactKind } from "./artifacts";
import { request, type ModuleQuery } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseMixedTimelineResponse = S["CaseMixedTimelineResponse"];
export type MixedTimelinePayload = S["MixedTimelinePayload"];
export type MixedStatusCounts = S["MixedStatusCounts"];
export type TimelineKindLane = S["TimelineKindLane"];
export type MixedTimelineRecordsPage = S["MixedTimelineRecordsPage"];
export type MixedTimelineLocate = S["MixedTimelineLocate"];

type MixedQuery = ModuleQuery & { kinds?: ArtifactKind[] };

function params(q: MixedQuery, extra: Record<string, string | number | boolean | undefined>): string {
  const p = new URLSearchParams();
  for (const f of q.fileIds ?? []) p.append("file_id", f);
  for (const a of q.accountRefs ?? []) p.append("account_ref", a);
  for (const k of q.kinds ?? []) p.append("kind", k);
  if (q.start) p.set("start", q.start);
  if (q.end) p.set("end", q.end);
  if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
  for (const [k, v] of Object.entries(extra)) if (v !== undefined && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}/timeline/mixed${rest}`;

export const timelineMixedApi = {
  timeline(caseId: string, q: MixedQuery & { granularity?: string }): Promise<CaseMixedTimelineResponse> {
    return request(
      "GET",
      path(
        caseId,
        params(q, {
          tz: q.tz,
          granularity: q.granularity,
          include_assumed: q.includeAssumed || undefined,
        }),
      ),
    );
  },
  /** The rows behind a bucket run (`dated`, half-open UTC bounds) or the undated list. */
  records(
    caseId: string,
    q: MixedQuery & {
      selection: "dated" | "undated";
      limit?: number;
      cursor?: string;
    },
  ): Promise<MixedTimelineRecordsPage> {
    const dated = q.selection === "dated";
    return request(
      "GET",
      path(
        caseId,
        `/records${params(dated ? q : { ...q, start: undefined, end: undefined }, {
          selection: q.selection,
          include_assumed: dated && q.includeAssumed ? true : undefined,
          limit: q.limit,
          cursor: q.cursor,
        })}`,
      ),
    );
  },
  /** Where one item (`x` form: exhibit.revision.locator) sits under the scope. */
  locate(caseId: string, q: MixedQuery & { item: string }): Promise<MixedTimelineLocate> {
    return request("GET", path(caseId, `/locate${params(q, { item: q.item, include_assumed: q.includeAssumed || undefined })}`));
  },
};
