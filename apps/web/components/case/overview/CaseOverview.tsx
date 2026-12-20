"use client";

// Case > Overview: the reference migration of the design system (docs/redesign/README.md). The
// case brief (editable), progress, pending review, where to resume, the exhibits (select one to
// inspect it: reference, source facts, Open original in Evidence) and the recent activity from the
// case history. Ids, counts, hashes and times only: never message text, and never an agent's
// interpretation (a lead is a count here until its review reveals it).
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api/client";
import type { CaseEvent } from "@/lib/api/types";
import { leadReviewsApi } from "@/lib/api/leadReviews";
import type { ManifestExhibit } from "@/lib/api/artifacts";
import { caseHash, parseCaseHash } from "@/lib/caseScope";
import type { ModuleDef } from "@/lib/modules/types";
import { useModuleNavigation } from "@/components/shell/SectionNav";
import { describeEvent } from "@/lib/caseHistory";
import { moduleById, moduleForLocation } from "@/lib/modules/registry";
import { useWorkspace } from "@/components/cases/workspace";
import { recordsByFile } from "@/components/cases/useScopeAccounts";
import { useCaseShell } from "@/components/shell/caseShellContext";
import { lastLocation } from "@/components/shell/lastLocation";
import {
  AvailabilityState,
  Button,
  ButtonLink,
  DataTable,
  EvidenceRef,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import o from "./overview.module.css";

type ExhibitRow = {
  id: string;
  kind: string;
  file: string;
  items: number | null;
  accounts: number | null;
  state: string;
  sha: string;
  bytes: number | null;
  added: string | null;
  importer: string;
};

const KIND: Record<string, string> = {
  message: "Messages",
  record: "Records",
  image: "Image",
  document: "Document",
  video: "Video",
  audio: "Audio",
  unsupported: "Not parsed",
};
const STATE: Record<string, string> = {
  readable: "Readable",
  unsupported: "Not parsed",
  source_missing: "Source missing",
  source_inaccessible: "Source inaccessible",
  source_changed: "Source changed",
  source_unreadable: "Source unreadable",
};
const PENDING = ["not_started", "reopened", "opening_originals", "interpretation_shown"];

function bytesText(n: number | null): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

function useHistory(caseId: string, epoch: number) {
  const [state, setState] = useState<{ kind: "loading" } | { kind: "ready"; events: CaseEvent[] } | { kind: "error" }>({ kind: "loading" });
  useEffect(() => {
    let live = true;
    api
      .getCaseHistory(caseId)
      .then((h) => live && setState({ kind: "ready", events: [...h.events].reverse() }))
      .catch(() => live && setState({ kind: "error" }));
    return () => {
      live = false;
    };
  }, [caseId, epoch]);
  return state;
}

function useLeadCounts(caseId: string, epoch: number) {
  const [n, setN] = useState<{ pending: number; total: number } | null>(null);
  useEffect(() => {
    let live = true;
    leadReviewsApi
      .list(caseId)
      .then((r) => live && setN({ pending: r.reviews.filter((x) => PENDING.includes(x.state)).length, total: r.reviews.length }))
      .catch(() => live && setN(null));
    return () => {
      live = false;
    };
  }, [caseId, epoch]);
  return n;
}

function Brief() {
  const w = useWorkspace();
  const { review } = useCaseShell();
  const k = w.caseData;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({ name: "", description: "" });
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    try {
      await api.updateCase(k.case_id, { name: draft.name.trim() || k.name, description: draft.description.trim() });
      setEditing(false);
      setError(null);
      await w.refresh();
    } catch {
      setError("The change could not be saved. Is the Ryuzaki service running?");
    }
  };
  return (
    <Panel
      title="Case brief"
      titleId="brief-h"
      help={<HelpTip title="Case brief">What the case asks, in your words. The name and description are the only free text kept with the case record here.</HelpTip>}
      actions={
        !review.active &&
        !editing && (
          <Button
            variant="ghost"
            small
            icon="edit"
            onClick={() => {
              setDraft({ name: k.name, description: k.description });
              setEditing(true);
            }}
          >
            Edit
          </Button>
        )
      }
    >
      {editing ? (
        <form
          className={o.form}
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <label className={u.field}>
            Name
            <input className={u.input} aria-label="Case name" value={draft.name} maxLength={200} onChange={(e) => setDraft({ ...draft, name: e.target.value })} autoFocus />
          </label>
          <label className={u.field}>
            Description
            <textarea
              aria-label="Description"
              value={draft.description}
              maxLength={500}
              rows={3}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </label>
          {error && (
            <p className={o.error} role="alert">
              {error}
            </p>
          )}
          <div className={o.formActions}>
            <Button type="submit" variant="primary" small>
              Save
            </Button>
            <Button small onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <>
          <p className={k.description ? o.desc : `${o.desc} ${o.none}`}>{k.description || "No description."}</p>
          <Facts
            className={o.facts}
            items={[
              ["Case", <EvidenceRef key="id" value={k.case_id} compact />],
              ["Created", <Timestamp key="c" value={k.created_at} />],
              ["Last change", <Timestamp key="u" value={k.updated_at} />],
              [
                "Kept until",
                <span key="d">
                  <Timestamp value={k.delete_after} style="date" /> <span className={o.none}>({k.retention_days} days retention)</span>
                </span>,
              ],
            ]}
          />
        </>
      )}
    </Panel>
  );
}

function Progress({ leads }: { leads: { pending: number; total: number } | null }) {
  const w = useWorkspace();
  const { review, base } = useCaseShell();
  const k = w.caseData;
  const questions = new Set(k.comparisons.map((c) => `${c.questioned.file_id}:${c.questioned.account}`)).size;
  const exhibits = w.manifest?.exhibits.length ?? k.files.length;
  const items: [string, number, string | null][] = [
    ["Exhibits", exhibits, exhibits ? null : "Add exhibits from Evidence"],
    ["Linked accounts", k.links.length, null],
    ["Questions", questions, null],
    ["Comparisons", k.comparisons.length, k.comparisons.length ? null : "Run one from Analysis > Authorship"],
  ];
  return (
    <Panel title="Progress" titleId="progress-h">
      <ol className={o.progress} aria-label="Work done on this case">
        {items.map(([name, n, hint]) => (
          <li key={name}>
            <span className={o.progressName}>{name}</span>
            <span className={o.progressNum}>{n}</span>
            {hint && <span className={o.progressHint}>{hint}</span>}
          </li>
        ))}
      </ol>
      <div className={o.subhead}>Pending review</div>
      <ul className={o.plain}>
        <li>
          {review.active ? (
            <>
              Review session in progress: stage {review.active.current_stage + 1} of {review.active.n_stages}
            </>
          ) : (
            <span className={o.none}>No review session in progress</span>
          )}
        </li>
        <li>
          {leads === null && <span className={o.none}>Lead reviews unavailable</span>}
          {leads !== null && leads.pending > 0 && (
            <a href={`${base}#leads`} className={u.link}>
              {leads.pending} {leads.pending === 1 ? "lead" : "leads"} awaiting review
            </a>
          )}
          {leads !== null && leads.pending === 0 && <span className={o.none}>No leads awaiting review</span>}
        </li>
      </ul>
    </Panel>
  );
}

function Resume() {
  const w = useWorkspace();
  const { base } = useCaseShell();
  const [last, setLast] = useState<string | null>(null);
  useEffect(() => setLast(lastLocation(w.caseData.case_id)), [w.caseData.case_id]);
  const lastDef = useMemo(() => {
    if (!last) return null;
    const d = moduleForLocation(parseCaseHash(last));
    return d.id === "overview" ? null : d;
  }, [last]);
  const nav = useModuleNavigation();
  const links = ["evidence", "timeline", "authorship", "hypotheses"]
    .map((id) => moduleById(id))
    .filter((m): m is ModuleDef => !!m && m.available === true);
  return (
    <Panel title="Resume" titleId="resume-h">
      <ul className={`${o.plain} ${o.links}`}>
        {lastDef && last && (
          <li>
            <a href={`${base}${last}`} className={o.resumeMain}>
              Continue in {lastDef.label}
            </a>
            <span className={o.none}>Where you left off in this browser</span>
          </li>
        )}
        {links.map((m) => (
          <li key={m.id}>
            <a
              href={nav.hrefFor(m)}
              className={u.link}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                e.preventDefault();
                nav.open(m);
              }}
            >
              {m.label}
            </a>
            <span className={o.none}>{m.summary}</span>
          </li>
        ))}
        <li>
          <a href={`/workspace?case=${w.caseData.case_id}`} className={u.link}>
            Case record
          </a>
          <span className={o.none}>Notes, account links, history and file details (detailed case workspace)</span>
        </li>
      </ul>
    </Panel>
  );
}

function Exhibits() {
  const w = useWorkspace();
  const k = w.caseData;
  const [active, setActive] = useState<string | null>(null);
  const files = new Map(k.files.map((f) => [f.file_id, f]));
  // Message counts as the scope sidebar counts them (parsed records per exhibit).
  const records = useMemo(() => recordsByFile(w.accounts), [w.accounts]);
  const rows: ExhibitRow[] = useMemo(() => {
    // Every exhibit's file name, message or not (exhibit-files-v1 beside manifest-v1). A media
    // type is never shown in place of a name: an exhibit without one reads "Not recorded".
    const names = new Map((w.manifest?.exhibit_files?.files ?? []).map((e) => [e.file_id, e.filename]));
    const fromManifest = (x: ManifestExhibit): ExhibitRow => {
      const f = files.get(x.source.file_id);
      return {
        id: x.source.file_id,
        kind: x.artifact_kind,
        file: f?.filename ?? names.get(x.source.file_id) ?? "",
        items: x.artifact_kind === "message" ? (records?.get(x.source.file_id) ?? f?.preview.n_messages ?? x.n_artifacts ?? null) : (x.n_artifacts ?? null),
        accounts: f ? f.preview.speakers.length : null,
        state: x.state,
        sha: x.source.file_sha256,
        bytes: x.n_bytes,
        added: f?.added_at ?? null,
        importer: x.source.importer,
      };
    };
    if (w.manifest) return w.manifest.exhibits.map(fromManifest);
    return k.files.map((f) => ({
      id: f.file_id,
      kind: "message",
      file: f.filename,
      items: records?.get(f.file_id) ?? f.preview.n_messages,
      accounts: f.preview.speakers.length,
      state: "readable",
      sha: "",
      bytes: null,
      added: f.added_at,
      importer: f.preview.format,
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [w.manifest, k.files, records]);
  const num = (id: string) => Number(id.slice(1));
  const cols: Column<ExhibitRow>[] = [
    { id: "id", header: "Exhibit", cell: (r) => r.id, sortValue: (r) => num(r.id), width: "76px", mono: true },
    { id: "file", header: "File", cell: (r) => r.file || <span className={o.none}>Not recorded</span>, sortValue: (r) => r.file, nowrap: true },
    { id: "kind", header: "Type", cell: (r) => KIND[r.kind] ?? r.kind, sortValue: (r) => r.kind, width: "110px" },
    { id: "items", header: "Items", cell: (r) => (r.items == null ? "" : r.items.toLocaleString("en-GB")), sortValue: (r) => r.items, align: "end", width: "84px" },
    { id: "accounts", header: "Accounts", cell: (r) => (r.accounts == null ? "" : r.accounts), sortValue: (r) => r.accounts, align: "end", width: "92px" },
    { id: "state", header: "Source", cell: (r) => STATE[r.state] ?? r.state, sortValue: (r) => r.state, width: "132px", nowrap: true },
  ];
  const sel = rows.find((r) => r.id === active) ?? null;
  const base = `/case/${k.case_id}`;
  const evidenceHref = (id: string) => `${base}${caseHash({ tab: "evidence", scope: { ...w.loc.scope, fileIds: [id], accountRefs: [] }, params: {} })}`;
  return (
    <Panel
      title="Exhibits"
      titleId="exhibits-h"
      meta={`${rows.length}`}
      help={<HelpTip title="Exhibits">Every exhibit of the case, message or not. Select one to see its source facts; Open original shows it in Evidence through the audited views.</HelpTip>}
      flush
    >
      <DataTable
        caption="Exhibits in this case"
        hideCaption
        columns={cols}
        rows={rows}
        rowKey={(r) => r.id}
        defaultSort={{ column: "id", dir: "asc" }}
        activeKey={active}
        onActiveChange={(key) => setActive(key)}
        onOpen={(r) => w.go({ tab: "evidence", scope: { fileIds: [r.id], accountRefs: [] } }, true)}
        rowLabel={(r) => `${r.id} ${r.file}`}
        empty={
          <AvailabilityState kind="empty" title="No exhibits yet" inline>
            Add exhibits from Evidence (Add exhibit in the filters column).
          </AvailabilityState>
        }
        data-testid="overview-exhibits"
      />
      {sel && (
        <Inspector
          title={`Exhibit ${sel.id}`}
          subtitle={KIND[sel.kind] ?? sel.kind}
          onClose={() => setActive(null)}
        >
          <InspectorSection title="Reference">
            <EvidenceRef value={sel.id} label={sel.file || undefined} openHref={evidenceHref(sel.id)} />
          </InspectorSection>
          <InspectorSection title="Source">
            <Facts
              items={[
                ["Type", KIND[sel.kind] ?? sel.kind],
                ["Source", STATE[sel.state] ?? sel.state],
                ["Reader", sel.importer],
                ...(sel.bytes != null ? ([["Size", bytesText(sel.bytes)]] as [string, string][]) : []),
                ...(sel.sha ? ([["SHA-256", <span key="sha" className={u.mono} style={{ overflowWrap: "anywhere" }}>{sel.sha}</span>]] as [string, React.ReactNode][]) : []),
                ...(sel.added ? ([["Added", <Timestamp key="a" value={sel.added} />]] as [string, React.ReactNode][]) : []),
                ...(sel.items != null ? ([["Items", sel.items.toLocaleString("en-GB")]] as [string, string][]) : []),
                ...(sel.accounts != null ? ([["Accounts", String(sel.accounts)]] as [string, string][]) : []),
              ]}
            />
          </InspectorSection>
          <InspectorSection title="Open in">
            <div className={o.inlineActions}>
              <ButtonLink href={evidenceHref(sel.id)} small icon="evidence">
                Evidence
              </ButtonLink>
              <ButtonLink href={`${base}${caseHash({ tab: "timeline", scope: { ...w.loc.scope, fileIds: [sel.id], accountRefs: [] }, params: {} })}`} small icon="timeline">
                Timeline
              </ButtonLink>
            </div>
          </InspectorSection>
        </Inspector>
      )}
    </Panel>
  );
}

function Activity() {
  const w = useWorkspace();
  const { review } = useCaseShell();
  const h = useHistory(w.caseData.case_id, w.epoch);
  type Row = CaseEvent;
  const cols: Column<Row>[] = [
    { id: "time", header: "Time", cell: (e) => <Timestamp value={e.time} />, sortValue: (e) => e.time, width: "190px", nowrap: true },
    { id: "what", header: "Activity", cell: (e) => describeEvent(e) },
    { id: "ex", header: "Exhibit", cell: (e) => e.file_id ?? "", width: "84px", mono: true },
  ];
  return (
    <Panel
      title="Recent activity"
      titleId="activity-h"
      meta={h.kind === "ready" ? `latest ${Math.min(12, h.events.length)} of ${h.events.length}` : undefined}
      help={<HelpTip title="Recent activity">The newest entries of the case history (the audited record of what was done). Ids and counts only.</HelpTip>}
      flush
    >
      {review.active && (
        <div className={o.pad}>
          <AvailabilityState kind="unavailable" title="Withheld during the review session" inline>
            The case history can name prior analyses and exhibits not yet released. It returns when the session ends.
          </AvailabilityState>
        </div>
      )}
      {!review.active && h.kind === "loading" && <p className={o.pad}>Reading the case history…</p>}
      {!review.active && h.kind === "error" && (
        <div className={o.pad}>
          <AvailabilityState kind="unavailable" title="History unavailable" inline>
            The case history could not be read (it is withheld during a review session, or the service is not answering).
          </AvailabilityState>
        </div>
      )}
      {!review.active && h.kind === "ready" && (
        <DataTable
          caption="Recent case activity, newest first"
          hideCaption
          columns={cols}
          rows={h.events.slice(0, 12)}
          rowKey={(e) => String(e.seq)}
          empty="Nothing recorded yet."
        />
      )}
    </Panel>
  );
}

export default function CaseOverview() {
  const w = useWorkspace();
  const leads = useLeadCounts(w.caseData.case_id, w.epoch);
  return (
    <div className={o.container}>
    <div className={o.grid} data-testid="case-overview">
      <div className={o.main}>
        <Brief />
        <Exhibits />
        <Activity />
      </div>
      <div className={o.side}>
        <Progress leads={leads} />
        <Resume />
      </div>
    </div>
    </div>
  );
}
