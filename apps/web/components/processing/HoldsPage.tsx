"use client";

// Processing > Holds (LE03): every case with its legal holds and retention expiry, and the purged
// cases. The selected case opens in the inspector: its holds (place, release), its lifecycle log,
// and the purge scope review. A purge names the scope it was shown and the case name typed again;
// it is refused while any hold is active. A purged case can be restored once its files match the
// manifest written at purge time, or destroyed, again confirmed by its name. Nothing is deleted
// silently: a held case is never deleted, and a case with a lifecycle record waits for a purge.
import { useCallback, useEffect, useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  AREA_LABEL,
  BASIS_LABEL,
  PURGE_LABEL,
  RELEASE_LABEL,
  bytesText,
  lifecycleApi,
  type HoldBasis,
  type HoldsQueue,
  type HoldsRow,
  type Lifecycle,
  type LifecycleRole,
  type PurgeReason,
  type PurgeScope,
  type PurgedCase,
  type ReleaseReason,
} from "@/lib/api/custody";
import { readPrefs } from "@/lib/prefs";
import {
  AvailabilityState,
  Button,
  DataTable,
  Facts,
  HelpTip,
  Icon,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  ViewHeader,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, plural } from "./parts";

const EVENT_TEXT: Record<Lifecycle["events"][number]["kind"], string> = {
  hold_placed: "Hold placed",
  hold_released: "Hold released",
  expiry_deferred: "Retention ended; kept until an explicit purge",
  purged: "Purged",
  restored: "Restored",
};

function RetentionText({
  expired,
  due,
  until,
  zone,
}: {
  expired: boolean;
  due: boolean;
  until: string;
  zone: string;
}) {
  if (!expired)
    return (
      <span>
        Until <Timestamp value={until} zone={zone} style="date" />
      </span>
    );
  return (
    <span className={g.state} data-tone={due ? "danger" : undefined}>
      {due ? "Ended: due for purge" : "Ended: kept under hold"}
    </span>
  );
}

function PurgeBlock({
  scope,
  children,
}: {
  scope: PurgeScope;
  children: React.ReactNode;
}) {
  if (scope.blocked_by.length > 0)
    return (
      <p className={g.alert} role="status">
        Refused while {scope.blocked_by.join(", ")}{" "}
        {scope.blocked_by.length === 1 ? "is" : "are"} active. Release every
        hold first.
      </p>
    );
  if (scope.n_open_intake > 0)
    return (
      <p className={g.alert} role="status">
        Finish or cancel the case&apos;s{" "}
        {plural(
          scope.n_open_intake,
          "open intake batch",
          "open intake batches",
        )}{" "}
        first.
      </p>
    );
  return <>{children}</>;
}

function RoleSelect({
  value,
  onChange,
}: {
  value: LifecycleRole;
  onChange: (r: LifecycleRole) => void;
}) {
  return (
    <label className={u.field}>
      Recorded as
      <select
        className={u.input}
        value={value}
        onChange={(e) => onChange(e.target.value as LifecycleRole)}
      >
        <option value="lab_manager">Lab manager</option>
        <option value="custodian">Custodian</option>
      </select>
    </label>
  );
}

export function HoldsPage() {
  const [queue, setQueue] = useState<HoldsQueue | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [zone, setZone] = useState("UTC");
  const load = useCallback(async () => {
    try {
      setQueue(await lifecycleApi.queue());
      setError("");
    } catch {
      setError("Holds need the Ryuzaki service running on this computer.");
    }
  }, []);
  useEffect(() => {
    setZone(readPrefs().zone);
    void load();
  }, [load]);
  const sel = queue?.rows.find((r) => r.case_id === active) ?? null;

  const cols: Column<HoldsRow>[] = [
    {
      id: "case",
      header: "Case",
      cell: (r) => <CaseLink caseId={r.case_id} name={r.case_name} />,
      sortValue: (r) => r.case_name,
    },
    {
      id: "holds",
      header: "Legal holds",
      cell: (r) =>
        r.n_active_holds ? (
          <span className={g.state} data-tone="danger">
            <Icon name="lock" size={13} />
            {plural(r.n_active_holds, "active hold")}
          </span>
        ) : (
          <span className={g.muted}>
            {r.n_holds ? `${plural(r.n_holds, "hold")}, all released` : "None"}
          </span>
        ),
      sortValue: (r) => r.n_active_holds,
      width: "190px",
    },
    {
      id: "since",
      header: "Held since",
      cell: (r) =>
        r.oldest_active_since ? (
          <Timestamp value={r.oldest_active_since} zone={zone} style="date" />
        ) : (
          ""
        ),
      width: "150px",
    },
    {
      id: "expiry",
      header: "Retention",
      cell: (r) => (
        <RetentionText
          expired={r.expired}
          due={r.due_for_purge}
          until={r.case_delete_after}
          zone={zone}
        />
      ),
      sortValue: (r) => r.case_delete_after,
      width: "230px",
    },
  ];

  return (
    <main id="main" className={g.page}>
      <Crumbs
        trail={[{ label: "Processing", href: "/lab" }, { label: "Holds" }]}
      />
      <ViewHeader
        title="Holds"
        description="Legal holds, retention expiry, purge and restore of every case."
        help={
          <HelpTip title="Holds">
            While a legal hold is active nothing of the case is deleted: not the
            case, not an exhibit, not by retention expiry and not by a purge. A
            case that has ever been held is not deleted when its retention ends;
            it waits for an explicit purge. A purge moves the case out of the
            store and can be restored until it is destroyed. Every step is
            recorded. Role labels are recorded, not authenticated.
          </HelpTip>
        }
      />
      {error && (
        <AvailabilityState
          kind="unavailable"
          title={error}
          action={{ label: "Try again", onClick: () => void load() }}
        />
      )}
      {note && (
        <p className={g.status} role="status">
          {note}
        </p>
      )}
      {queue && (
        <ul className={g.summary} aria-label="Hold counts">
          <li>
            <b>{queue.n_held_cases}</b>
            {queue.n_held_cases === 1 ? "case under hold" : "cases under hold"}
          </li>
          <li data-tone={queue.n_due_for_purge ? "danger" : undefined}>
            <b>{queue.n_due_for_purge}</b>due for purge
          </li>
          <li>
            <b>{queue.purged.length}</b>purged, restorable
          </li>
        </ul>
      )}
      {queue && (
        <Panel flush title="Cases" titleId="holds-cases-h">
          <DataTable
            caption="Legal holds and retention of every case"
            hideCaption
            columns={cols}
            rows={queue.rows}
            rowKey={(r) => r.case_id}
            rowAttrs={(r) => ({ "data-case": r.case_id })}
            activeKey={active}
            onActiveChange={setActive}
            empty={<AvailabilityState kind="empty" inline title="No cases" />}
          />
        </Panel>
      )}
      {queue && queue.purged.length > 0 && (
        <PurgedPanel
          rows={queue.purged}
          zone={zone}
          onChanged={(msg) => (setNote(msg), void load())}
        />
      )}
      {!queue && !error && <p className={g.note}>Reading holds…</p>}
      {sel && (
        <CaseInspector
          key={sel.case_id}
          row={sel}
          zone={zone}
          onClose={() => setActive(null)}
          onChanged={(msg) => {
            if (msg) setNote(msg);
            void load();
          }}
          onPurged={(msg) => {
            setActive(null);
            setNote(msg);
            void load();
          }}
        />
      )}
    </main>
  );
}

function CaseInspector({
  row,
  zone,
  onClose,
  onChanged,
  onPurged,
}: {
  row: HoldsRow;
  zone: string;
  onClose: () => void;
  onChanged: (msg?: string) => void;
  onPurged: (msg: string) => void;
}) {
  const [life, setLife] = useState<Lifecycle | null>(null);
  const [scope, setScope] = useState<PurgeScope | null>(null);
  const [error, setError] = useState("");
  const [placing, setPlacing] = useState(false);
  const [basis, setBasis] = useState<HoldBasis>("court_order");
  const [reference, setReference] = useState("");
  const [role, setRole] = useState<LifecycleRole>("lab_manager");
  const [release, setRelease] = useState<string | null>(null);
  const [releaseReason, setReleaseReason] = useState<ReleaseReason>(
    "proceedings_concluded",
  );
  const [confirm, setConfirm] = useState("");
  const [purgeReason, setPurgeReason] =
    useState<PurgeReason>("retention_ended");

  const read = useCallback(() => {
    lifecycleApi
      .holds(row.case_id)
      .then((l) => (setLife(l), setError("")))
      .catch((e) =>
        setError(errorText(e, "The case's holds could not be read.")),
      );
  }, [row.case_id]);
  useEffect(read, [read]);
  const fail = (fallback: string) => (e: unknown) =>
    setError(errorText(e, fallback));

  const place = () =>
    void lifecycleApi
      .place(row.case_id, {
        base_seq: life?.base_seq ?? 0,
        actor_role: role,
        basis,
        reference: reference.trim(),
      })
      .then((l) => {
        setLife(l);
        setPlacing(false);
        setReference("");
        setScope(null);
        onChanged(`Legal hold placed on ${row.case_name}.`);
      })
      .catch(fail("The hold could not be placed."));
  const doRelease = (holdId: string) =>
    void lifecycleApi
      .release(row.case_id, holdId, {
        base_seq: life?.base_seq ?? 0,
        actor_role: role,
        release_reason: releaseReason,
      })
      .then((l) => {
        setLife(l);
        setRelease(null);
        setScope(null);
        onChanged(`Hold ${holdId} released.`);
      })
      .catch(fail("The hold could not be released."));
  const review = () =>
    void lifecycleApi
      .scope(row.case_id)
      .then((s) => (setScope(s), setConfirm("")))
      .catch(fail("The purge scope could not be read."));
  const purge = () =>
    scope &&
    void lifecycleApi
      .purge(row.case_id, {
        scope_sha256: scope.scope_sha256,
        confirm_name: confirm,
        purge_reason: purgeReason,
        actor_role: role,
      })
      .then((p) =>
        onPurged(
          `${row.case_name} purged: ${plural(p.n_files, "file")} moved out of the store. It can be restored under Purged cases.`,
        ),
      )
      .catch(fail("The case could not be purged."));

  const holdCols: Column<Lifecycle["holds"][number]>[] = [
    {
      id: "id",
      header: "Hold",
      cell: (h) => <span className={g.mono}>{h.hold_id}</span>,
      width: "52px",
    },
    {
      id: "basis",
      header: "Basis",
      cell: (h) => `${BASIS_LABEL[h.basis]}: ${h.reference}`,
    },
    {
      id: "state",
      header: "State",
      cell: (h) =>
        h.released_at ? (
          <span className={g.muted}>
            Released{" "}
            {h.release_reason
              ? `(${RELEASE_LABEL[h.release_reason].toLowerCase()})`
              : ""}
          </span>
        ) : (
          <span
            style={{ display: "inline-flex", gap: 8, alignItems: "center" }}
          >
            <span className={g.state} data-tone="danger">
              Active
            </span>
            <Button small onClick={() => setRelease(h.hold_id)}>
              Release
            </Button>
          </span>
        ),
      width: "160px",
    },
  ];

  return (
    <Inspector
      title={row.case_name}
      subtitle="Holds and lifecycle"
      onClose={onClose}
    >
      {error && (
        <p className={g.formError} role="alert">
          {error}
        </p>
      )}
      {row.blinded && (
        <AvailabilityState
          kind="unavailable"
          inline
          title="This case is in a review session: its holds open when the session ends."
        />
      )}
      {life && (
        <>
          <InspectorSection
            title="Legal holds"
            actions={
              !placing ? (
                <Button small icon="lock" onClick={() => setPlacing(true)}>
                  Place hold
                </Button>
              ) : undefined
            }
          >
            <Facts
              items={[
                ["Active", plural(life.n_active, "hold")],
                [
                  "Retention",
                  <RetentionText
                    key="r"
                    expired={life.expired}
                    due={life.due_for_purge}
                    until={life.case_delete_after}
                    zone={zone}
                  />,
                ],
                [
                  "Log",
                  life.chain_intact ? (
                    `${plural(life.events.length, "entry", "entries")}, hash chain intact`
                  ) : (
                    <span key="c" className={g.state} data-tone="danger">
                      Hash chain broken
                    </span>
                  ),
                ],
              ]}
            />
            {life.holds.length > 0 && (
              <DataTable
                caption="Legal holds of the case"
                hideCaption
                columns={holdCols}
                rows={life.holds}
                rowKey={(h) => h.hold_id}
                rowAttrs={(h) => ({ "data-hold": h.hold_id })}
              />
            )}
            {placing && (
              <form
                className={g.form}
                style={{ padding: 0, gridTemplateColumns: "1fr" }}
                aria-label="Place a legal hold"
                onSubmit={(e) => (
                  e.preventDefault(),
                  reference.trim() && place()
                )}
              >
                <label className={u.field}>
                  Basis
                  <select
                    className={u.input}
                    value={basis}
                    onChange={(e) => setBasis(e.target.value as HoldBasis)}
                  >
                    {(Object.keys(BASIS_LABEL) as HoldBasis[]).map((b) => (
                      <option key={b} value={b}>
                        {BASIS_LABEL[b]}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={u.field}>
                  Reference
                  <input
                    className={u.input}
                    value={reference}
                    maxLength={200}
                    onChange={(e) => setReference(e.target.value)}
                    placeholder="Order, matter or notice number"
                  />
                </label>
                <RoleSelect value={role} onChange={setRole} />
                <div className={g.formActions}>
                  <Button
                    type="submit"
                    variant="primary"
                    small
                    disabled={!reference.trim()}
                  >
                    Place hold
                  </Button>
                  <Button small onClick={() => setPlacing(false)}>
                    Cancel
                  </Button>
                </div>
              </form>
            )}
            {release && (
              <form
                className={g.form}
                style={{ padding: 0, gridTemplateColumns: "1fr" }}
                aria-label={`Release hold ${release}`}
                onSubmit={(e) => (e.preventDefault(), doRelease(release))}
              >
                <label className={u.field}>
                  Reason for release
                  <select
                    className={u.input}
                    value={releaseReason}
                    onChange={(e) =>
                      setReleaseReason(e.target.value as ReleaseReason)
                    }
                  >
                    {(Object.keys(RELEASE_LABEL) as ReleaseReason[]).map(
                      (r) => (
                        <option key={r} value={r}>
                          {RELEASE_LABEL[r]}
                        </option>
                      ),
                    )}
                  </select>
                </label>
                <RoleSelect value={role} onChange={setRole} />
                <div className={g.formActions}>
                  <Button type="submit" variant="primary" small>
                    Release {release}
                  </Button>
                  <Button small onClick={() => setRelease(null)}>
                    Cancel
                  </Button>
                </div>
              </form>
            )}
          </InspectorSection>
          <InspectorSection
            title="Purge"
            actions={
              !scope ? (
                <Button small onClick={review}>
                  Review purge scope
                </Button>
              ) : undefined
            }
          >
            {!scope && (
              <p className={g.note} style={{ margin: 0 }}>
                Review what a purge would remove before confirming it.
              </p>
            )}
            {scope && (
              <>
                <DataTable
                  caption="What a purge would remove"
                  columns={[
                    {
                      id: "a",
                      header: "Area",
                      cell: (a) => AREA_LABEL[a.area],
                    },
                    {
                      id: "n",
                      header: "Files",
                      cell: (a) => a.n_files,
                      align: "end",
                      width: "64px",
                    },
                    {
                      id: "b",
                      header: "Size",
                      cell: (a) => bytesText(a.n_bytes),
                      align: "end",
                      width: "84px",
                    },
                  ]}
                  rows={scope.areas.filter((a) => a.n_files > 0)}
                  rowKey={(a) => a.area}
                />
                <p className={g.note}>
                  {plural(scope.n_exhibits, "exhibit")},{" "}
                  {plural(scope.n_files, "file")}, {bytesText(scope.n_bytes)}.
                  Scope{" "}
                  <span className={g.mono}>
                    {scope.scope_sha256.slice(0, 12)}
                  </span>
                </p>
                <PurgeBlock scope={scope}>
                  <form
                    className={g.form}
                    style={{ padding: 0, gridTemplateColumns: "1fr" }}
                    aria-label="Purge the case"
                    onSubmit={(e) => (e.preventDefault(), confirm && purge())}
                  >
                    <label className={u.field}>
                      Reason
                      <select
                        className={u.input}
                        value={purgeReason}
                        onChange={(e) =>
                          setPurgeReason(e.target.value as PurgeReason)
                        }
                      >
                        {(Object.keys(PURGE_LABEL) as PurgeReason[]).map(
                          (r) => (
                            <option key={r} value={r}>
                              {PURGE_LABEL[r]}
                            </option>
                          ),
                        )}
                      </select>
                    </label>
                    <RoleSelect value={role} onChange={setRole} />
                    <label className={u.field}>
                      Type the case name to confirm
                      <input
                        className={u.input}
                        value={confirm}
                        onChange={(e) => setConfirm(e.target.value)}
                        autoComplete="off"
                      />
                    </label>
                    <div className={g.formActions}>
                      <Button
                        type="submit"
                        variant="danger"
                        small
                        disabled={confirm !== row.case_name}
                      >
                        Purge case
                      </Button>
                      <Button small onClick={() => setScope(null)}>
                        Cancel
                      </Button>
                    </div>
                  </form>
                </PurgeBlock>
              </>
            )}
          </InspectorSection>
          <InspectorSection title="Lifecycle log">
            {life.events.length === 0 ? (
              <p className={g.note} style={{ margin: 0 }}>
                No holds, purges or restores recorded.
              </p>
            ) : (
              <DataTable
                caption="Lifecycle log of the case"
                hideCaption
                columns={[
                  { id: "s", header: "#", cell: (e) => e.seq, width: "36px" },
                  {
                    id: "k",
                    header: "What",
                    cell: (e) =>
                      `${EVENT_TEXT[e.kind]}${e.hold_id ? ` ${e.hold_id}` : ""}`,
                  },
                  {
                    id: "t",
                    header: "When",
                    cell: (e) => <Timestamp value={e.at} zone={zone} />,
                    width: "170px",
                  },
                  {
                    id: "r",
                    header: "Recorded as",
                    cell: (e) => e.actor_role?.replace("_", " ") ?? "service",
                    width: "100px",
                  },
                ]}
                rows={life.events}
                rowKey={(e) => String(e.seq)}
              />
            )}
          </InspectorSection>
        </>
      )}
    </Inspector>
  );
}

function PurgedPanel({
  rows,
  zone,
  onChanged,
}: {
  rows: PurgedCase[];
  zone: string;
  onChanged: (msg: string) => void;
}) {
  const [acting, setActing] = useState<{
    id: string;
    action: "restore" | "destroy";
  } | null>(null);
  const [confirm, setConfirm] = useState("");
  const [role, setRole] = useState<LifecycleRole>("lab_manager");
  const [error, setError] = useState("");
  const cur = useMemo(
    () => rows.find((r) => r.case_id === acting?.id) ?? null,
    [rows, acting],
  );
  const go = () => {
    if (!acting || !cur) return;
    const body = { confirm_name: confirm, actor_role: role };
    const p =
      acting.action === "restore"
        ? lifecycleApi.restore(cur.case_id, body)
        : lifecycleApi.destroy(cur.case_id, body);
    void p
      .then(() => {
        setActing(null);
        setConfirm("");
        setError("");
        onChanged(
          acting.action === "restore"
            ? `${cur.case_name} restored: every file matched its manifest.`
            : `${cur.case_name} destroyed.`,
        );
      })
      .catch((e) => setError(errorText(e, "That could not be done.")));
  };
  const cols: Column<PurgedCase>[] = [
    { id: "name", header: "Case", cell: (r) => r.case_name },
    {
      id: "when",
      header: "Purged",
      cell: (r) => <Timestamp value={r.purged_at} zone={zone} />,
      width: "180px",
    },
    {
      id: "why",
      header: "Reason",
      cell: (r) => PURGE_LABEL[r.purge_reason],
      width: "180px",
    },
    {
      id: "n",
      header: "Files",
      cell: (r) => `${r.n_files} (${bytesText(r.n_bytes)})`,
      align: "end",
      width: "120px",
    },
    {
      id: "act",
      header: <span className={g.muted}>Actions</span>,
      headerText: "Actions",
      cell: (r) => (
        <span
          style={{ display: "inline-flex", gap: 6 }}
          onClick={(e) => e.stopPropagation()}
        >
          <Button
            small
            onClick={() => (
              setActing({ id: r.case_id, action: "restore" }),
              setConfirm("")
            )}
          >
            Restore
          </Button>
          <Button
            small
            variant="ghost"
            onClick={() => (
              setActing({ id: r.case_id, action: "destroy" }),
              setConfirm("")
            )}
          >
            Destroy
          </Button>
        </span>
      ),
      width: "170px",
    },
  ];
  return (
    <Panel
      flush
      title="Purged cases"
      titleId="purged-h"
      help={
        <HelpTip title="Purged cases">
          A purged case is out of the case store. Restore checks every file
          against the manifest written at purge time; a missing, changed or
          extra file refuses it. Destroy erases it for good.
        </HelpTip>
      }
    >
      <DataTable
        caption="Purged cases"
        hideCaption
        columns={cols}
        rows={rows}
        rowKey={(r) => r.case_id}
        rowAttrs={(r) => ({ "data-purged": r.case_id })}
      />
      {acting && cur && (
        <form
          className={g.form}
          style={{ borderTop: "1px solid var(--line)" }}
          aria-label={
            acting.action === "restore"
              ? "Restore the case"
              : "Destroy the case"
          }
          onSubmit={(e) => (
            e.preventDefault(),
            confirm === cur.case_name && go()
          )}
        >
          <p className={`${g.note} ${g.wide}`} style={{ margin: 0 }}>
            {acting.action === "restore"
              ? `Restore ${cur.case_name} into the case store after checking ${plural(cur.n_files, "file")} against its manifest.`
              : `Erase ${cur.case_name} permanently. This cannot be undone.`}
          </p>
          <label className={u.field}>
            Type the case name to confirm
            <input
              className={u.input}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              autoComplete="off"
            />
          </label>
          <RoleSelect value={role} onChange={setRole} />
          {error && (
            <p className={g.formError} role="alert">
              {error}
            </p>
          )}
          <div className={g.formActions}>
            <Button
              type="submit"
              variant={acting.action === "destroy" ? "danger" : "primary"}
              small
              disabled={confirm !== cur.case_name}
            >
              {acting.action === "restore" ? "Restore case" : "Destroy case"}
            </Button>
            <Button small onClick={() => setActing(null)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </Panel>
  );
}
