"use client";

// FF03: playback of an exhibit's original bytes with native seek. The profile (container,
// streams, codecs, why not offered, declared proxies) is metadata. "Open original for playback"
// opens an audited stream (recorded as viewed first); the browser's own player reads it by
// bounded byte ranges and is sent to the cited instant. A declared proxy plays only when the
// examiner asks for it, beside the documented mapping from the cited original frame.
import { useCallback, useEffect, useRef, useState } from "react";
import type { ArtifactRef, ArtifactRow } from "@/lib/api/artifacts";
import { errorText } from "@/lib/api/client";
import { playbackApi, reasonText, type PlaybackProfile, type PlaybackReads, type PlaybackStream } from "@/lib/api/playback";
import { decimal } from "@/lib/videoTiming";
import { AvailabilityState, Button, Facts } from "@/components/ui";
import s from "./MediaPlayer.module.css";

const MEDIA_ERROR: Record<number, string> = {
  1: "playback was aborted",
  2: "a network error stopped the read",
  3: "your browser could not decode the stream",
  4: "your browser does not support this file",
};
const RATES = [0.25, 0.5, 1, 2];

export function bytes(v: number): string {
  if (v < 1024) return `${v} B`;
  return v < 1048576 ? `${(v / 1024).toFixed(1)} KB` : `${(v / 1048576).toFixed(1)} MB`;
}
const secs = (exact: string | null | undefined) => (exact ? `${decimal(exact)} s` : "–");

/** The cited ref for an `x` key of this row: a video frame `v<stream>.<pts>` (time base from
 *  the profile), else the whole exhibit. */
export function citedRef(row: ArtifactRow, x: string | undefined, profile: PlaybackProfile | null): ArtifactRef {
  const m = x?.match(/\.v(\d+)\.(-?\d+)$/);
  if (!m || !profile || !x?.startsWith(`${row.ref.file_id}.${row.ref.parse_revision}.`)) return row.ref;
  const stream = profile.streams.find((v) => v.stream_index === Number(m[1]));
  const [num, den] = (stream?.time_base ?? "").split("/").map(Number);
  if (!num || !den) return row.ref;
  return { ...row.ref, locator: { kind: "video_frame", stream_index: Number(m[1]), pts: Number(m[2]), time_base_num: num, time_base_den: den } };
}

export function useProfile(caseId: string, fileId: string) {
  const [profile, setProfile] = useState<PlaybackProfile | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setProfile(null);
    playbackApi
      .profile(caseId, fileId)
      .then((p) => live && setProfile(p))
      .catch((e: unknown) => live && setError(errorText(e, "The playback profile could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, fileId]);
  return { profile, error };
}

function ProfileFacts({ p }: { p: PlaybackProfile }) {
  return (
    <Facts
      items={[
        ["Container", p.container ? `${p.container.toUpperCase()} (${p.media_type})` : "not read as media"],
        ["Streams", p.streams.length ? p.streams.map((v) => `${v.stream_index}: ${v.kind} ${v.codec ?? "?"}${v.codec_name ? ` (${v.codec_name})` : " (not in the playback set)"}`).join("; ") : "–"],
        ["Duration", p.duration_seconds ? `${secs(p.duration_seconds)} (exact ${p.duration_seconds})` : "not read"],
        ["Bytes", p.n_bytes.toLocaleString("en-GB")],
        ...(p.transcode_of ? [["Declared transcode of", p.transcode_of] as [string, string]] : []),
        ...(p.proxies.length ? [["Declared proxies", p.proxies.map((x) => `${x.file_id} (${x.playable ? "playable" : "not playable"})`).join(", ")] as [string, string]] : []),
      ]}
    />
  );
}

/** A video exhibit's player. `x` is the selection key: a frame key cites that frame. */
export function MediaPlayer({ caseId, row, x }: { caseId: string; row: ArtifactRow; x?: string }) {
  const { profile, error: profileError } = useProfile(caseId, row.ref.file_id);
  const ref = citedRef(row, x, profile);
  const el = useRef<HTMLVideoElement | null>(null);
  const [stream, setStream] = useState<PlaybackStream | null>(null);
  const [reads, setReads] = useState<PlaybackReads | null>(null);
  const [pos, setPos] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [mediaError, setMediaError] = useState("");
  const [goTo, setGoTo] = useState("");

  useEffect(
    () => () => {
      if (stream) void playbackApi.close(stream).catch(() => undefined);
    },
    [stream],
  );
  const refreshReads = useCallback(() => {
    if (stream) void playbackApi.reads(stream).then(setReads).catch(() => undefined);
  }, [stream]);

  const open = async (proxy: boolean) => {
    setBusy(true);
    setError("");
    setMediaError("");
    try {
      setStream(await playbackApi.open(caseId, ref, proxy));
    } catch (e) {
      setError(errorText(e, "Playback could not be opened."));
    } finally {
      setBusy(false);
    }
  };
  const seek = (t: number) => {
    const v = el.current;
    if (!v) return;
    v.currentTime = Math.max(0, Number.isFinite(v.duration) ? Math.min(t, v.duration) : t);
  };
  const toCited = () => stream && seek(Number(stream.seek_seconds));

  if (profileError) return <p role="alert" className={s.error}>{profileError}</p>;
  if (!profile) return <p className={s.muted}>Reading the playback profile…</p>;
  const proxy = profile.proxies.find((x) => x.playable);
  const framed = ref.locator.kind === "video_frame" ? ref.locator : null;

  return (
    <div className={s.root} data-testid="media-player" data-file={row.ref.file_id}>
      <ProfileFacts p={profile} />
      {!profile.playable && (
        <AvailabilityState kind="unavailable" title="Not offered for playback." inline data-testid="media-not-playable">
          {profile.reasons.map(reasonText).join(" ")}
        </AvailabilityState>
      )}
      {framed && (
        <p className={s.muted} data-testid="media-cited-ref">
          Cited: {ref.file_id} stream {framed.stream_index}, PTS {framed.pts} at {framed.time_base_num}/{framed.time_base_den}.
        </p>
      )}
      {!stream && (
        <div className={s.row}>
          {profile.playable && (
            <Button small icon="external" onClick={() => void open(false)} disabled={busy} data-testid="media-open">
              {busy ? "Opening" : "Open original for playback"}
            </Button>
          )}
          {!profile.playable && proxy && (
            <Button small onClick={() => void open(true)} disabled={busy} data-testid="media-open-proxy">
              {`Play declared proxy ${proxy.file_id}`}
            </Button>
          )}
        </div>
      )}
      {error && <p role="alert" className={s.error}>{error}</p>}
      {stream && (
        <>
          <video
              ref={el}
              className={s.video}
              controls
              preload="metadata"
              src={playbackApi.url(stream)}
              aria-label={`${stream.source_role === "proxy" ? "Proxy" : "Original"} ${stream.source_file_id}`}
              onLoadedMetadata={() => {
                if (stream.cited.locator_kind !== "whole") toCited();
                refreshReads();
              }}
              onTimeUpdate={(e) => setPos(e.currentTarget.currentTime)}
              onSeeked={(e) => {
                setPos(e.currentTarget.currentTime);
                refreshReads();
              }}
              onPause={refreshReads}
              onError={(e) => setMediaError(MEDIA_ERROR[e.currentTarget.error?.code ?? 0] ?? "the player stopped")}
              data-testid="media-video"
            />
          {mediaError && (
            <AvailabilityState kind="unavailable" title="The browser could not play it." inline data-testid="media-error">
              {`Your browser reports that ${mediaError}. The exhibit is unchanged; its profile is above.`}
            </AvailabilityState>
          )}
          <div className={s.row} role="group" aria-label="Media controls">
            <Button small onClick={toCited} data-testid="media-seek-cited">Seek to cited instant</Button>
            <Button small onClick={() => seek((el.current?.currentTime ?? 0) - 10)}>Back 10 s</Button>
            <Button small onClick={() => seek((el.current?.currentTime ?? 0) + 10)}>Forward 10 s</Button>
            <form
              className={s.goto}
              onSubmit={(e) => {
                e.preventDefault();
                const t = Number(goTo);
                if (Number.isFinite(t) && t >= 0) seek(t);
              }}
            >
              <label htmlFor="media-goto">Go to (s)</label>
              <input id="media-goto" inputMode="decimal" value={goTo} onChange={(e) => setGoTo(e.target.value)} data-testid="media-goto" />
              <Button small type="submit">Go</Button>
            </form>
            <label className={s.rate}>
              Rate
              <select defaultValue="1" onChange={(e) => el.current && (el.current.playbackRate = Number(e.target.value))} data-testid="media-rate">
                {RATES.map((r) => (
                  <option key={r} value={r}>{`${r}×`}</option>
                ))}
              </select>
            </label>
          </div>
          <Facts
            items={[
              ["Playing", stream.source_role === "proxy" ? `Proxy ${stream.source_file_id} (declared transcode of ${row.ref.file_id}; the original is unchanged)` : `Original ${stream.source_file_id}, its own bytes`],
              [
                "Cited instant",
                <span key="c" data-testid="media-cited">
                  {stream.cited.locator_kind === "whole"
                    ? "Whole exhibit (start)"
                    : `${secs(stream.cited.seconds)} (exact ${stream.cited.seconds}${stream.cited.end_seconds ? `, until ${stream.cited.end_seconds}` : ""})`}
                </span>,
              ],
              ["Sent to", `${stream.seek_seconds} s (inside the cited frame)`],
              [
                "Position",
                <span key="p" data-testid="media-position">{`${pos.toFixed(6)} s (browser clock, approximate)`}</span>,
              ],
              [
                "Range reads",
                <span key="r" data-testid="media-reads">
                  {reads
                    ? `${reads.n_requests} ranges, ${bytes(reads.distinct_bytes)} of ${bytes(reads.n_bytes)} read; largest ${bytes(reads.largest_read)} (limit ${bytes(reads.range_max)}); whole-file reads ${reads.whole_file_reads}`
                    : "none yet"}
                </span>,
              ],
            ]}
          />
          {stream.mapping && (
            <section aria-labelledby="media-mapping-h" className={s.mapping} data-testid="media-mapping">
              <h4 id="media-mapping-h">Proxy time mapping</h4>
              <Facts
                items={[
                  ["Original frame", `${stream.mapping.original_file_id} stream ${stream.mapping.original_stream_index}, PTS ${stream.mapping.original_pts} at ${stream.mapping.original_time_base}, ${secs(stream.mapping.original_seconds)}`],
                  ["Proxy frame", `${stream.mapping.proxy_file_id} stream ${stream.mapping.proxy_stream_index}, PTS ${stream.mapping.proxy_pts} at ${stream.mapping.proxy_time_base}, ${secs(stream.mapping.proxy_seconds)}`],
                  ["Match", stream.mapping.match === "exact" ? "Exact: the proxy frame starts at the same instant" : `Within a frame: the proxy frame started ${secs(stream.mapping.offset_seconds)} earlier`],
                  ["Whole-file differences", stream.mapping.disagreements.length ? stream.mapping.disagreements.map((d) => d.replaceAll("_", " ")).join(", ") : "none"],
                  ["Rule", stream.mapping.rule],
                ]}
              />
            </section>
          )}
        </>
      )}
      <p className={s.hint}>Your browser decodes the exhibit&apos;s bytes; Ryuzaki decodes and re-encodes nothing. Opening is recorded in the case history.</p>
    </div>
  );
}
