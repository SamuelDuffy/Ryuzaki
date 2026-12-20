"use client";

// Findings > Findings: the investigator's findings (statement, supporting source refs, rationale,
// uncertainty, open questions), the list beside the draft. References come from the records you
// bookmarked in Evidence, or from a lead you verified and promoted (Leads > Write the finding,
// `ld`); each opens the exact record in Evidence. Saves carry the revision you edited (409 on a
// conflict). The statements are your text: kept with the case, never in the URL, logs or trail.
import { useCallback, useEffect, useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import { artifactsApi, type ArtifactRef } from "@/lib/api/artifacts";
import {
  entriesOf,
  findingsApi,
  type CaseFindingIn,
  type CaseFindingOut,
} from "@/lib/api/findings";
import { leadReviewsApi, type LeadReviewOut } from "@/lib/api/leadReviews";
import { useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  Button,
  DataTable,
  EvidenceRef,
  FilterBar,
  HelpTip,
  Panel,
  Timestamp,
  useShortcuts,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { refId, refKey, refLabel, refParams, REF_STATUS } from "./refs";
import type { ArtifactRef as Ref } from "@/lib/api/artifacts";
import f from "./findings.module.css";

const EMPTY: CaseFindingIn = {
  statement: "",
  rationale: "",
  uncertainty: "",
  open_questions: "",
  refs: [],
  from_lead_review: null,
};
type Draft = { id: string | null; revision: number; body: CaseFindingIn };

const firstLine = (s: string) => (s.length > 140 ? `${s.slice(0, 140)}…` : s);

function staleCount(x: CaseFindingOut) {
  return x.sources.filter((s) => s.status !== "ok").length;
}

function Picker({
  caseId,
  have,
  onAdd,
}: {
  caseId: string;
  have: Set<string>;
  onAdd: (r: ArtifactRef) => void;
}) {
  const [rows, setRows] = useState<ArtifactRef[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    artifactsApi
      .page(caseId, { bookmarked: true, limit: 200 })
      .then((p) => live && setRows(p.rows.map((r) => r.ref)))
      .catch(
        (e: unknown) =>
          live &&
          setError(errorText(e, "The bookmarked records could not be read.")),
      );
    return () => {
      live = false;
    };
  }, [caseId]);
  if (error) return <p className={f.error}>{error}</p>;
  if (!rows) return <p className={u.muted}>Reading your bookmarks…</p>;
  const left = rows.filter((r) => !have.has(refKey(r)));
  if (!rows.length)
    return (
      <AvailabilityState kind="empty" title="No bookmarked records" inline>
        Bookmark the records that support the finding in Evidence, then add them
        here.
      </AvailabilityState>
    );
  return (
    <ul className={f.refList} aria-label="Bookmarked records">
      {left.map((r) => (
        <li key={refKey(r)}>
          <span className={u.mono}>{refLabel(r)}</span>
          <Button
            small
            icon="plus"
            onClick={() => onAdd(r)}
            aria-label={`Add ${refLabel(r)}`}
          >
            Add
          </Button>
        </li>
      ))}
      {!left.length && (
        <li className={u.muted}>Every bookmarked record is already cited.</li>
      )}
    </ul>
  );
}

function useOpenRef() {
  const w = useWorkspace();
  return (r: Ref) =>
    w.go(
      { tab: "evidence", scope: { fileIds: [r.file_id] }, merge: refParams(r) },
      true,
    );
}

function Editor({
  draft,
  caseId,
  statuses,
  busy,
  onSave,
  onCancel,
  onDelete,
}: {
  draft: Draft;
  caseId: string;
  statuses: Map<string, string>;
  busy: boolean;
  onSave: (d: Draft) => void;
  onCancel: () => void;
  onDelete?: () => void;
}) {
  const w = useWorkspace();
  const openRef = useOpenRef();
  const [d, setD] = useState(draft.body);
  const [picking, setPicking] = useState(false);
  const set = (k: keyof CaseFindingIn) => (e: { target: { value: string } }) =>
    setD({ ...d, [k]: e.target.value });
  const have = useMemo(() => new Set(d.refs.map(refKey)), [d.refs]);
  const ok = !!(
    d.statement.trim() &&
    d.rationale.trim() &&
    d.uncertainty.trim() &&
    d.refs.length
  );
  return (
    <form
      className={f.form}
      aria-label={draft.id ? "Edit finding" : "New finding"}
      onSubmit={(e) => {
        e.preventDefault();
        if (ok) onSave({ ...draft, body: d });
      }}
    >
      <label className={u.field}>
        Statement
        <textarea
          className={u.input}
          rows={3}
          maxLength={2000}
          value={d.statement}
          onChange={set("statement")}
          autoFocus
        />
      </label>
      <label className={u.field}>
        Rationale{" "}
        <span className={f.hint}>why the references support the statement</span>
        <textarea
          className={u.input}
          rows={3}
          maxLength={4000}
          value={d.rationale}
          onChange={set("rationale")}
        />
      </label>
      <label className={u.field}>
        Uncertainty{" "}
        <span className={f.hint}>
          alternatives not excluded, gaps, assumptions
        </span>
        <textarea
          className={u.input}
          rows={2}
          maxLength={2000}
          value={d.uncertainty}
          onChange={set("uncertainty")}
        />
      </label>
      <label className={u.field}>
        Open questions <span className={f.hint}>optional</span>
        <textarea
          className={u.input}
          rows={2}
          maxLength={2000}
          value={d.open_questions}
          onChange={set("open_questions")}
        />
      </label>
      <div>
        <p className={f.label}>Supporting references ({d.refs.length})</p>
        {d.from_lead_review && (
          <p className={f.note}>
            Started from a lead you verified and promoted (its cited originals
            are listed).
          </p>
        )}
        {d.refs.length ? (
          <ul className={f.refList} aria-label="Supporting references">
            {d.refs.map((r) => {
              const st = statuses.get(refKey(r));
              return (
                <li key={refKey(r)}>
                  <EvidenceRef
                    value={refId(r)}
                    label={refLabel(r)}
                    onOpen={() => openRef(r)}
                    compact
                  />
                  {st && st !== "ok" && (
                    <span className={f.warnText}>{REF_STATUS[st] ?? st}</span>
                  )}
                  <Button
                    small
                    variant="ghost"
                    icon="close"
                    label={`Remove ${refLabel(r)}`}
                    onClick={() =>
                      setD({
                        ...d,
                        refs: d.refs.filter((x) => refKey(x) !== refKey(r)),
                      })
                    }
                  />
                </li>
              );
            })}
          </ul>
        ) : (
          <p className={u.muted}>
            No reference yet: a finding needs at least one.
          </p>
        )}
        <div className={f.actions} style={{ marginTop: 8 }}>
          <Button
            small
            icon={picking ? "close" : "plus"}
            onClick={() => setPicking((x) => !x)}
            aria-expanded={picking}
          >
            {picking ? "Done adding" : "Add from bookmarks"}
          </Button>
          <Button
            small
            variant="ghost"
            icon="evidence"
            onClick={() => w.go({ tab: "evidence", params: { bm: "1" } }, true)}
          >
            Bookmark in Evidence
          </Button>
        </div>
        {picking && (
          <div style={{ marginTop: 8 }}>
            <Picker
              caseId={caseId}
              have={have}
              onAdd={(r) => setD((x) => ({ ...x, refs: [...x.refs, r] }))}
            />
          </div>
        )}
      </div>
      <div className={f.actions}>
        <Button type="submit" variant="primary" disabled={!ok || busy}>
          {draft.id ? "Save finding" : "Record finding"}
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        {onDelete && (
          <Button
            variant="danger"
            style={{ marginLeft: "auto" }}
            disabled={busy}
            onClick={onDelete}
          >
            Delete finding
          </Button>
        )}
      </div>
    </form>
  );
}

function Detail({ x, onEdit }: { x: CaseFindingOut; onEdit: () => void }) {
  const openRef = useOpenRef();
  const st = new Map(x.sources.map((s) => [s.artifact_id, s.status]));
  return (
    <div className={f.steps} data-testid="finding-detail">
      <div>
        <p className={f.label}>Statement</p>
        <p className={f.prose}>{x.finding.statement}</p>
      </div>
      <div>
        <p className={f.label}>Rationale</p>
        <p className={f.prose}>{x.finding.rationale}</p>
      </div>
      <div>
        <p className={f.label}>Uncertainty</p>
        <p className={f.prose}>{x.finding.uncertainty}</p>
      </div>
      {x.finding.open_questions && (
        <div>
          <p className={f.label}>Open questions</p>
          <p className={f.prose}>{x.finding.open_questions}</p>
        </div>
      )}
      <div>
        <p className={f.label}>
          Supporting references ({x.finding.refs.length})
        </p>
        <ul className={f.refList} aria-label="Supporting references">
          {x.finding.refs.map((r, i) => {
            const s =
              st.get(x.sources[i]?.artifact_id ?? "") ?? x.sources[i]?.status;
            return (
              <li key={refKey(r)}>
                <EvidenceRef
                  value={refId(r)}
                  label={refLabel(r)}
                  onOpen={s === "ok" || !s ? () => openRef(r) : undefined}
                  compact
                />
                <span className={s === "ok" ? u.muted : f.warnText}>
                  {REF_STATUS[s ?? "ok"] ?? s}
                </span>
              </li>
            );
          })}
        </ul>
      </div>
      <p className={u.muted}>
        Revision {x.revision} · saved <Timestamp value={x.saved_at} />
        {x.finding.from_lead_review && " · started from a promoted lead"}
      </p>
      <div className={f.actions}>
        <Button icon="edit" onClick={onEdit}>
          Edit finding
        </Button>
      </div>
    </div>
  );
}

export default function FindingsView() {
  const w = useWorkspace();
  const { review } = useCaseShell();
  const caseId = w.caseData.case_id;
  const open = w.loc.params.fd ?? null;
  const fromLead = w.loc.params.ld ?? null;
  const [list, setList] = useState<CaseFindingOut[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [q, setQ] = useState("");

  const load = useCallback(
    () =>
      findingsApi
        .list(caseId)
        .then((r) => setList(r.findings))
        .catch((e: unknown) =>
          setError(errorText(e, "The findings could not be read.")),
        ),
    [caseId],
  );
  useEffect(() => {
    if (review.active) return;
    void load();
  }, [load, w.epoch, review.active]);

  // Leads > Write the finding: a draft with the promoted lead's cited originals.
  useEffect(() => {
    if (!fromLead || review.active) return;
    let live = true;
    leadReviewsApi
      .list(caseId)
      .then((r) => {
        const lr: LeadReviewOut | undefined = r.reviews.find(
          (x) => x.review_id === fromLead,
        );
        if (!live) return;
        if (!lr || lr.state !== "promoted") {
          setError(
            "That lead is not promoted now: a finding can start from a lead only after you verify and promote it.",
          );
        } else {
          setDraft({
            id: null,
            revision: 0,
            body: {
              ...EMPTY,
              refs: lr.originals
                .filter((o) => o.status === "ok")
                .map((o) => o.ref),
              from_lead_review: lr.review_id,
            },
          });
        }
        w.go({ merge: { ld: "" } });
      })
      .catch(
        (e: unknown) =>
          live && setError(errorText(e, "The lead could not be read.")),
      );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromLead, caseId, review.active]);

  const shortcuts = useMemo(
    () => [
      {
        keys: "n",
        label: "New finding",
        group: "Findings",
        run: () => setDraft({ id: null, revision: 0, body: EMPTY }),
      },
    ],
    [],
  );
  useShortcuts(shortcuts);

  if (review.active)
    return (
      <AvailabilityState
        kind="unavailable"
        title="Findings are withheld during the review session"
      >
        A finding can name material the session has not released. End or
        complete the session to read and write findings.
      </AvailabilityState>
    );

  const save = async (d: Draft) => {
    setBusy(true);
    setError("");
    try {
      const out = d.id
        ? await findingsApi.save(caseId, d.id, d.revision, d.body)
        : await findingsApi.create(caseId, d.body);
      setDraft(null);
      await load();
      w.go({ merge: { fd: out.finding.finding_id } });
      w.setNote(d.id ? "Finding saved." : "Finding recorded.");
    } catch (e) {
      setError(errorText(e, "The finding could not be saved."));
    } finally {
      setBusy(false);
    }
  };
  const remove = async (x: CaseFindingOut) => {
    if (
      !window.confirm(
        "Delete this finding? The deletion is recorded in the case history.",
      )
    )
      return;
    setBusy(true);
    setError("");
    try {
      await findingsApi.remove(caseId, x.finding.finding_id, x.revision);
      setDraft(null);
      w.go({ merge: { fd: "" } });
      await load();
    } catch (e) {
      setError(errorText(e, "The finding could not be deleted."));
    } finally {
      setBusy(false);
    }
  };

  const rows = (list ?? []).filter(
    (x) =>
      !q ||
      `${x.finding.statement} ${x.finding.rationale}`
        .toLowerCase()
        .includes(q.toLowerCase()),
  );
  const selected =
    (list ?? []).find((x) => x.finding.finding_id === open) ?? null;
  const editing =
    draft && (draft.id === null || draft.id === selected?.finding.finding_id)
      ? draft
      : null;
  const statuses = new Map<string, string>();
  if (selected)
    selected.finding.refs.forEach((r, i) =>
      statuses.set(refKey(r), selected.sources[i]?.status ?? "ok"),
    );

  let paneTitle = "Finding";
  if (editing) paneTitle = editing.id ? "Edit finding" : "New finding";
  else if (selected)
    paneTitle = `Finding ${(list ?? []).indexOf(selected) + 1}`;
  let pane: React.ReactNode = (
    <AvailabilityState
      kind="empty"
      title="Select a finding, or start a new one"
      inline
    >
      A finding states what the evidence shows, cites the records, and says what
      remains uncertain.
    </AvailabilityState>
  );
  if (editing)
    pane = (
      <Editor
        key={editing.id ?? "new"}
        draft={editing}
        caseId={caseId}
        statuses={statuses}
        busy={busy}
        onSave={(d) => void save(d)}
        onCancel={() => setDraft(null)}
        onDelete={
          editing.id && selected ? () => void remove(selected) : undefined
        }
      />
    );
  else if (selected)
    pane = (
      <Detail
        x={selected}
        onEdit={() =>
          setDraft({
            id: selected.finding.finding_id,
            revision: selected.revision,
            body: entriesOf(selected.finding),
          })
        }
      />
    );

  const cols: Column<CaseFindingOut>[] = [
    {
      id: "n",
      header: "#",
      cell: (x) => (list ?? []).indexOf(x) + 1,
      align: "end",
      width: "44px",
      sortValue: (x) => (list ?? []).indexOf(x),
    },
    {
      id: "s",
      header: "Statement",
      cell: (x) => firstLine(x.finding.statement),
    },
    {
      id: "refs",
      header: "References",
      cell: (x) => (
        <>
          {x.finding.refs.length}
          {staleCount(x) > 0 && (
            <span className={f.warnText}> · {staleCount(x)} not resolving</span>
          )}
        </>
      ),
      align: "end",
      width: "120px",
    },
    {
      id: "saved",
      header: "Saved",
      cell: (x) => <Timestamp value={x.saved_at} />,
      sortValue: (x) => x.saved_at,
      nowrap: true,
      width: "170px",
    },
  ];

  return (
    <div className={`${f.container} ${f.stack}`}>
      {error && (
        <AvailabilityState kind="error" title="Findings could not be updated">
          {error}
        </AvailabilityState>
      )}
      <div className={f.split}>
        <Panel
          title="Findings"
          titleId="findings-h"
          meta={list ? `${list.length}` : undefined}
          help={
            <HelpTip title="Findings">
              Each finding is your statement with the source references that
              support it, your rationale and the uncertainty you record. Nothing
              here is computed. References are records of this case; a reference
              that stops resolving is shown, not removed.
            </HelpTip>
          }
          actions={
            <Button
              small
              variant="primary"
              icon="plus"
              onClick={() => setDraft({ id: null, revision: 0, body: EMPTY })}
            >
              New finding
            </Button>
          }
          flush
        >
          <FilterBar
            query={q}
            onQuery={setQ}
            placeholder="Filter findings"
            queryLabel="Filter the findings"
            count={list ? `${rows.length} of ${list.length}` : undefined}
            active={!!q}
            onReset={() => setQ("")}
          />
          {list ? (
            <DataTable
              caption="Findings of this case"
              hideCaption
              columns={cols}
              rows={rows}
              rowKey={(x) => x.finding.finding_id}
              rowAttrs={(x) => ({ "data-finding": x.finding.finding_id })}
              activeKey={open}
              onActiveChange={(k) => {
                if (draft && draft.id !== k) setDraft(null);
                w.go({ merge: { fd: k ?? "" } });
              }}
              empty={
                <AvailabilityState kind="empty" title="No finding yet" inline>
                  Record a finding from the records you bookmarked, or from a
                  lead you verified.
                </AvailabilityState>
              }
              data-testid="findings-table"
            />
          ) : (
            <p className={f.pad}>Reading the findings…</p>
          )}
        </Panel>
        <Panel
          title={paneTitle}
          titleId="finding-draft-h"
          actions={
            <Button
              small
              variant="ghost"
              icon="reports"
              onClick={() => w.go({ tab: "reports", params: {} }, true)}
            >
              Report preview
            </Button>
          }
        >
          {pane}
        </Panel>
      </div>
    </div>
  );
}
