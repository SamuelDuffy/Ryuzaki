"use client";

// BT03: a WAV exhibit's format facts (read from its own chunks; metadata only) and playback of
// the original bytes. "Load original" opens an FF03 playback stream (recorded as viewed before
// it exists); the browser reads the exhibit's own bytes by bounded ranges and decodes the PCM
// itself, so a long recording seeks without being read whole. Nothing is re-encoded. The stream
// is closed when this selection goes.
import { useEffect, useRef, useState, type RefObject } from "react";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { playbackApi, type PlaybackStream } from "@/lib/api/playback";
import { audioApi, type AudioFormat } from "@/lib/api/audio";
import { errorText } from "@/lib/api/client";
import { AvailabilityState, Button, Facts } from "@/components/ui";
import s from "./AudioOriginal.module.css";

const REASON: Record<string, string> = {
  codec_not_decoded: "Its codec is not decoded here, so no range or overview is available.",
  block_align_mismatch: "Its frame size does not match its channels and bit depth.",
  too_many_channels: "It has more channels than the overview shows (8).",
  no_frames: "It holds no audio frames.",
};
const NOTE: Record<string, string> = {
  data_truncated: "The data chunk declares more bytes than the file holds; the frames present are read.",
  partial_frame_ignored: "Trailing bytes short of a whole frame are not read.",
  valid_bits_below_container: "Fewer valid bits than the container's sample width.",
};

export function seconds(fraction: string | null | undefined): string {
  if (!fraction) return "not read";
  const [n, d] = fraction.split("/").map(BigInt) as [bigint, bigint];
  const us = (n * 1_000_000n + d / 2n) / d;
  const t = us.toString().padStart(7, "0");
  return `${t.slice(0, -6)}.${t.slice(-6)} s (exact ${fraction})`;
}

export function formatFacts(f: AudioFormat): [string, React.ReactNode][] {
  return [
    ["Codec", `${f.codec} (format 0x${f.format_tag.toString(16).padStart(4, "0")}${f.subformat_tag != null ? `, sub-format 0x${f.subformat_tag.toString(16).padStart(4, "0")}` : ""})`],
    ["Sample rate", `${f.sample_rate.toLocaleString("en-GB")} Hz`],
    ["Channels", f.channels],
    ["Bit depth", `${f.bits_per_sample} bit${f.valid_bits ? ` (${f.valid_bits} valid)` : ""}`],
    ["Frames", f.n_frames?.toLocaleString("en-GB") ?? "not read"],
    ["Duration", seconds(f.duration_seconds)],
    ["Data", `${f.data_bytes.toLocaleString("en-GB")} bytes at offset ${f.data_offset}`],
    ["Chunks", f.chunks.map((c) => c.chunk_id).join(", ")],
  ];
}

export function useFormat(caseId: string, fileId: string) {
  const [fmt, setFmt] = useState<AudioFormat | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    audioApi
      .format(caseId, fileId)
      .then((r) => live && setFmt(r.result.payload.format))
      .catch((e: unknown) => live && setError(errorText(e, "The recording's format could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, fileId]);
  return { fmt, error };
}

export function FormatNotes({ fmt }: { fmt: AudioFormat }) {
  return (
    <>
      {fmt.waveform === "unavailable" && (
        <AvailabilityState kind="unavailable" title="No waveform for this recording." inline data-state="waveform-unavailable">
          {fmt.reasons.map((r) => REASON[r] ?? r).join(" ")}
        </AvailabilityState>
      )}
      {fmt.notes.length > 0 && (
        <ul className={s.notes} aria-label="Format notes">
          {fmt.notes.map((n) => (
            <li key={n}>{NOTE[n] ?? n}</li>
          ))}
        </ul>
      )}
    </>
  );
}

/** Playback of the original bytes. `player` lets a caller seek and stop it (range playback). */
export function OriginalPlayer({ caseId, row, player, onTime }: { caseId: string; row: ArtifactRow; player?: RefObject<HTMLAudioElement | null>; onTime?: (t: number) => void }) {
  const own = useRef<HTMLAudioElement | null>(null);
  const ref = player ?? own;
  const [stream, setStream] = useState<PlaybackStream | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => () => {
    if (stream) void playbackApi.close(stream).catch(() => undefined);
  }, [stream]);
  const url = stream ? playbackApi.url(stream) : null;
  const load = async () => {
    setBusy(true);
    setError("");
    try {
      setStream(await playbackApi.open(caseId, row.ref));
    } catch (e) {
      setError(errorText(e, "The original could not be read."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className={s.player} data-testid="audio-player">
      {url ? (
        <audio ref={ref} controls src={url} preload="metadata" aria-label={`Original recording ${row.ref.file_id}`} onTimeUpdate={(e) => onTime?.(e.currentTarget.currentTime)} />
      ) : (
        <Button small icon="external" onClick={() => void load()} disabled={busy} data-testid="audio-load">
          {busy ? "Loading original" : "Load original for playback"}
        </Button>
      )}
      <p className={s.hint}>The exhibit&apos;s own bytes, recorded as viewed; your browser decodes them, nothing is re-encoded.</p>
      {error && <p role="alert" className={s.error}>{error}</p>}
    </div>
  );
}

/** The inspector's content for an audio row: format facts and playback. */
export function AudioOriginal({ caseId, row }: { caseId: string; row: ArtifactRow }) {
  const { fmt, error } = useFormat(caseId, row.ref.file_id);
  return (
    <div className={s.root} data-testid="audio-original">
      {error && <p role="alert" className={s.error}>{error}</p>}
      {fmt && <Facts items={formatFacts(fmt)} />}
      {fmt && <FormatNotes fmt={fmt} />}
      <OriginalPlayer caseId={caseId} row={row} />
    </div>
  );
}
