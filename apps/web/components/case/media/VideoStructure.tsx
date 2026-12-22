"use client";

// Wave 7 gap 4 (experimental, extends BT02): the structure of the selected MP4 exhibit in
// Analysis > Multimedia examination > Video timing. Read from the container's boxes and the coded
// samples' framing; no frame is decoded. Sections: the original bytes (hash-checked, saved
// through the audited content route), the container facts, the tracks, codec and framing
// warnings, timestamp discontinuities (each at exact frame, PTS and byte positions, with its
// alternate explanations, a frame-locator check and a link into the Timeline) and the box
// layout. Nothing here says whether the file was edited or is authentic.
import { useEffect, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactParam, artifactsApi, type ArtifactRef, type ArtifactRow } from "@/lib/api/artifacts";
import { videoStructureApi, type BoxFact, type CaseVideoStructure, type DiscontinuityCandidate, type StructureWarning, type TrackStructure } from "@/lib/api/videoStructure";
import { videoTimingApi } from "@/lib/api/videoTiming";
import { caseHash } from "@/lib/caseScope";
import { decimal, trackKind } from "@/lib/videoTiming";
import { EXPLANATION, KIND, KIND_HELP, LEVEL, WARNING, WITHHELD, failureText, frameParam, frameText } from "@/lib/videoStructure";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { Button, ButtonLink, DataTable, Facts, HelpTip, Panel, type Column } from "@/components/ui";
import { LoadState, Note, saveBlob, examClass as x } from "../examine/ExamParts";

type Check = { status: "checking" } | { status: "ok" } | { status: "failed"; message: string };

function frameRef(caseId: string, base: ArtifactRef, c: DiscontinuityCandidate): ArtifactRef | null {
  const f = c.after ?? c.before;
  if (!f || f.pts == null || !c.time_base_den) return null;
  return {
    case_id: caseId,
    file_id: base.file_id,
    file_sha256: base.file_sha256,
    parse_revision: base.parse_revision,
    locator: { kind: "video_frame", stream_index: c.stream_index, pts: f.pts, time_base_num: c.time_base_num ?? 1, time_base_den: c.time_base_den },
  };
}

function LocatorCheck({ caseId, at }: { caseId: string; at: ArtifactRef }) {
  const [check, setCheck] = useState<Check>({ status: "checking" });
  useEffect(() => {
    let live = true;
    setCheck({ status: "checking" });
    videoTimingApi
      .resolve(caseId, at)
      .then(() => live && setCheck({ status: "ok" }))
      .catch((err) => live && setCheck({ status: "failed", message: err instanceof ApiError ? (err.code ?? "failed").replaceAll("_", " ") : errorText(err, "not checked") }));
    return () => {
      live = false;
    };
  }, [caseId, at]);
  return (
    <span role="status" data-testid="vs-locator-check" data-check={check.status}>
      {check.status === "checking" && "Checking against the exhibit as it was added…"}
      {check.status === "ok" && "Resolves to this frame of the exhibit as it was added."}
      {check.status === "failed" && `Does not resolve (${check.message}).`}
    </span>
  );
}

function OriginalBytes({ row, data }: { row: ArtifactRow; data: CaseVideoStructure }) {
  const w = useWorkspace();
  const o = data.result.payload.original;
  const [saving, setSaving] = useState<"idle" | "saving" | "saved" | string>("idle");
  const save = () => {
    setSaving("saving");
    const ref: ArtifactRef = { ...row.ref, locator: { kind: "whole" } };
    artifactsApi
      .content(w.caseData.case_id, ref)
      .then((blob) => {
        saveBlob(`${row.ref.file_id}-original.mp4`, blob);
        setSaving("saved");
      })
      .catch((err) => setSaving(errorText(err, "The original bytes could not be read.")));
  };
  return (
    <Panel
      title="Original bytes"
      titleId="vs-original-h"
      data-testid="vs-original"
      help={<HelpTip title="Original bytes">Every reading here is of the bytes kept when the exhibit was added, checked against the SHA-256 recorded then. Nothing is written to them. Saving them is recorded in the case history.</HelpTip>}
      actions={
        <Button small icon="download" onClick={save} disabled={saving === "saving"}>
          Save original
        </Button>
      }
    >
      <Facts
        items={[
          ["SHA-256", <span key="s" className={x.mono} data-field="sha256">{o.file_sha256}</span>],
          ["Bytes", o.n_bytes.toLocaleString("en-GB")],
          ["Check", <span key="c" data-field="verified">Matches the hash recorded when the exhibit was added; read only</span>],
        ]}
      />
      {saving === "saved" && <Note>Saved the original bytes as added (recorded in the case history).</Note>}
      {saving !== "idle" && saving !== "saving" && saving !== "saved" && <p className={x.muted} role="alert">{saving}</p>}
    </Panel>
  );
}

function Container({ data }: { data: CaseVideoStructure }) {
  const c = data.result.payload.container;
  const m = c.movie;
  const LAYOUT = { true: "movie box before the media data", false: "media data before the movie box" } as const;
  const layout = c.moov_before_mdat == null ? "–" : LAYOUT[`${c.moov_before_mdat}`];
  return (
    <Panel title="Container" titleId="vs-container-h" data-testid="vs-container" help={<HelpTip title="Container">As written in the file type and movie header boxes. Times are counts of seconds since 1904-01-01; the file does not state their zone, so they are not placed on UTC or in the Timeline.</HelpTip>}>
      <Facts
        items={[
          ["Brand", `${c.major_brand ?? "–"}${c.minor_version != null ? ` (minor ${c.minor_version})` : ""}`],
          ["Compatible brands", c.compatible_brands.join(", ") || "–"],
          ["Layout", <span key="l" data-field="layout">{`${layout}; ${c.n_mdat} media data ${c.n_mdat === 1 ? "box" : "boxes"}${c.n_free ? `, ${c.n_free} free` : ""}${c.fragmented ? "; fragmented" : ""}`}</span>],
          ["Movie time base", m?.timescale ? `1/${m.timescale}` : "–"],
          ["Movie duration", m?.duration_seconds ? `${decimal(m.duration_seconds)} s (${m.duration} units)` : "–"],
          ["Created (as written)", <span key="c" data-field="created">{m?.creation_time_text ? `${m.creation_time_text}, zone not stated (count ${m.creation_time})` : "not set"}</span>],
          ["Modified (as written)", m?.modification_time_text ? `${m.modification_time_text}, zone not stated` : "not set"],
        ]}
      />
    </Panel>
  );
}

function Tracks({ tracks }: { tracks: TrackStructure[] }) {
  const cols: Column<TrackStructure>[] = [
    { id: "s", header: "Stream", cell: (t) => `${t.stream_index} ${trackKind(t.handler)}`, width: "96px", nowrap: true },
    {
      id: "codec",
      header: "Sample descriptions",
      cell: (t) =>
        t.sample_entries
          .map((e) => `#${e.index} ${e.codec}${e.width ? ` ${e.width}×${e.height}` : ""}${e.config ? ` ${e.config}` : ""}${e.profile != null ? ` p${e.profile} l${e.level}` : ""}${e.n_samples != null ? `, ${e.n_samples} samples` : ""}`)
          .join("; ") || "–",
    },
    { id: "tb", header: "Time base", cell: (t) => (t.timescale ? `1/${t.timescale}` : "–"), width: "90px", nowrap: true },
    { id: "n", header: "Samples", cell: (t) => t.n_samples ?? "–", align: "end", width: "76px" },
    { id: "bytes", header: "Sample bytes", cell: (t) => (t.sample_bytes_start != null ? `${t.sample_bytes_start}–${t.sample_bytes_end}` : "–"), width: "120px", nowrap: true, mono: true },
    {
      id: "st",
      header: "Tables",
      cell: (t) => <span data-status={t.status}>{t.status === "readable" ? "Readable" : `Failed: ${failureText(t.reasons)}`}</span>,
      width: "26%",
    },
  ];
  return (
    <Panel title="Tracks" titleId="vs-tracks-h" flush help={<HelpTip title="Tracks">One row per track (stream index = position among the tracks). A track whose samples can’t all be placed inside the file fails, and nothing positional is given for it.</HelpTip>}>
      <DataTable caption="Tracks" hideCaption columns={cols} rows={tracks} rowKey={(t) => String(t.stream_index)} rowAttrs={(t) => ({ "data-stream": String(t.stream_index), "data-status": t.status })} data-testid="vs-tracks" />
    </Panel>
  );
}

function Warnings({ warnings }: { warnings: StructureWarning[] }) {
  const cols: Column<StructureWarning>[] = [
    { id: "lvl", header: "Level", cell: (v) => LEVEL[v.level] ?? v.level, width: "84px" },
    { id: "what", header: "What was read", cell: (v) => WARNING[v.code] ?? v.code },
    { id: "s", header: "Stream", cell: (v) => (v.stream_index ?? "–") + (v.sample_entry ? ` #${v.sample_entry}` : ""), width: "76px" },
    { id: "n", header: "Count", cell: (v) => v.count ?? "–", align: "end", width: "64px" },
    { id: "first", header: "First sample", cell: (v) => (v.first_decode_index != null ? `decode ${v.first_decode_index}${v.first_byte_offset != null ? ` at byte ${v.first_byte_offset}` : ""}` : "–"), width: "30%" },
  ];
  return (
    <Panel title="Codec and framing warnings" titleId="vs-warn-h" meta={String(warnings.length)} flush help={<HelpTip title="Codec and framing warnings">Read from the codec configuration boxes and the length-prefixed NAL units of AVC/HEVC samples, without decoding a picture. A warning says what the tables or framing show, not why.</HelpTip>}>
      <DataTable
        caption="Codec and framing warnings"
        hideCaption
        columns={cols}
        rows={warnings}
        rowKey={(v) => `${v.code}.${v.stream_index}.${v.sample_entry ?? ""}`}
        rowAttrs={(v) => ({ "data-code": v.code })}
        data-testid="vs-warnings"
        empty={<p className={x.muted}>No codec or framing warning was read.</p>}
      />
    </Panel>
  );
}

function ptsText(c: DiscontinuityCandidate): string {
  if (c.start_pts == null) return "–";
  return c.start_pts === c.end_pts ? String(c.start_pts) : `${c.start_pts}–${c.end_pts}`;
}

function Discontinuities({ row, data }: { row: ArtifactRow; data: CaseVideoStructure }) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const p = data.result.payload;
  const sel = p.candidates.find((c) => c.id === w.loc.params.vc) ?? null;
  const withheld = p.streams.filter((s) => s.status === "withheld" && s.reason !== "not_video_track");
  const cols: Column<DiscontinuityCandidate>[] = [
    { id: "id", header: "Id", cell: (c) => c.id, width: "48px", mono: true },
    { id: "kind", header: "Observation", cell: (c) => KIND[c.kind] + (c.detail ? ` (${c.detail})` : "") },
    { id: "s", header: "Stream", cell: (c) => c.stream_index, width: "64px", align: "end" },
    { id: "frames", header: "Frames (display)", cell: (c) => `${frameText(c.before)} → ${frameText(c.after)}`, width: "28%" },
    { id: "pts", header: "PTS", cell: ptsText, width: "110px", nowrap: true, mono: true },
    { id: "len", header: "Length (s)", cell: (c) => (c.length_seconds ? decimal(c.length_seconds) : "–"), width: "96px", align: "end" },
  ];
  const ref = sel ? frameRef(caseId, row.ref, sel) : null;
  const vf = sel ? frameParam(sel) : null;
  const timelineHref = `/case/${caseId}${caseHash({ tab: "timeline", scope: { ...w.loc.scope, fileIds: [row.ref.file_id] }, params: { x: artifactParam(row.ref), ...(vf ? { vf } : {}) } })}`;
  return (
    <>
      <Panel
        title="Timestamp discontinuities"
        titleId="vs-disc-h"
        meta={String(p.candidates.length)}
        flush
        data-testid="vs-discontinuities"
        help={
          <HelpTip title="Timestamp discontinuities">
            Places where the timing tables show a gap, an empty edit, a jump between edits or a change of sample description. Each is an observation for your review with ordinary explanations beside it; none is a finding that the file was edited.
          </HelpTip>
        }
      >
        <DataTable
          caption="Timestamp discontinuities"
          hideCaption
          columns={cols}
          rows={p.candidates}
          rowKey={(c) => c.id}
          rowAttrs={(c) => ({ "data-candidate": c.id, "data-kind": c.kind })}
          activeKey={sel?.id ?? null}
          onActiveChange={(k) => w.go({ merge: { vc: k ?? "" } })}
          empty={<p className={x.muted}>No discontinuity is listed for the streams read.</p>}
        />
        {withheld.map((s) => (
          <p key={s.stream_index} className={x.muted} data-testid="vs-withheld" data-stream={s.stream_index}>
            Stream {s.stream_index}: discontinuities withheld, {WITHHELD[s.reason ?? ""] ?? s.reason}.
          </p>
        ))}
      </Panel>
      {sel && (
        <Panel title={`${sel.id} · ${KIND[sel.kind]}`} titleId="vs-sel-h" data-testid="vs-selected" data-candidate={sel.id}>
          <p className={x.muted}>{KIND_HELP[sel.kind]} An observation of the container’s tables, not a finding that the file was edited, and no verdict on its authenticity.</p>
          <Facts
            items={[
              ["Stream", `${sel.stream_index}${sel.time_base_den ? `, time base ${sel.time_base_num}/${sel.time_base_den}` : ""}`],
              ["Before", <span key="b" data-field="before">{sel.before ? `frame ${frameText(sel.before)}, PTS ${sel.before.pts ?? "–"}${sel.before.byte_offset != null ? `, byte ${sel.before.byte_offset}` : ""}` : "start of the stream"}</span>],
              ["After", <span key="a" data-field="after">{sel.after ? `frame ${frameText(sel.after)}, PTS ${sel.after.pts ?? "–"}${sel.after.byte_offset != null ? `, byte ${sel.after.byte_offset}` : ""}` : "end of the stream"}</span>],
              ["Length", sel.length_seconds ? `${decimal(sel.length_seconds)} s (exact ${sel.length_seconds})` : "–"],
              ["Frame locator", ref ? <span key="r"><span className={x.mono}>{(sel.after ?? sel.before)?.locator_key}</span> · <LocatorCheck caseId={caseId} at={ref} /></span> : "none: the timing map is not available"],
            ]}
          />
          <h4 className={x.muted}>Alternate explanations (none preferred)</h4>
          <ul data-testid="vs-explanations">
            {sel.explanations.map((e) => (
              <li key={e} data-explanation={e}>
                {EXPLANATION[e] ?? e}
              </li>
            ))}
          </ul>
          <div>
            <ButtonLink href={timelineHref} small icon="timeline" data-testid="vs-open-timeline">
              Open in Timeline
            </ButtonLink>
          </div>
        </Panel>
      )}
    </>
  );
}

function Boxes({ boxes, truncated }: { boxes: BoxFact[]; truncated: boolean }) {
  const cols: Column<BoxFact>[] = [
    { id: "path", header: "Box", cell: (b) => b.path, mono: true },
    { id: "off", header: "Offset", cell: (b) => b.offset, align: "end", width: "96px", mono: true },
    { id: "size", header: "Size", cell: (b) => b.size, align: "end", width: "96px", mono: true },
  ];
  return (
    <details data-testid="vs-boxes">
      <summary className={x.muted}>Box layout ({boxes.length} boxes{truncated ? ", first ones only" : ""})</summary>
      <DataTable caption="Box layout" hideCaption columns={cols} rows={boxes} rowKey={(b) => `${b.path}@${b.offset}`} maxHeight="320px" />
    </details>
  );
}

export function VideoStructure({ row }: { row: ArtifactRow }) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const fileId = row.ref.file_id;
  const [state, retry] = useLoad<CaseVideoStructure>(`vs:${fileId}:${row.ref.parse_revision}`, () => videoStructureApi.run(caseId, fileId), "The video structure could not be read.");
  const data = shown(state);
  return (
    <div data-testid="video-structure" style={{ display: "grid", gap: "var(--sp-4)", minWidth: 0 }}>
      <LoadState state={state} what="video structure" onRetry={retry} />
      {data && (
        <>
          <p className={x.muted} data-testid="vs-notice">
            {data.result.payload.notice}
          </p>
          <OriginalBytes row={row} data={data} />
          <Container data={data} />
          <Tracks tracks={data.result.payload.tracks} />
          <Warnings warnings={data.result.payload.warnings} />
          <Discontinuities row={row} data={data} />
          <Boxes boxes={data.result.payload.container.boxes} truncated={data.result.payload.container.boxes_truncated} />
        </>
      )}
    </div>
  );
}
