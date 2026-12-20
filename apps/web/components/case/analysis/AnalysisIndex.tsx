"use client";

// Case > Analysis: every analysis method of the registry in one labelled table (method, status,
// what it reads, inputs, whether it can go in a report, where it is), validated first, then
// descriptive, then experimental; experimental methods carry their gate sentence. Generated from
// lib/modules/registry.ts: a new module appears here without editing this view.
import { useMemo } from "react";
import { MODULES } from "@/lib/modules/registry";
import type { ModuleDef } from "@/lib/modules/types";
import { useModuleNavigation } from "@/components/shell/SectionNav";
import { DataTable, ExperimentalNotice, Panel, StatusLabel, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { modelGate, useComparisonModel } from "./kit";
import o from "../overview/overview.module.css";

const ORDER = { validated: 0, descriptive: 1, experimental: 2 } as const;
const READS: Record<string, string> = {
  message: "messages",
  record: "records",
  image: "images",
  document: "documents",
  video: "video",
  audio: "audio",
  unsupported: "files",
  case: "case record",
};

export default function AnalysisIndex() {
  const nav = useModuleNavigation();
  // Model availability: methods that need the comparison model are gated without one; the rest
  // (descriptive and rule-based methods) stay available in a model-free deployment.
  const [model] = useComparisonModel();
  const gate = modelGate(model);
  const modelText = (m: ModuleDef) => {
    if (!m.model) return "None needed";
    if (model.state === "loading") return "Comparison model: checking";
    return gate ? "Comparison model: unavailable" : "Comparison model: available";
  };
  const rows = useMemo(
    () =>
      MODULES.filter((m) => m.section === "analysis" && m.id !== "analysis" && m.available === true).sort(
        (a, b) => ORDER[a.status.kind] - ORDER[b.status.kind],
      ),
    [],
  );
  const where = (m: ModuleDef) => (m.destination.kind === "within" ? m.destination.where : null);
  const cols: Column<ModuleDef>[] = [
    {
      id: "method",
      header: "Method",
      cell: (m) =>
        m.destination.kind === "within" ? (
          <span>{m.label}</span>
        ) : (
          <a
            href={nav.hrefFor(m)}
            className={u.link}
            onClick={(e) => {
              if (m.destination.kind === "hash" && !e.metaKey && !e.ctrlKey) {
                e.preventDefault();
                nav.open(m);
              }
            }}
          >
            {m.parent ? `${MODULES.find((p) => p.id === m.parent)?.label ?? ""} > ${m.label}` : m.label}
          </a>
        ),
      sortValue: (m) => m.label,
      width: "22%",
    },
    { id: "status", header: "Status", cell: (m) => <StatusLabel status={m.status.kind} />, sortValue: (m) => ORDER[m.status.kind], width: "120px" },
    { id: "what", header: "What it does", cell: (m) => m.summary },
    { id: "reads", header: "Reads", cell: (m) => m.evidenceTypes.map((t) => READS[t] ?? t).join(", "), width: "130px" },
    { id: "model", header: "Model", cell: (m) => <span title={m.model ? (gate ?? m.model.why) : "The method uses no model."}>{modelText(m)}</span>, width: "190px" },
    { id: "where", header: "Opens", cell: (m) => where(m) ?? (m.destination.kind === "route" ? "Full page" : "This section"), width: "22%" },
  ];
  const experimental = rows.filter((m) => m.status.kind === "experimental");
  return (
    <div className={o.stack}>
      <Panel title="Methods" titleId="methods-h" meta={`${rows.length}`} flush>
        <DataTable
          caption="Analysis methods available in this case"
          hideCaption
          columns={cols}
          rows={rows}
          rowKey={(m) => m.id}
          onOpen={(m) => m.destination.kind === "hash" && nav.open(m)}
          data-testid="analysis-index"
        />
      </Panel>
      <Panel title="Gates of the experimental methods" titleId="gates-h">
        <div style={{ display: "grid", gap: 8 }}>
          {experimental.map((m) => (
            <ExperimentalNotice key={m.id} gate={`${m.label}. ${m.status.gate ?? ""}`} />
          ))}
        </div>
      </Panel>
      <p className={o.none} style={{ margin: 0, fontSize: 12 }}>
        Validation records of the installed method: <a href="/research" className={u.link}>Settings &gt; Methods and validation</a>.
      </p>
    </div>
  );
}
