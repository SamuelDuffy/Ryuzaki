"use client";

// BT02 (experimental): the frame correspondence between a declared transcode and its original,
// by presentation time as written (both mappings kept: each row has both frames and PTS).
import type {
  Correspondence,
  Disagreement,
  FrameMatch,
} from "@/lib/api/videoTiming";
import {
  DISAGREE,
  MATCH,
  decimal,
  reasonText as reasons,
} from "@/lib/videoTiming";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";

const SECONDS: ReadonlySet<Disagreement["kind"]> = new Set([
  "start_differs",
  "presented_duration_differs",
]);

/** A count, or the two sides (seconds written as decimals of the exact values). */
function disagreementValue(d: Disagreement): string {
  if (d.count != null) return String(d.count);
  const side = (v: string | null | undefined) =>
    SECONDS.has(d.kind) ? decimal(v) : (v ?? "–");
  return `${side(d.original)} / ${side(d.transcode)}`;
}

export function CorrespondenceView({
  corr,
  onLocate,
}: {
  corr: Correspondence;
  onLocate: (mt: FrameMatch) => void;
}) {
  if (corr.status === "withheld")
    return (
      <p
        className={m.muted}
        data-state="withheld"
        data-testid="correspondence-withheld"
      >
        Correspondence withheld: {reasons(corr.reasons)}.
      </p>
    );
  return (
    <>
      <dl className={e.meta}>
        <dt>Original</dt>
        <dd>
          {corr.original_file_id} stream {corr.original_stream_index},{" "}
          {corr.original_time_base}
        </dd>
        <dt>This exhibit</dt>
        <dd>
          stream {corr.transcode_stream_index}, {corr.transcode_time_base}
        </dd>
        <dt>Same instant</dt>
        <dd>{corr.n_exact} frames</dd>
        <dt>Same coded bytes</dt>
        <dd>{corr.n_same_coded_bytes} frames</dd>
      </dl>
      {corr.disagreements.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Disagreements">
            <thead>
              <tr>
                <th scope="col">Disagreement</th>
                <th scope="col">Original / this</th>
              </tr>
            </thead>
            <tbody>
              {corr.disagreements.map((d) => (
                <tr key={d.kind} data-kind={d.kind}>
                  <td>{DISAGREE[d.kind]}</td>
                  <td>{disagreementValue(d)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {corr.dropped_original_display_indexes.length > 0 && (
        <p className={m.small}>
          Original frames not shown:{" "}
          {corr.dropped_original_display_indexes.join(", ")}
        </p>
      )}
      <div className={m.tableWrap}>
        <table
          className={m.table}
          aria-label="Frame correspondence"
          data-testid="frame-correspondence"
        >
          <thead>
            <tr>
              <th scope="col">This frame</th>
              <th scope="col">Original</th>
              <th scope="col">Match</th>
              <th scope="col">
                <span className={m.small}>Original</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {corr.matches.map((mt) => (
              <tr
                key={mt.transcode_display_index}
                data-transcode={mt.transcode_display_index}
                data-original={mt.original_display_index ?? ""}
                data-kind={mt.kind}
              >
                <th scope="row">
                  {mt.transcode_display_index}
                  <span className={e.sub}>PTS {mt.transcode_pts}</span>
                </th>
                <td>
                  {mt.original_display_index ?? "–"}
                  {mt.original_pts != null && (
                    <span className={e.sub}>PTS {mt.original_pts}</span>
                  )}
                </td>
                <td>
                  {MATCH[mt.kind]}
                  {mt.kind === "within_frame" && (
                    <span className={e.sub}>
                      +{decimal(mt.offset_seconds)} s
                    </span>
                  )}
                  {mt.shares_original && (
                    <span className={e.sub}>shared with another frame</span>
                  )}
                  {mt.same_coded_bytes === true && (
                    <span className={e.sub}>same coded bytes</span>
                  )}
                </td>
                <td>
                  {mt.original_pts != null ? (
                    <button
                      type="button"
                      className={a.pivot}
                      onClick={() => onLocate(mt)}
                      aria-label={`Locate original frame ${mt.original_display_index}`}
                    >
                      Locate
                    </button>
                  ) : (
                    "–"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {corr.matches_truncated && (
        <p className={m.small}>
          Only the first {corr.matches.length} frames are listed.
        </p>
      )}
    </>
  );
}
