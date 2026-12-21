"use client";

// Processing > Custody (LE01): every custody item of every case, one per row, with its holder,
// location and status. An item awaiting a receipt is listed first. The selected item opens in the
// inspector with its whole custody log (oldest first, corrections appended, nothing rewritten)
// and the next records: transfer, receipt and correction. Role labels are recorded, not
// authenticated. Deep link: /lab/custody?case=<id>&item=<C1>.
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api, errorText } from "@/lib/api/client";
import { artifactsApi } from "@/lib/api/artifacts";
import {
  CONDITION_LABEL,
  EVENT_LABEL,
  KIND_LABEL,
  REASON_LABEL,
  STATUS_LABEL,
  custodyApi,
  type CustodyEvent,
  type CustodyItemKind,
  type CustodyItemOut,
  type CustodyLog,
  type CustodyQueue,
  type CustodyQueueRow,
  type CustodyReason,
  type CustodyRole,
  type CustodyStatus,
  type ItemCondition,
} from "@/lib/api/custody";
import { labApi } from "@/lib/api/lab";
import type { CaseSummary } from "@/lib/api/types";
import { readPrefs } from "@/lib/prefs";
import {
  AvailabilityState,
  Button,
  DataTable,
  Facts,
  FilterBar,
  HelpTip,
  Icon,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  ViewHeader,
  useShortcuts,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, ExhibitLink, plural } from "./parts";

const key = (r: { case_id: string; item_id: string }) =>
  `${r.case_id}/${r.item_id}`;
const ROLES: [CustodyRole, string][] = [
  ["custodian", "Custodian"],
  ["examiner", "Examiner"],
  ["lab_manager", "Lab manager"],
];

function Options<T extends string>({ labels }: { labels: Record<T, string> }) {
  return (
    <>
      {(Object.keys(labels) as T[]).map((k) => (
        <option key={k} value={k}>
          {labels[k]}
        </option>
      ))}
    </>
  );
}

function RoleField({
  value,
  onChange,
}: {
  value: CustodyRole;
  onChange: (r: CustodyRole) => void;
}) {
  return (
    <label className={u.field}>
      Recorded as
      <select
        className={u.input}
        value={value}
        onChange={(e) => onChange(e.target.value as CustodyRole)}
      >
        {ROLES.map(([r, l]) => (
          <option key={r} value={r}>
            {l}
          </option>
        ))}
      </select>
    </label>
  );
}

const TONE: Record<CustodyStatus, string | undefined> = {
  awaiting_receipt: "danger",
  returned: "muted",
  in_custody: undefined,
};

export function StatusText({ status }: { status: CustodyStatus }) {
  return (
    <span className={g.state} data-tone={TONE[status]}>
      {status === "awaiting_receipt" && <Icon name="warning" size={13} />}
      {STATUS_LABEL[status]}
    </span>
  );
}

export function CustodyPage() {
  const [queue, setQueue] = useState<CustodyQueue | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState<CustodyStatus | "">("");
  const [query, setQuery] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [zone, setZone] = useState("UTC");

  const load = useCallback(async () => {
    try {
      setQueue(await custodyApi.queue());
      setError("");
    } catch {
      setError("Custody needs the Ryuzaki service running on this computer.");
    }
  }, []);
  useEffect(() => {
    setZone(readPrefs().zone);
    const p = new URLSearchParams(window.location.search);
    if (p.get("case") && p.get("item"))
      setActive(`${p.get("case")}/${p.get("item")}`);
    void load();
  }, [load]);
  useShortcuts(
    useMemo(
      () => [
        {
          keys: "n",
          label: "Register an item",
          group: "Custody",
          run: () => setCreating(true),
        },
      ],
      [],
    ),
  );

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (queue?.rows ?? []).filter(
      (r) =>
        (!status || r.status === status) &&
        (!q ||
          [
            r.item_id,
            r.case_name,
            r.description ?? "",
            r.holder ?? "",
            r.location ?? "",
          ].some((x) => x.toLowerCase().includes(q))),
    );
  }, [queue, status, query]);
  const sel = (queue?.rows ?? []).find((r) => key(r) === active) ?? null;

  const cols: Column<CustodyQueueRow>[] = [
    {
      id: "item",
      header: "Item",
      cell: (r) => <span className={g.mono}>{r.item_id}</span>,
      sortValue: (r) => r.item_id,
      width: "64px",
    },
    {
      id: "case",
      header: "Case",
      cell: (r) => <CaseLink caseId={r.case_id} name={r.case_name} />,
      sortValue: (r) => r.case_name,
      nowrap: true,
    },
    {
      id: "desc",
      header: "Description",
      cell: (r) =>
        r.blinded ? (
          <span className={g.muted}>Withheld during a review session</span>
        ) : (
          r.description
        ),
    },
    {
      id: "holder",
      header: "Holder",
      cell: (r) => r.holder ?? "",
      sortValue: (r) => r.holder ?? "",
    },
    {
      id: "loc",
      header: "Location",
      cell: (r) => r.location ?? "",
      sortValue: (r) => r.location ?? "",
    },
    {
      id: "status",
      header: "Status",
      cell: (r) => <StatusText status={r.status as CustodyStatus} />,
      sortValue: (r) => r.status,
      width: "170px",
    },
    {
      id: "last",
      header: "Last event",
      cell: (r) => <Timestamp value={r.last_event_at} zone={zone} />,
      sortValue: (r) => r.last_event_at,
      width: "190px",
    },
  ];

  return (
    <main id="main" className={g.page}>
      <Crumbs
        trail={[{ label: "Processing", href: "/lab" }, { label: "Custody" }]}
      />
      <ViewHeader
        title="Custody"
        description="Who holds each item, where it is, and every transfer and receipt."
        help={
          <HelpTip title="Custody">
            Each item has an append-only custody log: registration, transfers
            (from, to, time, reason, condition, location), receipts and
            corrections. A transfer stays awaiting receipt until the receiving
            party acknowledges it. A correction is a new entry that supersedes
            an earlier one; nothing is edited in place. Role labels are
            recorded, not authenticated.
          </HelpTip>
        }
        actions={
          <Button
            small
            variant="primary"
            icon="plus"
            onClick={() => setCreating(true)}
          >
            Register item
          </Button>
        }
      />
      {error && (
        <AvailabilityState
          kind="unavailable"
          title={error}
          action={{ label: "Try again", onClick: () => void load() }}
        />
      )}
      {creating && (
        <RegisterItem
          onCancel={() => setCreating(false)}
          onDone={(caseId, itemId) => {
            setCreating(false);
            setActive(`${caseId}/${itemId}`);
            void load();
          }}
        />
      )}
      {queue && (
        <ul className={g.summary} aria-label="Custody counts">
          <li>
            <b>{queue.n_items}</b>
            {queue.n_items === 1 ? "item" : "items"}
          </li>
          <li data-tone={queue.n_awaiting_receipt ? "danger" : undefined}>
            <b>{queue.n_awaiting_receipt}</b>awaiting receipt
          </li>
          <li>
            <b>{queue.n_returned}</b>returned
          </li>
          {queue.n_chain_broken > 0 && (
            <li data-tone="danger">
              <b>{queue.n_chain_broken}</b>
              {queue.n_chain_broken === 1
                ? "case log fails"
                : "case logs fail"}{" "}
              its hash chain
            </li>
          )}
        </ul>
      )}
      {queue && (
        <Panel flush aria-label="Custody items">
          <FilterBar
            query={query}
            onQuery={setQuery}
            count={
              rows.length === queue.rows.length
                ? plural(rows.length, "item")
                : `${rows.length} of ${plural(queue.rows.length, "item")}`
            }
            active={!!status || !!query}
            onReset={() => (setStatus(""), setQuery(""))}
          >
            <select
              className={u.input}
              style={{ width: "auto" }}
              aria-label="Status"
              value={status}
              onChange={(e) => setStatus(e.target.value as CustodyStatus | "")}
            >
              <option value="">Every status</option>
              <Options labels={STATUS_LABEL} />
            </select>
          </FilterBar>
          <DataTable
            caption="Custody items of every case"
            hideCaption
            columns={cols}
            rows={rows}
            rowKey={key}
            rowAttrs={(r) => ({ "data-item": key(r) })}
            activeKey={active}
            onActiveChange={setActive}
            empty={
              <AvailabilityState
                kind="empty"
                inline
                title="No custody items"
                action={{
                  label: "Register item",
                  onClick: () => setCreating(true),
                }}
              >
                Register a device, media or document when the lab receives it.
              </AvailabilityState>
            }
          />
        </Panel>
      )}
      {!queue && !error && <p className={g.note}>Reading custody…</p>}
      {sel && (
        <ItemInspector
          key={key(sel)}
          row={sel}
          zone={zone}
          onClose={() => setActive(null)}
          onChanged={() => void load()}
        />
      )}
    </main>
  );
}

function ItemInspector({
  row,
  zone,
  onClose,
  onChanged,
}: {
  row: CustodyQueueRow;
  zone: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [log, setLog] = useState<CustodyLog | null>(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState<"" | "transfer" | "receipt" | "correct">("");
  const read = useCallback(() => {
    custodyApi
      .log(row.case_id)
      .then((l) => {
        setLog(l);
        setError("");
      })
      .catch((e) =>
        setError(errorText(e, "The custody log could not be read.")),
      );
  }, [row.case_id]);
  useEffect(read, [read]);
  const item = log?.items.find((i) => i.state.item_id === row.item_id) ?? null;
  const done = (l: CustodyLog) => {
    setLog(l);
    setForm("");
    onChanged();
  };

  return (
    <Inspector
      title={`Item ${row.item_id}`}
      subtitle={row.case_name}
      onClose={onClose}
    >
      {error && <AvailabilityState kind="error" inline title={error} />}
      {row.blinded && (
        <AvailabilityState
          kind="unavailable"
          inline
          title="This case is in a review session: its custody log opens when the session ends."
        />
      )}
      {item && log && (
        <>
          <InspectorSection title="Now">
            <Facts
              items={[
                ["Status", <StatusText key="s" status={item.state.status} />],
                ["Description", item.state.description],
                ["Kind", KIND_LABEL[item.state.item_kind]],
                ["Holder", item.state.holder],
                ["Location", item.state.location],
                ["Condition", CONDITION_LABEL[item.state.condition]],
                [
                  "Exhibits",
                  item.state.exhibit_ids.length ? (
                    <span key="e" style={{ display: "inline-flex", gap: 8 }}>
                      {item.state.exhibit_ids.map((f) =>
                        item.missing_exhibits.includes(f) ? (
                          <span key={f} className={g.muted}>
                            {f} (deleted)
                          </span>
                        ) : (
                          <ExhibitLink
                            key={f}
                            caseId={row.case_id}
                            fileId={f}
                          />
                        ),
                      )}
                    </span>
                  ) : (
                    <span key="e" className={g.muted}>
                      None linked
                    </span>
                  ),
                ],
                [
                  "Requests",
                  item.state.request_ids.length ? (
                    <span key="r" style={{ display: "inline-flex", gap: 8 }}>
                      {item.state.request_ids.map((r) => (
                        <Link
                          key={r}
                          className={`${u.link} ${g.mono}`}
                          href={`/lab/${row.case_id}/${r}`}
                        >
                          {r}
                        </Link>
                      ))}
                    </span>
                  ) : (
                    <span key="r" className={g.muted}>
                      None linked
                    </span>
                  ),
                ],
                [
                  "Case",
                  <CaseLink
                    key="c"
                    caseId={row.case_id}
                    name={row.case_name}
                  />,
                ],
                [
                  "Log",
                  log.chain_intact ? (
                    `${plural(item.state.n_events, "event")}, hash chain intact`
                  ) : (
                    <span key="l" className={g.state} data-tone="danger">
                      Hash chain broken: {log.chain_problems[0]}
                    </span>
                  ),
                ],
              ]}
            />
            {item.state.status === "awaiting_receipt" && (
              <p className={g.alert} role="status" style={{ marginTop: 10 }}>
                Transfer {item.state.pending_transfer_id} to {item.state.holder}{" "}
                has no receipt yet.
              </p>
            )}
            <div
              className={g.actionRow}
              style={{
                marginTop: 10,
                display: "flex",
                gap: 8,
                flexWrap: "wrap",
              }}
            >
              {item.state.status === "awaiting_receipt" ? (
                <Button
                  small
                  variant="primary"
                  icon="check"
                  onClick={() => setForm("receipt")}
                >
                  Record receipt
                </Button>
              ) : (
                <Button
                  small
                  variant="primary"
                  icon="chevron-right"
                  onClick={() => setForm("transfer")}
                >
                  Record transfer
                </Button>
              )}
              <Button small icon="edit" onClick={() => setForm("correct")}>
                Correct an entry
              </Button>
            </div>
          </InspectorSection>
          {form === "transfer" && (
            <TransferForm
              caseId={row.case_id}
              item={item}
              base={log.base_seq}
              onCancel={() => setForm("")}
              onDone={done}
            />
          )}
          {form === "receipt" && (
            <ReceiptForm
              caseId={row.case_id}
              item={item}
              base={log.base_seq}
              onCancel={() => setForm("")}
              onDone={done}
            />
          )}
          {form === "correct" && (
            <CorrectForm
              caseId={row.case_id}
              item={item}
              base={log.base_seq}
              onCancel={() => setForm("")}
              onDone={done}
            />
          )}
          <InspectorSection title="Custody log">
            <EventTable item={item} zone={zone} />
          </InspectorSection>
        </>
      )}
    </Inspector>
  );
}

function EventTable({ item, zone }: { item: CustodyItemOut; zone: string }) {
  const cols: Column<CustodyEvent>[] = [
    {
      id: "id",
      header: "Entry",
      cell: (e) => <span className={g.mono}>{e.event_id}</span>,
      width: "56px",
    },
    {
      id: "kind",
      header: "What",
      cell: (e) => (
        <span>
          {EVENT_LABEL[e.kind]}
          {e.kind === "received" && ` of ${e.acknowledges}`}
          {e.kind === "corrected" && ` of ${e.supersedes}`}
          {item.superseded.includes(e.event_id) && (
            <span className={g.muted}> (superseded)</span>
          )}
        </span>
      ),
    },
    {
      id: "at",
      header: "When",
      cell: (e) => <Timestamp value={e.at} zone={zone} />,
      width: "170px",
    },
    {
      id: "detail",
      header: "Detail",
      cell: (e) => {
        const parts = [
          e.from_party && e.to_party
            ? `${e.from_party} to ${e.to_party}`
            : e.to_party,
          e.location,
          e.reason && e.kind !== "registered" ? REASON_LABEL[e.reason] : null,
          e.condition ? CONDITION_LABEL[e.condition] : null,
          e.corrected_at ? "time corrected" : null,
          e.kind === "relinked"
            ? `${plural(e.exhibit_ids?.length ?? 0, "exhibit")}, ${plural(e.request_ids?.length ?? 0, "request")}`
            : null,
        ].filter(Boolean);
        return parts.join(" · ");
      },
    },
    {
      id: "role",
      header: "Recorded as",
      cell: (e) => e.actor_role.replace("_", " "),
      width: "100px",
    },
  ];
  return (
    <DataTable
      caption={`Custody log of ${item.state.item_id}`}
      hideCaption
      columns={cols}
      rows={item.events}
      rowKey={(e) => e.event_id}
      rowAttrs={(e) => ({ "data-event": e.event_id })}
    />
  );
}

function FormShell({
  label,
  error,
  submit,
  ready,
  onCancel,
  children,
}: {
  label: string;
  error: string;
  submit: () => void;
  ready: boolean;
  onCancel: () => void;
  children: React.ReactNode;
}) {
  return (
    <InspectorSection title={label}>
      <form
        className={g.form}
        style={{ padding: 0, gridTemplateColumns: "1fr" }}
        aria-label={label}
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) submit();
        }}
      >
        {children}
        {error && (
          <p className={g.formError} role="alert">
            {error}
          </p>
        )}
        <div className={g.formActions}>
          <Button type="submit" variant="primary" small disabled={!ready}>
            Record
          </Button>
          <Button small onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </InspectorSection>
  );
}

type FormProps = {
  caseId: string;
  item: CustodyItemOut;
  base: number;
  onCancel: () => void;
  onDone: (l: CustodyLog) => void;
};

function TransferForm({ caseId, item, base, onCancel, onDone }: FormProps) {
  const [to, setTo] = useState("");
  const [location, setLocation] = useState("");
  const [reason, setReason] = useState<CustodyReason>("examination");
  const [condition, setCondition] = useState<ItemCondition>(
    item.state.condition,
  );
  const [role, setRole] = useState<CustodyRole>("custodian");
  const [error, setError] = useState("");
  const submit = () =>
    void custodyApi
      .transfer(caseId, item.state.item_id, {
        base_seq: base,
        actor_role: role,
        from_party: item.state.holder,
        to_party: to.trim(),
        location: location.trim(),
        reason,
        condition,
      })
      .then(onDone)
      .catch((e) =>
        setError(errorText(e, "The transfer could not be recorded.")),
      );
  return (
    <FormShell
      label="Record transfer"
      error={error}
      submit={submit}
      ready={!!to.trim() && !!location.trim()}
      onCancel={onCancel}
    >
      <p className={g.note} style={{ margin: 0 }}>
        From {item.state.holder}
      </p>
      <label className={u.field}>
        To
        <input
          className={u.input}
          value={to}
          maxLength={120}
          onChange={(e) => setTo(e.target.value)}
          placeholder="Receiving party"
        />
      </label>
      <label className={u.field}>
        Location
        <input
          className={u.input}
          value={location}
          maxLength={120}
          onChange={(e) => setLocation(e.target.value)}
          placeholder="Where it will be"
        />
      </label>
      <label className={u.field}>
        Reason
        <select
          className={u.input}
          value={reason}
          onChange={(e) => setReason(e.target.value as CustodyReason)}
        >
          <Options labels={REASON_LABEL} />
        </select>
      </label>
      <label className={u.field}>
        Condition
        <select
          className={u.input}
          value={condition}
          onChange={(e) => setCondition(e.target.value as ItemCondition)}
        >
          <Options labels={CONDITION_LABEL} />
        </select>
      </label>
      <RoleField value={role} onChange={setRole} />
    </FormShell>
  );
}

function ReceiptForm({ caseId, item, base, onCancel, onDone }: FormProps) {
  const [condition, setCondition] = useState<ItemCondition>(
    item.state.condition,
  );
  const [role, setRole] = useState<CustodyRole>("examiner");
  const [error, setError] = useState("");
  const ack = item.state.pending_transfer_id ?? "";
  const submit = () =>
    void custodyApi
      .receive(caseId, item.state.item_id, {
        base_seq: base,
        actor_role: role,
        acknowledges: ack,
        condition,
      })
      .then(onDone)
      .catch((e) =>
        setError(errorText(e, "The receipt could not be recorded.")),
      );
  return (
    <FormShell
      label="Record receipt"
      error={error}
      submit={submit}
      ready={!!ack}
      onCancel={onCancel}
    >
      <p className={g.note} style={{ margin: 0 }}>
        {item.state.holder} acknowledges transfer {ack}.
      </p>
      <label className={u.field}>
        Condition on receipt
        <select
          className={u.input}
          value={condition}
          onChange={(e) => setCondition(e.target.value as ItemCondition)}
        >
          <Options labels={CONDITION_LABEL} />
        </select>
      </label>
      <RoleField value={role} onChange={setRole} />
    </FormShell>
  );
}

function CorrectForm({ caseId, item, base, onCancel, onDone }: FormProps) {
  const correctable = item.events.filter(
    (e) =>
      e.kind === "registered" ||
      e.kind === "transferred" ||
      e.kind === "received",
  );
  const [target, setTarget] = useState(
    correctable[correctable.length - 1]?.event_id ?? "",
  );
  const [condition, setCondition] = useState<ItemCondition | "">("");
  const [location, setLocation] = useState("");
  const [to, setTo] = useState("");
  const [why, setWhy] = useState<"entry_error" | "late_information" | "other">(
    "entry_error",
  );
  const [role, setRole] = useState<CustodyRole>("custodian");
  const [error, setError] = useState("");
  const kind = correctable.find((e) => e.event_id === target)?.kind;
  const ready = !!target && (!!condition || !!location.trim() || !!to.trim());
  const submit = () =>
    void custodyApi
      .correct(caseId, item.state.item_id, {
        base_seq: base,
        actor_role: role,
        supersedes: target,
        correction_reason: why,
        condition: condition || null,
        location:
          kind !== "received" && location.trim() ? location.trim() : null,
        to_party: kind !== "received" && to.trim() ? to.trim() : null,
      })
      .then(onDone)
      .catch((e) =>
        setError(errorText(e, "The correction could not be recorded.")),
      );
  return (
    <FormShell
      label="Correct an entry"
      error={error}
      submit={submit}
      ready={ready}
      onCancel={onCancel}
    >
      <p className={g.note} style={{ margin: 0 }}>
        The entry stays in the log; the correction is appended and supersedes
        it.
      </p>
      <label className={u.field}>
        Entry
        <select
          className={u.input}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
        >
          {correctable.map((e) => (
            <option key={e.event_id} value={e.event_id}>
              {e.event_id} {EVENT_LABEL[e.kind]}
            </option>
          ))}
        </select>
      </label>
      <label className={u.field}>
        Condition
        <select
          className={u.input}
          value={condition}
          onChange={(e) => setCondition(e.target.value as ItemCondition | "")}
        >
          <option value="">Unchanged</option>
          <Options labels={CONDITION_LABEL} />
        </select>
      </label>
      {kind !== "received" && (
        <>
          <label className={u.field}>
            Location
            <input
              className={u.input}
              value={location}
              maxLength={120}
              onChange={(e) => setLocation(e.target.value)}
              placeholder="Unchanged"
            />
          </label>
          <label className={u.field}>
            Holder
            <input
              className={u.input}
              value={to}
              maxLength={120}
              onChange={(e) => setTo(e.target.value)}
              placeholder="Unchanged"
            />
          </label>
        </>
      )}
      <label className={u.field}>
        Why
        <select
          className={u.input}
          value={why}
          onChange={(e) => setWhy(e.target.value as typeof why)}
        >
          <option value="entry_error">Entry error</option>
          <option value="late_information">Late information</option>
          <option value="other">Other</option>
        </select>
      </label>
      <RoleField value={role} onChange={setRole} />
    </FormShell>
  );
}

function RegisterItem({
  onCancel,
  onDone,
}: {
  onCancel: () => void;
  onDone: (caseId: string, itemId: string) => void;
}) {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState("");
  const [exhibits, setExhibits] = useState<string[]>([]);
  const [requests, setRequests] = useState<string[]>([]);
  const [pickedE, setPickedE] = useState<Set<string>>(new Set());
  const [pickedR, setPickedR] = useState<Set<string>>(new Set());
  const [description, setDescription] = useState("");
  const [kind, setKind] = useState<CustodyItemKind>("device");
  const [from, setFrom] = useState("");
  const [holder, setHolder] = useState("");
  const [location, setLocation] = useState("");
  const [condition, setCondition] = useState<ItemCondition>("sealed_intact");
  const [role, setRole] = useState<CustodyRole>("custodian");
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .listCases()
      .then((cs) => {
        setCases(cs);
        if (cs[0]) setCaseId(cs[0].case_id);
      })
      .catch(() => setError("The cases could not be read."));
  }, []);
  useEffect(() => {
    setPickedE(new Set());
    setPickedR(new Set());
    if (!caseId) return;
    let live = true;
    artifactsApi
      .manifest(caseId)
      .then((m) => live && setExhibits(m.exhibits.map((x) => x.source.file_id)))
      .catch(() => live && setExhibits([]));
    labApi
      .queue(true)
      .then(
        (q) =>
          live &&
          setRequests(
            q.rows.filter((r) => r.case_id === caseId).map((r) => r.request_id),
          ),
      )
      .catch(() => live && setRequests([]));
    return () => {
      live = false;
    };
  }, [caseId]);

  const ready =
    !!caseId && !!description.trim() && !!holder.trim() && !!location.trim();
  const submit = async () => {
    setError("");
    try {
      const base = (await custodyApi.log(caseId)).base_seq;
      const out = await custodyApi.register(caseId, {
        base_seq: base,
        actor_role: role,
        description: description.trim(),
        item_kind: kind,
        exhibit_ids: exhibits.filter((f) => pickedE.has(f)),
        request_ids: requests.filter((r) => pickedR.has(r)),
        from_party: from.trim() || null,
        to_party: holder.trim(),
        location: location.trim(),
        condition,
      });
      onDone(caseId, out.items.at(-1)?.state.item_id ?? "");
    } catch (e) {
      setError(errorText(e, "The item could not be registered."));
    }
  };
  const checks = (
    all: string[],
    picked: Set<string>,
    set: (s: Set<string>) => void,
    none: string,
  ) =>
    all.length === 0 ? (
      <span className={g.muted} style={{ fontSize: "var(--fs-sm)" }}>
        {none}
      </span>
    ) : (
      <div className={g.checks}>
        {all.map((x) => (
          <label key={x}>
            <input
              type="checkbox"
              checked={picked.has(x)}
              onChange={(e) => {
                const next = new Set(picked);
                if (e.target.checked) next.add(x);
                else next.delete(x);
                set(next);
              }}
            />
            <span className={g.mono}>{x}</span>
          </label>
        ))}
      </div>
    );

  return (
    <Panel title="Register an item into custody" titleId="custody-new-h">
      <form
        className={g.form}
        style={{ padding: 0 }}
        aria-label="Register an item into custody"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) void submit();
        }}
      >
        <label className={u.field}>
          Case
          <select
            className={u.input}
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
          >
            {cases.map((c) => (
              <option key={c.case_id} value={c.case_id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Kind
          <select
            className={u.input}
            value={kind}
            onChange={(e) => setKind(e.target.value as CustodyItemKind)}
          >
            <Options labels={KIND_LABEL} />
          </select>
        </label>
        <label className={`${u.field} ${g.wide}`}>
          Description
          <input
            className={u.input}
            value={description}
            maxLength={200}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What the item is, as labelled"
          />
        </label>
        <label className={u.field}>
          Received from
          <input
            className={u.input}
            value={from}
            maxLength={120}
            onChange={(e) => setFrom(e.target.value)}
            placeholder="Who handed it over (optional)"
          />
        </label>
        <label className={u.field}>
          Holder
          <input
            className={u.input}
            value={holder}
            maxLength={120}
            onChange={(e) => setHolder(e.target.value)}
            placeholder="Who takes custody"
          />
        </label>
        <label className={u.field}>
          Location
          <input
            className={u.input}
            value={location}
            maxLength={120}
            onChange={(e) => setLocation(e.target.value)}
            placeholder="Store, shelf or bench"
          />
        </label>
        <label className={u.field}>
          Condition
          <select
            className={u.input}
            value={condition}
            onChange={(e) => setCondition(e.target.value as ItemCondition)}
          >
            <Options labels={CONDITION_LABEL} />
          </select>
        </label>
        <RoleField value={role} onChange={setRole} />
        <fieldset className={g.wide}>
          <legend>Exhibits</legend>
          {checks(
            exhibits,
            pickedE,
            setPickedE,
            "This case has no exhibits yet.",
          )}
        </fieldset>
        <fieldset className={g.wide}>
          <legend>Requests</legend>
          {checks(
            requests,
            pickedR,
            setPickedR,
            "This case has no examination requests.",
          )}
        </fieldset>
        {error && (
          <p className={g.formError} role="alert">
            {error}
          </p>
        )}
        <div className={g.formActions}>
          <Button type="submit" variant="primary" small disabled={!ready}>
            Register item
          </Button>
          <Button small onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </Panel>
  );
}
