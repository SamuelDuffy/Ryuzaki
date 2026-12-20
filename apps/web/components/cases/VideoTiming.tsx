"use client";

// BT02 (experimental): "Timing map" in the detail of a video exhibit. Read from the MP4
// container's tables (no frame decoded, no playback): per stream the time base and each frame's
// presentation time in native units and exact seconds, gaps, and, when the examiner declared
// this exhibit a transcode of another, the frame correspondence with that original. "Locate"
// drills down to a frame locator (stream, PTS, time base) checked against the exhibit as it was
// added. Interval findings are withheld, with the reason, when a timing map is not available.
import { useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import type { ArtifactRef, ArtifactRow } from "@/lib/api/artifacts";
import {
  videoTimingApi,
  type CaseVideoTiming,
  type FrameMatch,
  type StreamTiming,
  type TimingFrame,
} from "@/lib/api/videoTiming";
import {
  STATUS,
  decimal,
  frameRateText,
  orderText,
  originalFrameRef,
  ownFrameRef,
  reasonText as reasons,
  trackKind,
} from "@/lib/videoTiming";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import c from "./parserCompare.module.css";
import { CorrespondenceView } from "./VideoCorrespondence";
import t from "./tools.module.css";
import { ExperimentalNotice } from "@/components/ui";
import { toolById } from "@/components/case/media/tools";

const FIRST_ROWS = 60;

type Locate = { ref: ArtifactRef; seconds: string | null; label: string };
type State =
  | { status: "loading" }
  | { status: "shown"; data: CaseVideoTiming }
  | { status: "failed"; message: string };
type Check =
  | { status: "checking" }
  | { status: "ok" }
  | { status: "failed"; message: string };

function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "source_unavailable")
      return "This exhibit can’t be read as it was added.";
    if (err.code === "not_video_exhibit")
      return "This exhibit is not read as an MP4 video.";
  }
  return errorText(err, "The timing map could not be read.");
}

function FrameLocator({
  caseId,
  at,
  onClose,
}: {
  caseId: string;
  at: Locate;
  onClose: () => void;
}) {
  const [check, setCheck] = useState<Check>({ status: "checking" });
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.scrollIntoView({ block: "nearest" });
  }, [at]);
  useEffect(() => {
    let live = true;
    setCheck({ status: "checking" });
    videoTimingApi
      .resolve(caseId, at.ref)
      .then(() => live && setCheck({ status: "ok" }))
      .catch(
        (err) =>
          live &&
          setCheck({
            status: "failed",
            message:
              err instanceof ApiError
                ? (err.code ?? "failed").replaceAll("_", " ")
                : errorText(err, "not checked"),
          }),
      );
    return () => {
      live = false;
    };
  }, [caseId, at]);
  const l = at.ref.locator;
  if (l.kind !== "video_frame") return null;
  return (
    <div
      ref={box}
      className={c.section}
      data-testid="frame-locator"
      role="region"
      aria-label="Frame locator"
    >
      <div className={m.head}>
        <h4 className={c.sub}>Frame locator · {at.label}</h4>
        <div className={m.headTools}>
          <button type="button" className={a.pivot} onClick={onClose}>
            Close
          </button>
        </div>
      </div>
      <dl className={e.meta}>
        <dt>Exhibit</dt>
        <dd data-field="exhibit">{at.ref.file_id}</dd>
        <dt>Stream</dt>
        <dd data-field="stream">{l.stream_index}</dd>
        <dt>PTS</dt>
        <dd data-field="pts">{l.pts}</dd>
        <dt>Time base</dt>
        <dd data-field="time-base">
          {l.time_base_num}/{l.time_base_den}
        </dd>
        <dt>Seconds</dt>
        <dd>
          {decimal(at.seconds)}{" "}
          <span className={m.small}>exact {at.seconds}</span>
        </dd>
        <dt>Locator</dt>
        <dd className={a.mono} data-field="key">
          v{l.stream_index}.{l.pts}
        </dd>
        <dt>Check</dt>
        <dd role="status" data-check={check.status}>
          {check.status === "checking" &&
            "Checking against the exhibit as it was added…"}
          {check.status === "ok" &&
            "Resolves to this frame of the exhibit as it was added."}
          {check.status === "failed" && `Does not resolve (${check.message}).`}
        </dd>
      </dl>
    </div>
  );
}

function StreamsTable({ streams }: { streams: StreamTiming[] }) {
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Streams">
        <thead>
          <tr>
            <th scope="col">Stream</th>
            <th scope="col">Time base</th>
            <th scope="col">Timing map</th>
          </tr>
        </thead>
        <tbody>
          {streams.map((s) => (
            <tr
              key={s.stream_index}
              data-stream={s.stream_index}
              data-status={s.status}
            >
              <th scope="row">
                {s.stream_index}
                <span className={e.sub}>
                  {trackKind(s.handler)}
                  {s.codec ? ` · ${s.codec}` : ""}
                </span>
              </th>
              <td>
                {s.time_base_den
                  ? `${s.time_base_num}/${s.time_base_den}`
                  : "–"}
                <span className={e.sub}>{s.n_samples} samples</span>
              </td>
              <td>
                {STATUS[s.status]}
                {s.reasons.length > 0 && (
                  <span className={e.sub}>{reasons(s.reasons)}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Gaps({ s }: { s: StreamTiming }) {
  if (s.gaps == null)
    return (
      <p className={m.muted} data-state="withheld" data-testid="gaps-withheld">
        Gaps and intervals withheld: this stream’s timing map is{" "}
        {STATUS[s.status].toLowerCase()} ({reasons(s.reasons)}).
      </p>
    );
  if (s.gaps.length === 0)
    return <p className={m.muted}>No gaps or long intervals.</p>;
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Gaps and long intervals">
        <thead>
          <tr>
            <th scope="col">After frame</th>
            <th scope="col">PTS</th>
            <th scope="col">Length (s)</th>
          </tr>
        </thead>
        <tbody>
          {s.gaps.map((g, i) => (
            <tr key={i} data-kind={g.kind}>
              <td>
                {g.after_display_index ?? "start"}
                <span className={e.sub}>
                  {g.kind === "empty_edit" ? "empty edit" : "long interval"}
                </span>
              </td>
              <td>
                {g.start_pts}–{g.end_pts}
              </td>
              <td>
                {decimal(g.seconds)}
                <span className={e.sub}>exact {g.seconds}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FramesTable({
  s,
  onLocate,
}: {
  s: StreamTiming;
  onLocate: ((f: TimingFrame) => void) | null;
}) {
  const [all, setAll] = useState(false);
  const rows = all ? s.frames : s.frames.slice(0, FIRST_ROWS);
  return (
    <>
      <div className={m.tableWrap}>
        <table
          className={m.table}
          aria-label={`Frames of stream ${s.stream_index}`}
          data-testid="timing-frames"
        >
          <thead>
            <tr>
              <th scope="col">Frame</th>
              <th scope="col">PTS · seconds</th>
              <th scope="col" aria-label="Locator" />
            </tr>
          </thead>
          <tbody>
            {rows.map((f) => (
              <tr
                key={f.decode_index}
                data-display={f.display_index ?? ""}
                data-decode={f.decode_index}
              >
                <th scope="row">
                  {f.display_index ?? "not shown"}
                  <span className={e.sub}>
                    decode {f.decode_index}
                    {f.sync ? " · sync" : ""}
                  </span>
                </th>
                <td>
                  <span data-field="pts">{f.pts ?? "–"}</span>
                  {f.seconds_text && (
                    <span className={e.sub}>
                      {f.seconds_text} s · shown {f.duration ?? "–"}
                      {f.clipped ? " · clipped by an edit" : ""}
                    </span>
                  )}
                </td>
                <td>
                  {onLocate && f.pts != null ? (
                    <button
                      type="button"
                      className={a.pivot}
                      onClick={() => onLocate(f)}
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
      {s.frames.length > FIRST_ROWS && (
        <button type="button" className={a.pivot} onClick={() => setAll(!all)}>
          {all
            ? `Show the first ${FIRST_ROWS}`
            : `Show all ${s.frames.length} frames`}
        </button>
      )}
      {s.frames_truncated && (
        <p className={m.small}>
          Only the first {s.frames.length} of {s.n_samples} samples are listed.
        </p>
      )}
    </>
  );
}

function StreamDetail({
  s,
  onLocate,
}: {
  s: StreamTiming;
  onLocate: ((f: TimingFrame) => void) | null;
}) {
  return (
    <>
      <dl className={e.meta}>
        <dt>Presented</dt>
        <dd>
          {s.n_presented ?? "–"} of {s.n_samples} coded samples
        </dd>
        <dt>Frame rate</dt>
        <dd>{frameRateText(s)}</dd>
        <dt>Order</dt>
        <dd>{orderText(s)}</dd>
        <dt>Duration</dt>
        <dd>
          {s.presented_seconds ? `${decimal(s.presented_seconds)} s` : "–"}
        </dd>
        <dt>Edit list</dt>
        <dd>
          {s.edit_list.length
            ? `${s.edit_list.length} ${s.edit_list.length === 1 ? "entry" : "entries"}`
            : "none"}
        </dd>
        <dt>Sync samples</dt>
        <dd>{s.n_sync == null ? "every sample (no sync table)" : s.n_sync}</dd>
      </dl>
      <h4 className={c.sub}>Gaps</h4>
      <Gaps s={s} />
      <h4 className={c.sub}>Frames, in display order</h4>
      {s.status !== "available" && (
        <p className={m.small} data-state="no-locators">
          No frame locator is offered: the map is{" "}
          {STATUS[s.status].toLowerCase()}.
        </p>
      )}
      <FramesTable s={s} onLocate={onLocate} />
    </>
  );
}

export function VideoTiming({
  caseId,
  row,
  notice = true,
}: {
  caseId: string;
  row: ArtifactRow;
  /** False where the host already shows the tool's EXPERIMENTAL notice (Multimedia examination). */
  notice?: boolean;
}) {
  const fileId = row.ref.file_id;
  const [state, setState] = useState<State>({ status: "loading" });
  const [streamIndex, setStreamIndex] = useState<number | null>(null);
  const [at, setAt] = useState<Locate | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    videoTimingApi
      .run(caseId, fileId)
      .then((data) => live.current && setState({ status: "shown", data }))
      .catch(
        (err) =>
          live.current && setState({ status: "failed", message: failure(err) }),
      );
    return () => {
      live.current = false;
    };
  }, [caseId, fileId]);

  const p = state.status === "shown" ? state.data.result.payload : null;
  const video = p?.streams.filter((s) => s.handler === "vide") ?? [];
  const s =
    video.find((x) => x.stream_index === streamIndex) ?? video[0] ?? null;
  const corr = p?.correspondence ?? null;
  const locateOwn =
    s?.status === "available"
      ? (f: TimingFrame) => {
          if (f.pts != null)
            setAt({
              ref: ownFrameRef(caseId, row.ref, s, f.pts),
              seconds: f.seconds ?? null,
              label: `${fileId} frame ${f.display_index}`,
            });
        }
      : null;
  const locateOriginal = (mt: FrameMatch) => {
    const ref = corr ? originalFrameRef(caseId, corr, mt) : null;
    if (corr && ref)
      setAt({
        ref,
        seconds: mt.original_seconds ?? null,
        label: `${corr.original_file_id} frame ${mt.original_display_index}`,
      });
  };

  return (
    <section className={t.tool} aria-label="Timing map" data-testid="video-timing">
      <h4 className={t.title}>Timing map</h4>
      {notice && <ExperimentalNotice gate={toolById("video").gate ?? ""} />}
      {state.status === "loading" && (
        <p className={m.muted}>Reading the container’s timing tables…</p>
      )}
      {state.status === "failed" && (
        <p className={e.warn} role="alert">
          {state.message}
        </p>
      )}
      {p && (
        <>
          <p className={m.small} data-testid="timing-notice">
            {p.notice}
          </p>
          <StreamsTable streams={p.streams} />
          {video.length > 1 && (
            <label className={m.small}>
              Video stream{" "}
              <select
                value={s?.stream_index ?? ""}
                onChange={(ev) => setStreamIndex(Number(ev.target.value))}
                aria-label="Video stream"
              >
                {video.map((v) => (
                  <option key={v.stream_index} value={v.stream_index}>
                    {v.stream_index}
                  </option>
                ))}
              </select>
            </label>
          )}
          {s && <StreamDetail s={s} onLocate={locateOwn} />}
          {p.linked_transcodes.length > 0 && (
            <p className={m.small} data-testid="linked-transcodes">
              Declared transcodes of this exhibit:{" "}
              {p.linked_transcodes.join(", ")}. Open one to see its frame
              correspondence.
            </p>
          )}
          {corr && (
            <div
              className={c.section}
              data-testid="transcode-correspondence"
              aria-label="Transcode correspondence"
            >
              <h4 className={c.sub}>Transcode correspondence</h4>
              <p className={m.small}>
                Declared by the examiner: this exhibit is a transcode of{" "}
                {corr.original_file_id}. Frames are matched by presentation time
                as written; nothing is aligned or shifted.
              </p>
              <CorrespondenceView corr={corr} onLocate={locateOriginal} />
            </div>
          )}
          {at && (
            <FrameLocator caseId={caseId} at={at} onClose={() => setAt(null)} />
          )}
        </>
      )}
    </section>
  );
}
