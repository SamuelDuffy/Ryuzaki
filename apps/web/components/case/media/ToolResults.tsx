"use client";

// Multimedia examination: the selected tool on the selected item. The tools are the audited
// BT02/BT04/BT05/RP07 components shared with the Evidence detail pane; here they get the full
// workspace width.
import { artifactsApi, type ArtifactRow, type ArtifactSourceStatus, type ArtifactsPage } from "@/lib/api/artifacts";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { ImageView } from "@/components/cases/ImageView";
import { PreviewFacts } from "@/components/cases/PreviewFacts";
import { SectorCheck } from "@/components/cases/SectorCheck";
import { VideoTiming } from "@/components/cases/VideoTiming";
import { VideoStructure } from "./VideoStructure";
import { Facts, HelpTip, Panel } from "@/components/ui";
import { AudioReview } from "./AudioReview";
import { LoadState, examClass as x } from "../examine/ExamParts";
import type { Tool } from "./tools";
import { FootwearTool } from "./footwear/FootwearTool";
import s from "./media.module.css";

function SectorRun({ exhibit, sources }: { exhibit: ArtifactSourceStatus; sources: ArtifactSourceStatus[] }) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const [state, retry] = useLoad<ArtifactsPage>(
    exhibit.file_id,
    () => artifactsApi.page(caseId, { fileIds: [exhibit.file_id], kinds: ["record"], limit: 1, snapshotId: w.pin.current ?? undefined }),
    "The records could not be read.",
  );
  const first = shown(state)?.rows[0];
  return (
    <>
      <LoadState state={state} what="records" onRetry={retry} />
      {first && <SectorCheck caseId={caseId} row={first} sources={sources} open />}
    </>
  );
}

export function ToolResults({
  tool,
  row,
  exhibit,
  sources,
  rows = [],
}: {
  tool: Tool;
  row: ArtifactRow | null;
  exhibit: ArtifactSourceStatus | null;
  sources: ArtifactSourceStatus[];
  /** The items in the scope (the footwear tool's reference and copy choices). */
  rows?: ArtifactRow[];
}) {
  const w = useWorkspace();
  if (tool.id === "footwear") return row ? <FootwearTool row={row} images={rows} sources={sources} /> : null;
  const caseId = w.caseData.case_id;
  const title = row ? `${tool.label} · ${row.ref.file_id}` : `${tool.label} · ${exhibit?.file_id ?? ""}`;
  if (tool.id === "video" && row)
    return (
      <>
        <Panel title={title} titleId="media-result-h" help={<HelpTip title={tool.label}>{tool.help}</HelpTip>} data-testid="media-result-video">
          <div className={s.result}>
            <VideoTiming caseId={caseId} row={row} notice={false} />
          </div>
        </Panel>
        <h3 className={s.sectionHead} id="vs-h">
          Structure · {row.ref.file_id}
        </h3>
        <VideoStructure row={row} />
      </>
    );
  return (
    <Panel title={title} titleId="media-result-h" help={<HelpTip title={tool.label}>{tool.help}</HelpTip>} data-testid={`media-result-${tool.id}`}>
      <div className={s.result}>
        {tool.id === "plane" && row && <ImageView caseId={caseId} row={row} openSignal={0} measureOpen />}
        {tool.id === "metadata" && row && (
          <>
            <Facts
              items={[
                ["Size", row.dimensions ? `${row.dimensions.width} × ${row.dimensions.height} px` : "not read"],
                ["Type", row.media_type ?? "not recorded"],
                ["Bytes", row.n_bytes?.toLocaleString("en-GB") ?? "–"],
                ["SHA-256", <span key="s" className={x.mono}>{row.file_sha256}</span>],
              ]}
            />
            <PreviewFacts caseId={caseId} row={row} />
          </>
        )}
        {tool.id === "sectors" && exhibit && <SectorRun exhibit={exhibit} sources={sources} />}
        {tool.id === "audio" && row && <AudioReview row={row} filename={sources.find((v) => v.file_id === row.ref.file_id)?.filename ?? ""} />}
      </div>
    </Panel>
  );
}
