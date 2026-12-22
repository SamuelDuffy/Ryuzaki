"use client";

// Analysis > Multimedia examination: one module for the media tools (video timing BT02,
// single-plane photogrammetry BT04, cell-sector consistency BT05, image metadata RP07). Layout as
// every module of this lane: the tool switcher (URL `mt`, keys 1 to 4, arrow keys in the tab
// list), the tool's notice (outlined EXPERIMENTAL with its gate, or descriptive), Setup = the
// items the tool reads in the scope, Results = the tool on the selected item, and the item's
// source in the inspector (Copy reference, Open original in Evidence). The selection is the shared
// artifact key `x` (images, videos) or the record exhibit `mx` (sector check), so reload, Back and
// the Evidence view keep it. Pixels are fetched only through the audited content route, on demand.
import { useMemo, useRef, type KeyboardEvent } from "react";
import { artifactParam, artifactsApi, type ArtifactRow, type ArtifactsPage, type ArtifactSourceStatus } from "@/lib/api/artifacts";
import { caseHash } from "@/lib/caseScope";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  DataTable,
  EvidenceRef,
  ExperimentalNotice,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  StatusLabel,
  useShortcuts,
  type Column,
} from "@/components/ui";
import { ExamPage, LoadState, examClass as x } from "../examine/ExamParts";
import { ToolResults } from "./ToolResults";
import { TOOLS, toolById, type Tool } from "./tools";
import s from "./media.module.css";

const TIME: Record<string, string> = {
  explicit: "Stated with an offset",
  assumed: "No offset: read as UTC (assumed)",
  native_only: "Device time only",
  absent: "None in the file",
  unreadable: "Unreadable",
  not_read: "Not read",
};
const ITEMS: Record<string, string> = { video: "Videos", image: "Images", audio: "Recordings" };
const ITEM: Record<string, string> = { video: "video", image: "image", audio: "WAV recording" };
function bytes(v: number | null | undefined): string {
  if (v == null) return "–";
  return v < 1048576 ? `${(v / 1024).toFixed(1)} KB` : `${(v / 1048576).toFixed(1)} MB`;
}

function ToolTabs({ tool, onPick }: { tool: Tool; onPick: (t: Tool) => void }) {
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const onKey = (e: KeyboardEvent, i: number) => {
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: TOOLS.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const t = TOOLS[(next + TOOLS.length) % TOOLS.length] as Tool;
    onPick(t);
    refs.current.get(t.id)?.focus();
  };
  return (
    <div className={s.tabs} role="tablist" aria-label="Multimedia examination tools">
      {TOOLS.map((t, i) => (
        <button
          key={t.id}
          ref={(el) => {
            if (el) refs.current.set(t.id, el);
          }}
          type="button"
          role="tab"
          id={`media-tab-${t.id}`}
          aria-selected={t.id === tool.id}
          aria-controls="media-tool"
          tabIndex={t.id === tool.id ? 0 : -1}
          className={s.tab}
          data-tool={t.id}
          onClick={() => onPick(t)}
          onKeyDown={(e) => onKey(e, i)}
          title={`${t.summary} (key ${t.shortcut})`}
        >
          {t.label}
          {t.status === "experimental" && <span className={s.tabExp}>Experimental</span>}
        </button>
      ))}
    </div>
  );
}

export default function MediaExamView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const tool = toolById(w.loc.params.mt);
  const fileIds = w.loc.scope.fileIds;
  const pick = (t: Tool) => w.go({ merge: { mt: t.id === "video" ? "" : t.id } });
  useShortcuts(TOOLS.map((t) => ({ keys: t.shortcut, label: `Multimedia: ${t.label}`, group: "Multimedia examination", run: () => pick(t) })));

  const [state, retry] = useLoad<ArtifactsPage>(
    JSON.stringify([tool.kind, fileIds]),
    () => artifactsApi.page(caseId, { kinds: [tool.kind], fileIds, limit: tool.kind === "record" ? 1 : 200, snapshotId: w.pin.current ?? undefined }),
    "The exhibits could not be read.",
  );
  const page = shown(state);
  const sources = useMemo(() => page?.sources ?? [], [page]);
  const filename = (fid: string) => sources.find((v) => v.file_id === fid)?.filename ?? "";

  const itemCols: Column<ArtifactRow>[] = [
    { id: "ex", header: "Exhibit", cell: (r) => r.ref.file_id, sortValue: (r) => r.ref.file_id, mono: true, width: "68px" },
    { id: "file", header: "File", cell: (r) => filename(r.ref.file_id) || "–", sortValue: (r) => filename(r.ref.file_id), nowrap: true },
    { id: "dim", header: "Size", cell: (r) => (r.dimensions ? `${r.dimensions.width} × ${r.dimensions.height}` : "–"), nowrap: true, width: "96px" },
    { id: "bytes", header: "Bytes", cell: (r) => bytes(r.n_bytes), sortValue: (r) => r.n_bytes ?? 0, align: "end", nowrap: true, width: "84px" },
    { id: "time", header: "Capture time", cell: (r) => TIME[r.time_status] ?? r.time_status, nowrap: true, width: "24%" },
  ];
  const exCols: Column<ArtifactSourceStatus>[] = [
    { id: "ex", header: "Exhibit", cell: (v) => v.file_id, sortValue: (v) => v.file_id, mono: true, width: "76px" },
    { id: "file", header: "File", cell: (v) => v.filename, nowrap: true },
    { id: "rows", header: "Records", cell: (v) => v.n_rows ?? "–", align: "end", width: "100px" },
    { id: "st", header: "Source", cell: (v) => (v.status === "available" ? "Readable" : (v.reason ?? v.status).replaceAll("_", " ")), width: "160px" },
  ];

  const rows = page?.rows ?? [];
  const recordExhibits = sources.filter((v) => v.kind === "record");
  const selectedX = w.loc.params.x;
  // The audio tool's selection may be a sample range of the row (`E1.<rev>.a0.<start>-<end>`),
  // the playback tool's a cited frame (`E1.<rev>.v0.<pts>`).
  const row =
    tool.kind === "record"
      ? null
      : (rows.find((r) => artifactParam(r.ref) === selectedX || (tool.kind === "audio" && !!selectedX?.startsWith(`${r.ref.file_id}.${r.ref.parse_revision}.a`)) || (tool.id === "playback" && !!selectedX?.startsWith(`${r.ref.file_id}.${r.ref.parse_revision}.v`))) ?? null);
  const mx = tool.kind === "record" ? (recordExhibits.find((v) => v.file_id === w.loc.params.mx) ?? null) : null;
  const evidenceHref = (params: Record<string, string>) =>
    `/case/${caseId}${caseHash({ tab: "evidence", scope: { ...w.loc.scope, fileIds: [params.f ?? ""] }, params })}`;

  const empty = (
    <AvailabilityState kind="empty" title={`No ${tool.kind === "record" ? "record exhibits" : (ITEMS[tool.kind] ?? "items").toLowerCase()} in the scope.`} inline>
      {tool.kind === "record" ? "Add the carrier records and the dated inventory as record exhibits." : `Add a ${ITEM[tool.kind] ?? tool.kind} exhibit, or widen the exhibits in the filters column.`}
    </AvailabilityState>
  );

  return (
    <ExamPage testId="media-exam">
      <ToolTabs tool={tool} onPick={pick} />
      <div id="media-tool" role="tabpanel" aria-labelledby={`media-tab-${tool.id}`} className={s.panel}>
        {tool.status === "experimental" && tool.gate ? (
          <ExperimentalNotice gate={tool.gate} data-testid="media-notice">
            {tool.summary}
          </ExperimentalNotice>
        ) : (
          <p className={s.descriptive} data-testid="media-notice">
            <StatusLabel status="descriptive" /> {tool.summary}
          </p>
        )}
        <Panel
          title={tool.kind === "record" ? "Record exhibits" : `${ITEMS[tool.kind] ?? "Items"} in the scope`}
          titleId="media-items-h"
          meta={page ? `${tool.kind === "record" ? recordExhibits.length : rows.length}` : undefined}
          flush
          help={
            <HelpTip title={tool.label}>
              {tool.help} Select an item to examine it; its source opens in the inspector.
            </HelpTip>
          }
        >
          <LoadState state={state} what="exhibits" onRetry={retry} />
          {page &&
            (tool.kind === "record" ? (
              <DataTable
                caption="Record exhibits"
                hideCaption
                columns={exCols}
                rows={recordExhibits}
                rowKey={(v) => v.file_id}
                rowAttrs={(v) => ({ "data-exhibit": v.file_id })}
                activeKey={mx?.file_id ?? null}
                onActiveChange={(k) => w.go({ merge: { mx: k ?? "" } })}
                empty={empty}
                maxHeight="280px"
              />
            ) : (
              <DataTable
                caption={`${tool.label}: items`}
                hideCaption
                columns={itemCols}
                rows={rows}
                rowKey={(r) => artifactParam(r.ref)}
                rowLabel={(r) => `${r.ref.file_id} ${filename(r.ref.file_id)}`}
                rowAttrs={(r) => ({ "data-item": r.ref.file_id })}
                activeKey={row ? artifactParam(row.ref) : null}
                onActiveChange={(k) => w.go({ merge: { x: k ?? "" } })}
                empty={empty}
                maxHeight="280px"
              />
            ))}
        </Panel>
        {page && (row || mx) && <ToolResults key={`${tool.id}:${row ? artifactParam(row.ref) : mx?.file_id}`} tool={tool} row={row} exhibit={mx} sources={sources} rows={rows} />}
        {page && !row && !mx && (tool.kind === "record" ? recordExhibits.length > 0 : rows.length > 0) && (
          <p className={x.muted}>Select an item above (arrow keys move, Enter opens) to examine it.</p>
        )}
      </div>
      {row && tool.id !== "audio" && (
        <Inspector title={`${row.ref.file_id} ${filename(row.ref.file_id)}`} subtitle={`Multimedia examination · ${tool.label}`} onClose={() => w.go({ merge: { x: "" } })}>
          <InspectorSection title="Reference">
            <EvidenceRef value={artifactParam(row.ref)} openHref={evidenceHref({ f: row.ref.file_id, x: artifactParam(row.ref) })} />
          </InspectorSection>
          <InspectorSection title="Source">
            <Facts
              items={[
                ["Exhibit", row.ref.file_id],
                ["File", filename(row.ref.file_id) || "–"],
                ["Type", row.media_type ?? "not recorded"],
                ["Size", row.dimensions ? `${row.dimensions.width} × ${row.dimensions.height} px` : "–"],
                ["Bytes", row.n_bytes?.toLocaleString("en-GB") ?? "–"],
                ["Capture time", TIME[row.time_status] ?? row.time_status],
                ["SHA-256", <span key="s" className={x.mono}>{row.file_sha256}</span>],
              ]}
            />
          </InspectorSection>
        </Inspector>
      )}
      {mx && (
        <Inspector title={`${mx.file_id} ${mx.filename}`} subtitle="Multimedia examination · record exhibit" onClose={() => w.go({ merge: { mx: "" } })}>
          <InspectorSection title="Reference">
            <EvidenceRef value={mx.file_id} openHref={evidenceHref({ f: mx.file_id })} openLabel="Open in Evidence" />
          </InspectorSection>
          <InspectorSection title="Source">
            <Facts
              items={[
                ["Exhibit", mx.file_id],
                ["File", mx.filename],
                ["Records", mx.n_rows ?? "–"],
                ["Source", mx.status],
              ]}
            />
          </InspectorSection>
        </Inspector>
      )}
    </ExamPage>
  );
}
