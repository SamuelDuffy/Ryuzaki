// BT01 / RP11: what Analysis > Clock reconciliation hands the Timeline's experimental lane of
// reconciled device times. The Clocks module publishes its lane under its chosen policy (this
// visit's fit, or the saved declarations); the Timeline reads it. In memory, per case, for this
// page only: nothing is stored, a reload starts with no lane, as it always did. Intervals are
// drawn beside the counts and never added to them.
import { useSyncExternalStore } from "react";
import type { ClockPlacement, TimelineBucket } from "@/lib/api/types";

/** The fits of one snapshot, from this visit's fit (`visit`) or from saved declarations
 *  (`latest_saved`, the explicit policy). `source` names where each fit came from. */
export type ClockLane = {
  snapshotId: string;
  policy: "visit" | "latest_saved";
  fits: { source: string; referenceFormat: string; placements: ClockPlacement[] }[];
};

const lanes = new Map<string, ClockLane | null>();
const listeners = new Set<() => void>();

export function publishClockLane(caseId: string, lane: ClockLane | null) {
  if (lanes.get(caseId) === lane) return;
  lanes.set(caseId, lane);
  for (const l of listeners) l();
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useClockLane(caseId: string): ClockLane | null {
  return useSyncExternalStore(
    subscribe,
    () => lanes.get(caseId) ?? null,
    () => null,
  );
}

export type Reconciled = {
  key: string;
  source: string;
  item: string;
  fileId: string;
  sourceRow: number;
  lo: number;
  hi: number;
  loText: string;
  hiText: string;
};

const NATIVE_EPOCH_MS = Date.UTC(2000, 0, 1);

/** The placed records of the lane's fits as UTC-axis intervals: each reference clock's written
 *  wall time read as UTC (assumed), exactly as a device-local time is. A counter reference clock
 *  has no calendar basis: its fit is left out (null when every fit has one). */
export function reconciledIntervals(lane: ClockLane | null): Reconciled[] | null {
  if (!lane) return null;
  const fits = lane.fits.filter((f) => f.referenceFormat !== "seconds");
  if (lane.fits.length && !fits.length) return null;
  return fits.flatMap((f) =>
    f.placements.flatMap((x) => {
      const iv = x.interval;
      if (!iv) return [];
      return [
        {
          key: `${f.source}.${x.ref.file_id}.${x.ref.source_row}.${x.role}`,
          source: f.source,
          item: `${x.ref.file_id}.${x.ref.parse_revision}.r${x.ref.record_index}`,
          fileId: x.ref.file_id,
          sourceRow: x.ref.source_row,
          lo: NATIVE_EPOCH_MS + iv.lower_s * 1000,
          hi: NATIVE_EPOCH_MS + iv.upper_s * 1000,
          loText: iv.lower_text,
          hiText: iv.upper_text,
        },
      ];
    }),
  );
}

/** The bucket holding instant `ms`, or -1. */
export const bucketAt = (buckets: TimelineBucket[], ms: number) =>
  buckets.findIndex((b) => Date.parse(b.start_utc) <= ms && ms < Date.parse(b.end_utc));
