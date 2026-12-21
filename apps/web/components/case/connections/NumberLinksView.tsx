"use client";

// Connections > Number links (gap 11): reviewed number-to-alias links. A proposal names one number
// as a carrier export records it, the call record rows it rests on, one account of one message
// exhibit, an optional validity window and the examiner's rationale. It is not an assertion until
// confirmed, and confirming merges nothing: the number and the alias stay two identities, other
// links for the same number (shared or recycled) and same-named accounts in other exhibits are
// listed as controls, never resolved. Revoking keeps both identities and the history, moves the
// link out of the current table, and marks every earlier export that held it invalidated.
import { useEffect, useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import { artifactParam } from "@/lib/api/artifacts";
import { cdrApi, type CdrEventRow, type CdrEventsResponse } from "@/lib/api/cdr";
import { numberLinksApi, type NumberLink, type NumberLinkExport, type NumberLinksResponse, type ProposeBody, type RevokeReason } from "@/lib/api/numberLinks";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, Facts, HelpTip, Inspector, InspectorSection, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Reading } from "../timeline/states";
import s from "../timeline/timeline.module.css";

const BASIS: Record<ProposeBody["rationale"]["basis"], string> = {
  subscriber_record: "Subscriber record in the case papers",
  contact_card: "Contact card",
  number_stated_in_chat: "Number stated in the alias's messages",
  call_and_message_timing: "Calls line up with messages",
  examiner_knowledge: "Examiner's own knowledge",
  other: "Other (say what in the note)",
};
const CONFIDENCE: Record<ProposeBody["rationale"]["confidence"], string> = { limited: "Limited", moderate: "Moderate", strong: "Strong" };
const STATUS: Record<NumberLink["status"], string> = {
  proposed: "Proposed: not an assertion",
  confirmed: "Confirmed: your assertion",
  rejected: "Rejected",
  revoked: "Revoked: no longer asserted",
};
const CONTROL: Record<string, string> = {
  shared_number: "Same number, another alias, overlapping window",
  recycled_number: "Same number, another alias, another window",
  same_label_other_exhibit: "Same name in another exhibit: another account, not covered",
  number_not_e164: "No E.164 form: never matched across cases",
  source_unresolved: "A source exhibit is no longer in the case",
};
const REVOKE: Record<RevokeReason, string> = {
  entered_in_error: "Entered in error",
  new_information: "New information",
  number_recycled: "Number recycled to another user",
  number_shared: "Number shared by several users",
  other: "Other",
};
const OP: Record<string, string> = { propose: "Proposed", confirm: "Confirmed", reject: "Rejected", revoke: "Revoked" };
const ROLE: Record<string, string> = { served: "served number", other_party: "other party" };

type Num = { key: string; compared: string; status: string; rows: { row: CdrEventRow; role: "served" | "other_party" }[] };

// The CDR normalizer's compared form (`CdrNumberKey`): E.164, else status and digits as written.
function keyOf(p: CdrEventRow["record"]["served"]): { compared: string; status: string } | null {
  if (!p) return null;
  if (p.e164) return { compared: p.e164, status: "e164" };
  return { compared: (p.digits ?? p.original.trim()).slice(0, 80), status: p.status };
}
const scopeText = (l: NumberLink) => (l.scope.valid_from || l.scope.valid_to ? `${l.scope.valid_from?.slice(0, 10) ?? "open"} to ${l.scope.valid_to?.slice(0, 10) ?? "open"} (UTC)` : "Not limited");
const controlText = (l: NumberLink) =>
  l.controls.map((c) => `${CONTROL[c.kind] ?? c.kind}${c.alias ? ` (${c.alias.file_id} ${c.alias.account})` : ""}${c.link_id ? ` [link ${c.link_id.slice(0, 8)}]` : ""}`);
const recIndex = (r: NumberLink["sources"][number]) => ("record_index" in r.ref.locator ? r.ref.locator.record_index : 0);

function numbersOf(rows: readonly CdrEventRow[]): Num[] {
  const out = new Map<string, Num>();
  for (const row of rows)
    for (const [p, role] of [
      [row.record.served, "served"],
      [row.record.other, "other_party"],
    ] as const) {
      const k = keyOf(p);
      if (!k) continue;
      const key = `${k.status}|${k.compared}`;
      const n = out.get(key) ?? { key, ...k, rows: [] };
      if (!n.rows.some((x) => x.row.artifact_id === row.artifact_id)) n.rows.push({ row, role });
      out.set(key, n);
    }
  return [...out.values()].sort((a, b) => a.compared.localeCompare(b.compared));
}

function Propose({ caseId, cdr, onDone }: { caseId: string; cdr: CdrEventsResponse; onDone: () => void }) {
  const w = useWorkspace();
  const numbers = useMemo(() => numbersOf(cdr.payload.rows), [cdr]);
  const aliases = useMemo(() => w.caseData.files.flatMap((f) => f.preview.speakers.map((sp) => ({ file_id: f.file_id, account: sp.speaker }))), [w.caseData.files]);
  const [num, setNum] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [alias, setAlias] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [basis, setBasis] = useState<ProposeBody["rationale"]["basis"]>("subscriber_record");
  const [confidence, setConfidence] = useState<ProposeBody["rationale"]["confidence"]>("moderate");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chosen = numbers.find((n) => n.key === num);
  const choose = (key: string) => {
    setNum(key);
    setPicked((numbers.find((n) => n.key === key)?.rows ?? []).slice(0, 50).map((x) => x.row.artifact_id));
  };
  const submit = async () => {
    const a = aliases[Number(alias)];
    if (!chosen || !a) return;
    setBusy(true);
    setError("");
    try {
      await numberLinksApi.propose(caseId, {
        alias: a,
        number: chosen.compared,
        sources: chosen.rows.filter((x) => picked.includes(x.row.artifact_id)).map((x) => x.row.ref),
        scope: { valid_from: from ? `${from}T00:00:00Z` : null, valid_to: to ? `${to}T00:00:00Z` : null },
        rationale: { basis, confidence, note: note.trim() || null },
      });
      setNum("");
      setPicked([]);
      setNote("");
      onDone();
    } catch (err) {
      setError(errorText(err, "The link could not be proposed."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className={s.pad}
      aria-label="Propose a number-to-alias link"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className={s.form} style={{ padding: 0 }}>
        <label className={u.field}>
          Number (as compared)
          <select className={u.input} value={num} onChange={(e) => choose(e.target.value)} disabled={busy}>
            <option value="">Choose a number</option>
            {numbers.map((n) => (
              <option key={n.key} value={n.key}>
                {n.compared} ({n.status === "e164" ? "E.164" : "no E.164 form"}, {n.rows.length} rows)
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Alias (exhibit and account)
          <select className={u.input} value={alias} onChange={(e) => setAlias(e.target.value)} disabled={busy}>
            <option value="">Choose an account</option>
            {aliases.map((a, i) => (
              <option key={`${a.file_id}|${a.account}`} value={String(i)}>
                {a.file_id} · {a.account}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Valid from (UTC day)
          <input className={u.input} type="date" value={from} onChange={(e) => setFrom(e.target.value)} disabled={busy} />
        </label>
        <label className={u.field}>
          Valid until (UTC day, not included)
          <input className={u.input} type="date" value={to} onChange={(e) => setTo(e.target.value)} disabled={busy} />
        </label>
        <label className={u.field}>
          Basis
          <select className={u.input} value={basis} onChange={(e) => setBasis(e.target.value as typeof basis)} disabled={busy}>
            {Object.entries(BASIS).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Your confidence
          <select className={u.input} value={confidence} onChange={(e) => setConfidence(e.target.value as typeof confidence)} disabled={busy}>
            {Object.entries(CONFIDENCE).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
      </div>
      {chosen && (
        <fieldset className={s.noteInline} style={{ border: 0, padding: 0, margin: 0 }}>
          <legend>Cited call records ({picked.length} of {chosen.rows.length})</legend>
          {chosen.rows.slice(0, 50).map(({ row, role }) => (
            <label key={row.artifact_id} style={{ display: "block" }}>
              <input
                type="checkbox"
                checked={picked.includes(row.artifact_id)}
                onChange={(e) => setPicked((p) => (e.target.checked ? [...p, row.artifact_id] : p.filter((x) => x !== row.artifact_id)))}
                disabled={busy}
              />{" "}
              {row.file_id} line {row.record.source_line} · {ROLE[role]} · {row.status === "normalized" ? "normalized" : "excluded row"}
            </label>
          ))}
        </fieldset>
      )}
      <label className={u.field}>
        Rationale note (kept with the case, never in the audit trail or an export)
        <textarea className={u.input} rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} />
      </label>
      <div className={s.actions}>
        <Button type="submit" variant="primary" small disabled={busy || !chosen || alias === "" || !picked.length}>
          Propose link
        </Button>
        <span className={s.noteInline}>A proposal is not an assertion. Nothing is merged.</span>
      </div>
      {error && (
        <span className={s.warnText} role="alert">
          {error}
        </span>
      )}
    </form>
  );
}

function Detail({ caseId, link, onChanged, onClose }: { caseId: string; link: NumberLink; onChanged: () => void; onClose: () => void }) {
  const [reason, setReason] = useState<RevokeReason>("new_information");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const act = async (op: "confirm" | "reject" | "revoke") => {
    setBusy(true);
    setError("");
    try {
      await numberLinksApi.decide(caseId, link.link_id, op === "revoke" ? { op, reason, note: note.trim() || null } : { op });
      setNote("");
      onChanged();
    } catch (err) {
      setError(errorText(err, "The decision could not be saved."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Inspector title={`${link.number.compared} and ${link.alias.file_id} ${link.alias.account}`} subtitle={STATUS[link.status]} onClose={onClose}>
      <InspectorSection title="Scope and rationale">
        <Facts
          items={[
            ["Status", STATUS[link.status]],
            ["Number", `${link.number.compared} (${link.number.status === "e164" ? "E.164" : "no E.164 form"})`],
            ["Alias", `${link.alias.account} in ${link.alias.file_id}`],
            ["Window", scopeText(link)],
            ["Basis", BASIS[link.rationale.basis]],
            ["Your confidence", `${CONFIDENCE[link.rationale.confidence]} (stated, not computed)`],
            ["Note", link.rationale.note ?? "none"],
            ["Link id", link.link_id],
          ]}
        />
      </InspectorSection>
      <InspectorSection title="Controls">
        {link.controls.length ? (
          <ul aria-label="Controls" className={s.noteInline}>
            {controlText(link).map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        ) : (
          <p className={s.noteInline}>No other link for this number and no same-named account elsewhere.</p>
        )}
      </InspectorSection>
      <InspectorSection title="Source records">
        <DataTable
          caption="Cited call records"
          columns={[
            { id: "row", header: "Row", cell: (r) => `${r.ref.file_id} record ${recIndex(r)}` },
            { id: "side", header: "Side", cell: (r) => ROLE[r.role] },
            { id: "w", header: "As written", cell: (r) => <span className={s.mono}>{r.written}</span> },
            {
              id: "open",
              header: "Source",
              cell: (r) => (
                <a href={`/case/${caseId}#evidence?f=${r.ref.file_id}&x=${artifactParam(r.ref)}`}>Open</a>
              ),
            },
          ]}
          rows={[...link.sources]}
          rowKey={(r) => `${r.ref.file_id}.${recIndex(r)}`}
        />
      </InspectorSection>
      <InspectorSection title="History">
        <DataTable
          caption="Link history"
          columns={[
            { id: "op", header: "Operation", cell: (o) => `${OP[o.op] ?? o.op}${o.reason ? `: ${REVOKE[o.reason]}` : ""}` },
            { id: "at", header: "When", cell: (o) => <Timestamp value={o.at} zone="UTC" />, nowrap: true },
            { id: "n", header: "Note", cell: (o) => o.note ?? "" },
          ]}
          rows={[...link.history]}
          rowKey={(o) => `${o.op}.${o.at}`}
        />
      </InspectorSection>
      {link.status === "proposed" && (
        <div className={s.actions}>
          <Button small variant="primary" disabled={busy} onClick={() => void act("confirm")}>
            Confirm link
          </Button>
          <Button small disabled={busy} onClick={() => void act("reject")}>
            Reject proposal
          </Button>
        </div>
      )}
      {link.status === "confirmed" && (
        <form
          className={s.pad}
          aria-label="Revoke this link"
          onSubmit={(e) => {
            e.preventDefault();
            void act("revoke");
          }}
        >
          <label className={u.field}>
            Reason
            <select className={u.input} value={reason} onChange={(e) => setReason(e.target.value as RevokeReason)} disabled={busy}>
              {Object.entries(REVOKE).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label className={u.field}>
            Revocation note
            <input className={u.input} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} />
          </label>
          <div className={s.actions}>
            <Button type="submit" small disabled={busy}>
              Revoke link
            </Button>
            <span className={s.noteInline}>Both identities and this history are kept; exports that hold the link become invalid.</span>
          </div>
        </form>
      )}
      {error && (
        <span className={s.warnText} role="alert">
          {error}
        </span>
      )}
    </Inspector>
  );
}

export default function NumberLinksView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const [cdr, setCdr] = useState<CdrEventsResponse | null>(null);
  const [data, setData] = useState<NumberLinksResponse | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [exported, setExported] = useState("");
  const hasCdr = (w.manifest?.exhibits ?? []).some((x) => x.source.importer === "carrier_cdr_csv");

  useEffect(() => {
    let live = true;
    setError("");
    numberLinksApi
      .list(caseId)
      .then((d) => live && setData(d))
      .catch((err) => live && setError(errorText(err, "The links could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, tick, w.epoch]);
  useEffect(() => {
    let live = true;
    if (!hasCdr) return;
    cdrApi
      .events(caseId, {})
      .then((d) => live && setCdr(d))
      .catch((err) => live && setError(errorText(err, "The call records could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, hasCdr, w.epoch]);

  const links = data?.links ?? [];
  const current = links.filter((l) => l.status === "proposed" || l.status === "confirmed");
  const withdrawn = links.filter((l) => l.status === "rejected" || l.status === "revoked");
  const sel = links.find((l) => l.link_id === open) ?? null;
  const exportNow = async () => {
    try {
      const doc = await numberLinksApi.exportDoc(caseId);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 1)], { type: "application/json" }));
      a.download = `number-links-${doc.export_id.slice(0, 8)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
      setExported(`Exported ${doc.links.length} confirmed link${doc.links.length === 1 ? "" : "s"}${doc.n_not_exported ? `; ${doc.n_not_exported} not confirmed, left out` : ""}.`);
      setTick((t) => t + 1);
    } catch (err) {
      setExported(errorText(err, "The export failed."));
    }
  };

  const cols: Column<NumberLink>[] = [
    { id: "num", header: "Number", cell: (l) => <span className={s.mono}>{l.number.compared}</span>, sortValue: (l) => l.number.compared },
    { id: "alias", header: "Alias", cell: (l) => `${l.alias.file_id} · ${l.alias.account}`, sortValue: (l) => `${l.alias.file_id}.${l.alias.account}` },
    { id: "scope", header: "Window", cell: scopeText },
    { id: "src", header: "Sources", cell: (l) => l.sources.length, align: "end", width: "80px" },
    { id: "basis", header: "Basis and confidence", cell: (l) => `${BASIS[l.rationale.basis]}; ${CONFIDENCE[l.rationale.confidence].toLowerCase()}` },
    { id: "status", header: "Status", cell: (l) => STATUS[l.status], sortValue: (l) => l.status },
    { id: "ctl", header: "Controls", cell: (l) => controlText(l).join("; ") || "none" },
  ];
  const exCols: Column<NumberLinkExport>[] = [
    { id: "id", header: "Export", cell: (x) => <span className={s.mono}>{x.export_id.slice(0, 12)}</span> },
    { id: "at", header: "Made", cell: (x) => <Timestamp value={x.at} zone="UTC" />, nowrap: true },
    { id: "n", header: "Links", cell: (x) => x.link_ids.length, align: "end" },
    { id: "st", header: "State", cell: (x) => (x.state === "current" ? "Current" : `Invalidated: link ${x.invalidated_by.map((i) => i.slice(0, 8)).join(", ")} no longer confirmed`) },
  ];

  return (
    <div className={s.view} data-testid="number-links">
      <Panel
        title="Propose a link"
        titleId="nl-propose-h"
        flush
        help={
          <HelpTip title="Number-to-alias links">
            A link says one number, as a carrier export records it, was used by one account. It cites the call record rows and your basis. It is your assertion only once you confirm
            it, and it never merges the number and the account or chains two links together.
          </HelpTip>
        }
      >
        {!hasCdr && (
          <AvailabilityState kind="empty" title="No carrier export in this case" inline>
            Add one under Call records first: a link must cite the rows that hold the number.
          </AvailabilityState>
        )}
        {hasCdr && !cdr && !error && <Reading />}
        {cdr && <Propose caseId={caseId} cdr={cdr} onDone={() => setTick((t) => t + 1)} />}
      </Panel>
      {error && (
        <AvailabilityState kind="error" title="The links could not be read." role="alert" inline>
          {error}
        </AvailabilityState>
      )}
      {data && (
        <>
          <Panel title="Number-to-alias links" titleId="nl-links-h" flush meta={`${current.filter((l) => l.status === "confirmed").length} confirmed, ${current.filter((l) => l.status === "proposed").length} proposed`}>
            <DataTable
              caption="Number-to-alias links"
              hideCaption
              columns={cols}
              rows={current}
              rowKey={(l) => l.link_id}
              activeKey={open}
              onActiveChange={(k) => setOpen(k)}
              rowAttrs={(l) => ({ "data-link": l.link_id, "data-status": l.status })}
              empty="No proposed or confirmed links."
            />
          </Panel>
          <Panel title="Rejected and revoked" titleId="nl-withdrawn-h" flush meta={`${withdrawn.length}`}>
            <DataTable
              caption="Rejected and revoked links"
              hideCaption
              columns={cols}
              rows={withdrawn}
              rowKey={(l) => l.link_id}
              activeKey={open}
              onActiveChange={(k) => setOpen(k)}
              rowAttrs={(l) => ({ "data-link": l.link_id, "data-status": l.status })}
              empty="None. Rejected and revoked links stay here with their history."
            />
          </Panel>
          <Panel title="Exports" titleId="nl-exports-h" flush meta={`${data.exports.length}`}>
            <div className={s.pad}>
              <div className={s.actions}>
                <Button small onClick={() => void exportNow()} disabled={!current.some((l) => l.status === "confirmed")}>
                  Export confirmed links
                </Button>
                {exported && (
                  <span className={s.noteInline} role="status">
                    {exported}
                  </span>
                )}
              </div>
              <DataTable caption="Earlier exports" columns={exCols} rows={[...data.exports]} rowKey={(x) => x.export_id} rowAttrs={(x) => ({ "data-export": x.export_id, "data-state": x.state })} empty="No export yet." />
            </div>
          </Panel>
        </>
      )}
      {sel && <Detail caseId={caseId} link={sel} onChanged={() => setTick((t) => t + 1)} onClose={() => setOpen(null)} />}
    </div>
  );
}
