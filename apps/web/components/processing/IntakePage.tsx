"use client";

// Processing > Intake: the RP02 intake queue of every case, one file per row: the case, its batch,
// the file's name and size, the type read from its magic bytes, its stage, the exhibit it became,
// and why it stopped. Failed items are retried here; a stage that needs the examiner's input
// (a field mapping, a declaration, the file chosen again) links to the case's Add exhibit, where
// that input is given. A case in an ER07 review session is listed as withheld, without its items.
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import { intakeApi, type IntakeBatch, type IntakeItem, type IntakeRetry } from "@/lib/api/intake";
import { nestedText } from "@/components/cases/IntakeQueue";
import { bytesText } from "@/lib/api/settings";
import type { CaseSummary } from "@/lib/api/types";
import { readPrefs } from "@/lib/prefs";
import { AvailabilityState, Button, ButtonLink, DataTable, Facts, FilterBar, HelpTip, Inspector, InspectorSection, Panel, Timestamp, ViewHeader, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, ExhibitLink, plural } from "./parts";

type Row = { key: string; c: CaseSummary; batch: IntakeBatch; item: IntakeItem };

const FAIL: Record<string, string> = {
  too_large: "too large",
  digest_mismatch: "digest mismatch",
  unreadable: "unreadable",
  not_utf8: "not UTF-8",
  invalid_json: "invalid JSON",
  type_mismatch_refused: "type refused",
  label_unavailable: "no label free",
  case_full: "case full",
  disk_full: "disk full",
};
const STAGE: Record<IntakeItem["state"], string> = {
  pending_upload: "Waiting for the file",
  receiving: "Receiving",
  partial: "Paused, part received",
  stored: "Received",
  probing: "Reading",
  needs_mapping: "Needs a field mapping",
  needs_declaration: "Needs a declaration",
  needs_label: "Label taken",
  needs_confirmation: "Archive: needs a choice",
  ready: "Ready",
  committing: "Adding",
  committed: "Added",
  failed: "Failed",
  duplicate: "Duplicate",
  cancelled: "Cancelled",
};
const DETECTED: Record<string, string> = { png: "PNG", jpeg: "JPEG", pdf: "PDF", text: "Text", binary: "Binary" };
const READER: Record<string, string> = { image_png: "Image (PNG)", device_log_csv: "Device log", mp4_timing: "Video (MP4)", mapped: "Records", email: "Email", location_csv: "Locations" };
const NEEDS_CASE = new Set<IntakeItem["state"]>(["pending_upload", "partial", "needs_mapping", "needs_declaration", "needs_confirmation"]);
const ATTENTION = new Set<IntakeItem["state"]>(["failed", "pending_upload", "partial", "needs_mapping", "needs_declaration", "needs_label", "needs_confirmation", "duplicate"]);
const WORKING = new Set<IntakeItem["state"]>(["receiving", "stored", "probing", "ready", "committing"]);
const PRE_COMMIT = new Set<IntakeItem["state"]>(["pending_upload", "receiving", "partial", "stored", "probing", "needs_mapping", "needs_declaration", "needs_label", "needs_confirmation", "ready", "failed", "duplicate"]);

function labelText(i: IntakeItem): string {
  return i.requested_file_id ? `Requested ${i.requested_file_id}` : "Next free label";
}

function typeOf(i: IntakeItem): string {
  const detected = i.detected_type ? DETECTED[i.detected_type] : null;
  if (i.reader === "unsupported") return detected ? `Unread (${detected})` : "Unread";
  if (i.reader) return READER[i.reader] ?? `Chat (${i.reader})`;
  return detected ?? "Not read yet";
}

function Stage({ i }: { i: IntakeItem }) {
  let tone: string | undefined;
  if (i.state === "failed") tone = "danger";
  else if (i.state === "committed") tone = "ok";
  else if (ATTENTION.has(i.state)) tone = "warn";
  else if (i.state === "cancelled") tone = "muted";
  let why = "";
  if (i.state === "failed") why = `: ${FAIL[i.failure_code ?? ""] ?? "error"}`;
  else if (i.state === "duplicate" && i.duplicate_of) why = ` of ${i.duplicate_of}`;
  return (
    <span className={g.state} data-tone={tone}>
      {STAGE[i.state]}
      {why}
    </span>
  );
}

export function IntakePage() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [withheld, setWithheld] = useState<CaseSummary[]>([]);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [view, setView] = useState<"attention" | "open" | "all">("open");
  const [query, setQuery] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [zone, setZone] = useState("UTC");
  useEffect(() => setZone(readPrefs().zone), []);

  const load = useCallback(async () => {
    try {
      const cases = await api.listCases();
      const lists = await Promise.all(
        cases.map((c) =>
          intakeApi
            .list(c.case_id)
            .then((r) => ({ c, batches: r.batches ?? [], ok: true }))
            .catch(() => ({ c, batches: [] as IntakeBatch[], ok: false })),
        ),
      );
      setWithheld(lists.filter((l) => !l.ok).map((l) => l.c));
      const flat: Row[] = lists.flatMap(({ c, batches }) => batches.flatMap((b) => b.items.map((item) => ({ key: `${c.case_id}/${b.batch_id}/${item.item_id}`, c, batch: b, item }))));
      flat.sort((a, b) => b.batch.updated_at.localeCompare(a.batch.updated_at) || a.item.item_id.localeCompare(b.item.item_id, "en", { numeric: true }));
      setRows(flat);
      setError("");
    } catch {
      setError("The intake queue needs the Ryuzaki service running on this computer.");
    }
  }, []);
  useEffect(() => void load(), [load]);
  const working = rows?.some((r) => WORKING.has(r.item.state)) ?? false;
  useEffect(() => {
    if (!working) return;
    const t = setTimeout(() => void load(), 1500);
    return () => clearTimeout(t);
  }, [working, rows, load]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (rows ?? []).filter((r) => {
      if (view === "attention" && !ATTENTION.has(r.item.state)) return false;
      if (view === "open" && (r.batch.state === "cancelled" || r.batch.state === "abandoned" || r.batch.state === "complete")) return false;
      return !q || [r.c.name, r.item.client_name, r.item.file_id ?? "", r.batch.batch_id].some((x) => x.toLowerCase().includes(q));
    });
  }, [rows, view, query]);
  const sel = shown.find((r) => r.key === active) ?? null;

  const act = async (p: Promise<unknown>, done: string) => {
    setNote("");
    try {
      await p;
      setNote(done);
      await load();
    } catch (e) {
      setError(errorText(e, "That change could not be made."));
    }
  };
  const retry = (r: Row, body?: IntakeRetry, what = "retried") => act(intakeApi.retry(r.c.case_id, r.batch.batch_id, r.item.item_id, body), `${r.item.item_id} in ${r.c.name}: ${what}.`);
  const cancel = (r: Row) => act(intakeApi.cancelItem(r.c.case_id, r.batch.batch_id, r.item.item_id), `${r.item.item_id} in ${r.c.name}: cancelled.`);

  const cols: Column<Row>[] = [
    { id: "case", header: "Case", cell: (r) => <CaseLink caseId={r.c.case_id} name={r.c.name} />, sortValue: (r) => r.c.name, width: "16%", nowrap: true },
    { id: "file", header: "File", cell: (r) => r.item.client_name, sortValue: (r) => r.item.client_name, nowrap: true },
    { id: "type", header: "Type", cell: (r) => typeOf(r.item), width: "110px", nowrap: true },
    { id: "stage", header: "Stage", cell: (r) => <Stage i={r.item} />, sortValue: (r) => r.item.state, width: "190px" },
    { id: "ex", header: "Exhibit", cell: (r) => (r.item.file_id ? <ExhibitLink caseId={r.c.case_id} fileId={r.item.file_id} /> : <span className={g.muted}>None</span>), width: "80px" },
    { id: "when", header: "Updated", cell: (r) => <Timestamp value={r.batch.updated_at} zone={zone} />, sortValue: (r) => r.batch.updated_at, width: "180px" },
    {
      id: "act",
      header: <span className={g.muted}>Actions</span>,
      headerText: "Actions",
      cell: (r) => (
        <span style={{ display: "inline-flex", gap: 6 }} onClick={(e) => e.stopPropagation()}>
          {r.item.state === "failed" && (
            <Button small variant="primary" icon="refresh" onClick={() => void retry(r)}>
              Retry
            </Button>
          )}
          {NEEDS_CASE.has(r.item.state) && (
            <ButtonLink small href={`/case/${r.c.case_id}#evidence`}>
              Resolve in case
            </ButtonLink>
          )}
        </span>
      ),
      width: "140px",
    },
  ];

  const count = (s: (r: Row) => boolean) => (rows ?? []).filter(s).length;
  return (
    <main id="main" className={g.page}>
      <Crumbs trail={[{ label: "Processing", href: "/lab" }, { label: "Intake" }]} />
      <ViewHeader
        title="Intake"
        description="Files being added to every case: their stage, the exhibit each became, and what stopped the rest."
        help={
          <HelpTip title="Intake">
            Each file is declared with its size and SHA-256 before its bytes are sent, typed from its magic bytes (not its name), then read and added as an exhibit. A file the queue cannot read is never
            guessed at: it waits for a field mapping or a declaration, or can be kept unread. Files are added from a case (Add exhibit) or a lab request&apos;s run.
          </HelpTip>
        }
      />
      {error && <AvailabilityState kind="unavailable" title={error} action={{ label: "Try again", onClick: () => void load() }} />}
      {note && (
        <p className={g.status} role="status">
          {note}
        </p>
      )}
      {rows && (
        <ul className={g.summary} aria-label="Intake counts">
          <li>
            <b>{count((r) => WORKING.has(r.item.state))}</b>in progress
          </li>
          <li data-tone={count((r) => r.item.state === "failed") ? "danger" : undefined}>
            <b>{count((r) => r.item.state === "failed")}</b>failed
          </li>
          <li data-tone={count((r) => ATTENTION.has(r.item.state) && r.item.state !== "failed") ? "warn" : undefined}>
            <b>{count((r) => ATTENTION.has(r.item.state) && r.item.state !== "failed")}</b>waiting for the examiner
          </li>
          <li>
            <b>{count((r) => r.item.state === "committed")}</b>added
          </li>
        </ul>
      )}
      {withheld.length > 0 && (
        <AvailabilityState kind="insufficient" title={`${plural(withheld.length, "case")} not shown`}>
          The intake queue of {withheld.map((c) => c.name).join(", ")} could not be read: a review session may be limiting the case, or the case is unavailable.
        </AvailabilityState>
      )}
      {rows && (
        <Panel flush aria-label="Intake queue">
          <FilterBar
            query={query}
            onQuery={setQuery}
            placeholder="Find by case, file name or exhibit"
            queryLabel="Filter intake"
            count={shown.length === rows.length ? plural(rows.length, "file") : `${shown.length} of ${plural(rows.length, "file")}`}
            active={!!query || view !== "open"}
            onReset={() => {
              setQuery("");
              setView("open");
            }}
          >
            <select className={u.input} style={{ width: "auto" }} aria-label="Show" value={view} onChange={(e) => setView(e.target.value as typeof view)}>
              <option value="open">Open batches</option>
              <option value="attention">Needs attention</option>
              <option value="all">Every batch</option>
            </select>
          </FilterBar>
          <DataTable
            caption="Intake queue of every case"
            hideCaption
            columns={cols}
            rows={shown}
            rowKey={(r) => r.key}
            rowAttrs={(r) => ({ "data-item": r.key })}
            activeKey={active}
            onActiveChange={(k) => setActive(k)}
            empty={
              <AvailabilityState kind="empty" inline title={rows.length ? "Nothing in this view" : "No files in the intake queue"}>
                {rows.length ? "Choose Every batch to see completed and cancelled ones." : "Add exhibits from a case, or start a run from a lab request."}
              </AvailabilityState>
            }
          />
        </Panel>
      )}
      {!rows && !error && <p className={g.note}>Reading the intake queue…</p>}
      {sel && (
        <Inspector title={sel.item.client_name} subtitle={`${sel.item.item_id} · ${sel.c.name}`} onClose={() => setActive(null)}>
          <InspectorSection title="File">
            <Facts
              items={[
                ["Stage", <Stage key="s" i={sel.item} />],
                ["Type", typeOf(sel.item)],
                ["Size", bytesText(sel.item.size)],
                ["Received", `${bytesText(sel.item.received_bytes)} of ${bytesText(sel.item.size)}`],
                ...(sel.item.state === "needs_confirmation" || sel.item.nested ? ([["Archive", nestedText(sel.item)]] as [string, string][]) : []),
                ["SHA-256", sel.item.sha256 ? <span key="h" className={g.mono} style={{ overflowWrap: "anywhere" }}>{sel.item.sha256}</span> : <span key="h" className={g.muted}>Not received yet</span>],
                ["Exhibit", sel.item.file_id ? <ExhibitLink key="e" caseId={sel.c.case_id} fileId={sel.item.file_id} /> : labelText(sel.item)],
                ...(sel.item.type_mismatch ? ([["Name", "Disagrees with the content (the content is trusted)"]] as [string, string][]) : []),
                ...((sel.item.name_collision ?? []).length ? ([["Same name", (sel.item.name_collision ?? []).join(", ")]] as [string, string][]) : []),
              ]}
            />
          </InspectorSection>
          <InspectorSection title="Batch">
            <Facts
              items={[
                ["Batch", <span key="b" className={g.mono}>{sel.batch.batch_id}</span>],
                ["State", sel.batch.state.replaceAll("_", " ")],
                ["Files", sel.batch.items.length],
                ["Opened", <Timestamp key="o" value={sel.batch.created_at} zone={zone} />],
                ["Case", <CaseLink key="c" caseId={sel.c.case_id} name={sel.c.name} />],
              ]}
            />
          </InspectorSection>
          <InspectorSection title="Actions">
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {sel.item.state === "failed" && (
                <Button small variant="primary" icon="refresh" onClick={() => void retry(sel)}>
                  Retry
                </Button>
              )}
              {(sel.item.state === "needs_mapping" ||
                sel.item.state === "needs_declaration" ||
                (sel.item.state === "failed" && ["unreadable", "invalid_json", "not_utf8", "type_mismatch_refused"].includes(sel.item.failure_code ?? ""))) && (
                <Button small onClick={() => void retry(sel, { reader: "unsupported" }, "kept unread")}>
                  Add unread
                </Button>
              )}
              {sel.item.state === "needs_label" && (
                <Button small onClick={() => void retry(sel, { file_id: null }, "next free label")}>
                  Use next label
                </Button>
              )}
              {sel.item.state === "duplicate" && (
                <Button small onClick={() => void retry(sel, { add_separate: true }, "added as a separate exhibit")}>
                  Add as separate exhibit
                </Button>
              )}
              {NEEDS_CASE.has(sel.item.state) && (
                <ButtonLink small href={`/case/${sel.c.case_id}#evidence`}>
                  Resolve in case
                </ButtonLink>
              )}
              {PRE_COMMIT.has(sel.item.state) && (
                <Button small variant="ghost" onClick={() => void cancel(sel)}>
                  Cancel
                </Button>
              )}
              {!PRE_COMMIT.has(sel.item.state) && <span className={g.muted}>No action applies at this stage.</span>}
            </div>
          </InspectorSection>
        </Inspector>
      )}
    </main>
  );
}
