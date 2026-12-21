"use client";

// Processing > Backups (FF11): a verified portable backup of a whole case, and restore from one
// into this store. A backup is made from the case inspector (case name typed again, reason and
// role recorded), verified before it is recorded and kept inside the case; each download is
// recorded. Restore receives a backup, checks it offline and against this store's policy, and
// shows every check before anything is written. Confirmed by the case name, it restores all or
// nothing, then re-reads the restored case and reports what it verified. A refusal names each
// failed check and leaves no partial case.
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  CHECK_LABEL,
  REASON_LABEL,
  REFUSAL_LABEL,
  backupApi,
  type BackupCheck,
  type BackupReason,
  type BackupRecord,
  type BackupRestore,
  type BackupRole,
  type BackupUpload,
  type BackupsQueue,
  type BackupsRow,
  type CaseBackups,
} from "@/lib/api/backup";
import { AREA_LABEL, bytesText } from "@/lib/api/custody";
import { readPrefs } from "@/lib/prefs";
import {
  AvailabilityState,
  Button,
  DataTable,
  Facts,
  HelpTip,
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
import { CaseLink, caseHref, plural } from "./parts";

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function resultText(c: BackupCheck): string {
  if (c.ok) return "Passed";
  return c.code ? REFUSAL_LABEL[c.code] : "Failed";
}

const short = (h: string | null | undefined) => (h ? h.slice(0, 12) : "");

function RoleSelect({ value, onChange }: { value: BackupRole; onChange: (r: BackupRole) => void }) {
  return (
    <label className={u.field}>
      Recorded as
      <select className={u.input} value={value} onChange={(e) => onChange(e.target.value as BackupRole)}>
        <option value="custodian">Custodian</option>
        <option value="lab_manager">Lab manager</option>
        <option value="examiner">Examiner</option>
      </select>
    </label>
  );
}

/** One row per check: what was checked, the result, and the refusal code when it failed. */
function ChecksTable({ checks, caption, testId }: { checks: BackupCheck[]; caption: string; testId: string }) {
  return (
    <div data-testid={testId}>
      <DataTable
        caption={caption}
        columns={[
          { id: "n", header: "Check", cell: (c) => CHECK_LABEL[c.name] ?? c.name, width: "190px" },
          {
            id: "r",
            header: "Result",
            cell: (c) => (
              <span className={g.state} data-tone={c.ok ? "ok" : "danger"}>
                {resultText(c)}
              </span>
            ),
            width: "170px",
          },
          { id: "d", header: "Detail", cell: (c) => c.detail },
        ]}
        rows={checks}
        rowKey={(c) => c.name}
        rowAttrs={(c) => ({ "data-check": c.name, "data-ok": String(c.ok) })}
      />
    </div>
  );
}

export function BackupsPage() {
  const [queue, setQueue] = useState<BackupsQueue | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [zone, setZone] = useState("UTC");
  const load = useCallback(async () => {
    try {
      setQueue(await backupApi.queue());
      setError("");
    } catch {
      setError("Backups need the Ryuzaki service running on this computer.");
    }
  }, []);
  useEffect(() => {
    setZone(readPrefs().zone);
    void load();
  }, [load]);
  const sel = queue?.rows.find((r) => r.case_id === active) ?? null;

  const cols: Column<BackupsRow>[] = [
    { id: "case", header: "Case", cell: (r) => <CaseLink caseId={r.case_id} name={r.case_name} />, sortValue: (r) => r.case_name },
    { id: "ex", header: "Exhibits", cell: (r) => r.n_exhibits, align: "end", width: "90px", sortValue: (r) => r.n_exhibits },
    { id: "n", header: "Backups kept", cell: (r) => r.n_backups, align: "end", width: "120px", sortValue: (r) => r.n_backups },
    {
      id: "last",
      header: "Last backup",
      cell: (r) => (r.last_backup_at ? <Timestamp value={r.last_backup_at} zone={zone} /> : <span className={g.muted}>None</span>),
      sortValue: (r) => r.last_backup_at ?? "",
      width: "200px",
    },
    {
      id: "from",
      header: "Origin",
      cell: (r) => (r.restored_from_backup ? "Restored from a backup" : <span className={g.muted}>Made here</span>),
      width: "190px",
    },
  ];

  return (
    <main id="main" className={g.page}>
      <Crumbs trail={[{ label: "Processing", href: "/lab" }, { label: "Backups" }]} />
      <ViewHeader
        title="Backups"
        description="Verified portable backups of every case, and restore from one."
        help={
          <HelpTip title="Backups">
            A backup carries the whole case: original exhibits, derivatives, review and notes, findings, custody and
            lifecycle logs, saved searches and the case&apos;s audit entries, with a manifest and checksums. It is checked
            before it is recorded and can be checked offline. Restore checks it again and against this store, and writes
            nothing unless every check passes. A purge (Holds) and an exhibit package are separate. Role labels are
            recorded, not authenticated.
          </HelpTip>
        }
      />
      {error && <AvailabilityState kind="unavailable" title={error} action={{ label: "Try again", onClick: () => void load() }} />}
      {note && (
        <p className={g.status} role="status" data-testid="backups-status">
          {note}
        </p>
      )}
      {queue && (
        <ul className={g.summary} aria-label="Backup counts">
          <li>
            <b>{queue.rows.length}</b>
            {queue.rows.length === 1 ? "case" : "cases"}
          </li>
          <li>
            <b>{queue.n_backups}</b>
            {queue.n_backups === 1 ? "backup kept" : "backups kept"}
          </li>
          <li>
            <b>{queue.rows.filter((r) => r.restored_from_backup).length}</b>restored from a backup
          </li>
        </ul>
      )}
      {queue && (
        <Panel flush title="Cases" titleId="backups-cases-h">
          <DataTable
            caption="Backups of every case"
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
      {!queue && !error && <p className={g.note}>Reading backups…</p>}
      <RestorePanel zone={zone} onRestored={(msg) => (setNote(msg), void load())} />
      {sel && (
        <CaseInspector
          key={sel.case_id}
          row={sel}
          zone={zone}
          onClose={() => setActive(null)}
          onChanged={(msg) => (setNote(msg), void load())}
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
}: {
  row: BackupsRow;
  zone: string;
  onClose: () => void;
  onChanged: (msg: string) => void;
}) {
  const [info, setInfo] = useState<CaseBackups | null>(null);
  const [error, setError] = useState("");
  const [making, setMaking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<BackupReason>("before_transfer");
  const [role, setRole] = useState<BackupRole>("custodian");
  const [previews, setPreviews] = useState(true);
  const [confirm, setConfirm] = useState("");
  const read = useCallback(() => {
    backupApi
      .get(row.case_id)
      .then((b) => (setInfo(b), setError("")))
      .catch((e) => setError(errorText(e, "The case's backups could not be read.")));
  }, [row.case_id]);
  useEffect(read, [read]);

  const download = (b: BackupRecord) =>
    void backupApi
      .download(row.case_id, b.backup_id)
      .then((blob) => save(b.file_name, blob))
      .catch((e) => setError(errorText(e, "The backup could not be downloaded.")));
  const make = () => {
    setBusy(true);
    void backupApi
      .create(row.case_id, { confirm_name: confirm, actor_role: role, reason, include_previews: previews })
      .then((b) => {
        setMaking(false);
        setConfirm("");
        read();
        onChanged(
          `Backup of ${row.case_name} made and verified: ${plural(b.n_files, "file")}, ${plural(b.n_trail_entries, "audit entry", "audit entries")}. Manifest SHA-256 ${b.manifest_sha256}.`,
        );
        download(b);
      })
      .catch((e) => setError(errorText(e, "The backup could not be made.")))
      .finally(() => setBusy(false));
  };

  return (
    <Inspector title={row.case_name} subtitle="Backup" onClose={onClose}>
      {error && (
        <p className={g.formError} role="alert">
          {error}
        </p>
      )}
      {row.blinded && (
        <AvailabilityState kind="unavailable" inline title="This case is in a review session: backups open when the session ends." />
      )}
      {info && (
        <>
          <InspectorSection
            title="What a backup carries"
            actions={
              !making ? (
                <Button small icon="package" onClick={() => setMaking(true)}>
                  Make backup
                </Button>
              ) : undefined
            }
          >
            <DataTable
              caption="Case contents a backup carries"
              columns={[
                { id: "a", header: "Area", cell: (a) => AREA_LABEL[a.area] },
                { id: "n", header: "Files", cell: (a) => a.n_files, align: "end", width: "64px" },
                { id: "b", header: "Size", cell: (a) => bytesText(a.n_bytes), align: "end", width: "84px" },
              ]}
              rows={info.scope.areas.filter((a) => a.n_files > 0)}
              rowKey={(a) => a.area}
            />
            <p className={g.note}>
              {plural(info.scope.n_files, "file")}, {bytesText(info.scope.n_bytes)}.
              {info.scope.excluded.map((e) => (
                <span key={e.rule}>
                  {" "}
                  Not carried: {plural(e.n_files, e.rule === "earlier_backups" ? "earlier backup file" : "transient database file")}.
                </span>
              ))}
            </p>
            <p className={g.alert} role="note">
              A backup is not encrypted. It holds the original evidence
              {info.scope.contains_message_text ? ", including message text," : ""} and the examiner&apos;s records: keep it
              under the same custody, access and retention rules as the case.
            </p>
            {info.scope.n_open_intake > 0 && (
              <p className={g.alert} role="status">
                Finish or cancel the case&apos;s {plural(info.scope.n_open_intake, "open intake batch", "open intake batches")} first.
              </p>
            )}
            {making && info.scope.n_open_intake === 0 && (
              <form
                className={g.form}
                style={{ padding: 0, gridTemplateColumns: "1fr" }}
                aria-label="Make a backup"
                onSubmit={(e) => (e.preventDefault(), confirm === row.case_name && make())}
              >
                <label className={u.field}>
                  Reason
                  <select className={u.input} value={reason} onChange={(e) => setReason(e.target.value as BackupReason)}>
                    {(Object.keys(REASON_LABEL) as BackupReason[]).map((r) => (
                      <option key={r} value={r}>
                        {REASON_LABEL[r]}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={g.inline}>
                  <input type="checkbox" checked={previews} onChange={(e) => setPreviews(e.target.checked)} />
                  Include gallery previews ({plural(info.scope.optional[0]?.n_files ?? 0, "file")}; otherwise remade from the
                  originals when opened)
                </label>
                <RoleSelect value={role} onChange={setRole} />
                <label className={u.field}>
                  Type the case name to confirm
                  <input className={u.input} value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
                </label>
                <div className={g.formActions}>
                  <Button type="submit" variant="primary" small disabled={busy || confirm !== row.case_name}>
                    {busy ? "Making backup…" : "Make backup"}
                  </Button>
                  <Button small onClick={() => setMaking(false)}>
                    Cancel
                  </Button>
                </div>
              </form>
            )}
          </InspectorSection>
          <InspectorSection title="Backups kept">
            {info.backups.length === 0 ? (
              <p className={g.note} style={{ margin: 0 }}>
                No backups of this case are kept here.
              </p>
            ) : (
              <DataTable
                caption="Backups of the case kept on this machine"
                hideCaption
                columns={[
                  { id: "t", header: "Made", cell: (b) => <Timestamp value={b.created_at} zone={zone} />, width: "170px" },
                  { id: "m", header: "Manifest", cell: (b) => <span className={g.mono}>{short(b.manifest_sha256)}</span>, width: "110px" },
                  { id: "s", header: "Size", cell: (b) => bytesText(b.package_bytes), align: "end", width: "80px" },
                  {
                    id: "d",
                    header: <span className={g.muted}>Actions</span>,
                    headerText: "Actions",
                    cell: (b) => (
                      <Button small icon="download" onClick={() => download(b)}>
                        Download
                      </Button>
                    ),
                    width: "120px",
                  },
                ]}
                rows={info.backups}
                rowKey={(b) => b.backup_id}
                rowAttrs={(b) => ({ "data-backup": b.backup_id })}
              />
            )}
          </InspectorSection>
          {info.prior_trails.length > 0 && (
            <InspectorSection title="Audit entries from before the restore">
              <DataTable
                caption="Audit entries carried by the backups this case was restored from"
                hideCaption
                columns={[
                  { id: "m", header: "Backup manifest", cell: (p) => <span className={g.mono}>{short(p.manifest_sha256)}</span>, width: "130px" },
                  { id: "n", header: "Entries", cell: (p) => p.n_entries, align: "end", width: "70px" },
                  {
                    id: "ok",
                    header: "Check",
                    cell: (p) => (
                      <span className={g.state} data-tone={p.intact ? "ok" : "danger"}>
                        {p.intact ? "Every entry checks out" : p.problems[0]}
                      </span>
                    ),
                  },
                ]}
                rows={info.prior_trails}
                rowKey={(p) => p.manifest_sha256}
                rowAttrs={() => ({ "data-prior": "1" })}
              />
            </InspectorSection>
          )}
        </>
      )}
    </Inspector>
  );
}

function RestorePanel({ zone, onRestored }: { zone: string; onRestored: (msg: string) => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [up, setUp] = useState<BackupUpload | null>(null);
  const [result, setResult] = useState<BackupRestore | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [expect, setExpect] = useState("");
  const [confirm, setConfirm] = useState("");
  const [role, setRole] = useState<BackupRole>("custodian");

  const reset = () => {
    setUp(null);
    setConfirm("");
    setExpect("");
    setError("");
  };
  const check = () => {
    if (!file) return;
    setBusy(true);
    setResult(null);
    reset();
    void backupApi
      .upload(file)
      .then(setUp)
      .catch((e) => setError(errorText(e, "The backup could not be received.")))
      .finally(() => setBusy(false));
  };
  const discard = () => {
    if (up) void backupApi.discard(up.upload_id).catch(() => undefined);
    reset();
    setFile(null);
    if (fileRef.current) fileRef.current.value = "";
  };
  const restore = () => {
    if (!up) return;
    setBusy(true);
    void backupApi
      .restore(up.upload_id, {
        confirm_name: confirm,
        actor_role: role,
        expect_manifest_sha256: expect.trim() || null,
      })
      .then((r) => {
        setResult(r);
        setUp(null);
        if (r.restored) onRestored(`${up.case_name ?? "The case"} restored from its backup and verified.`);
      })
      .catch((e) => setError(errorText(e, "The backup could not be restored.")))
      .finally(() => setBusy(false));
  };

  return (
    <Panel
      title="Restore a backup"
      titleId="restore-h"
      help={
        <HelpTip title="Restore">
          The backup is checked before anything is written: archive and paths, checksums, manifest and version, every
          case file, case and exhibit ids, the audit entries, this store&apos;s limits and whether the case id is
          already here. Paste the manifest SHA-256 recorded when the backup was made to check that this is that backup.
          A restore writes the whole case or nothing.
        </HelpTip>
      }
    >
      <form className={g.form} style={{ padding: 0 }} aria-label="Check a backup" onSubmit={(e) => (e.preventDefault(), check())}>
        <label className={u.field}>
          Backup file
          <input
            ref={fileRef}
            className={u.input}
            type="file"
            accept=".zip,application/zip"
            onChange={(e) => (setFile(e.target.files?.[0] ?? null), reset(), setResult(null))}
          />
        </label>
        <div className={g.formActions}>
          <Button type="submit" small disabled={!file || busy}>
            {busy && !up ? "Checking…" : "Check backup"}
          </Button>
        </div>
      </form>
      {error && (
        <p className={g.formError} role="alert">
          {error}
        </p>
      )}
      {up && (
        <div data-testid="backup-check">
          {up.case_name && (
            <Facts
              items={[
                ["Case", up.case_name],
                ["Made", up.backup_created_at ? <Timestamp key="t" value={up.backup_created_at} zone={zone} /> : ""],
                ["Reason", up.reason ? REASON_LABEL[up.reason] : ""],
                ["Contents", `${plural(up.n_files ?? 0, "file")}, ${bytesText(up.n_bytes ?? 0)}, ${plural(up.n_trail_entries ?? 0, "audit entry", "audit entries")}`],
                ["Manifest SHA-256", <span key="m" className={g.mono}>{up.manifest_sha256}</span>],
                ["Handling", up.protection?.handling ?? ""],
              ]}
            />
          )}
          <ChecksTable checks={up.checks} caption="Checks of the received backup" testId="backup-checks" />
          {(up.notes ?? []).map((n) => (
            <p key={n} className={g.note}>
              {n}
            </p>
          ))}
          {up.ok ? (
            <form
              className={g.form}
              style={{ padding: 0 }}
              aria-label="Restore the backup"
              onSubmit={(e) => (e.preventDefault(), confirm === up.case_name && restore())}
            >
              <label className={u.field}>
                Manifest SHA-256 recorded at export (optional)
                <input className={u.input} value={expect} onChange={(e) => setExpect(e.target.value)} autoComplete="off" spellCheck={false} />
              </label>
              <RoleSelect value={role} onChange={setRole} />
              <label className={u.field}>
                Type the case name to confirm
                <input className={u.input} value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
              </label>
              <div className={g.formActions}>
                <Button type="submit" variant="primary" small disabled={busy || confirm !== up.case_name}>
                  Restore case
                </Button>
                <Button small onClick={discard}>
                  Discard
                </Button>
              </div>
            </form>
          ) : (
            <>
              <p className={g.alert} role="alert" data-testid="backup-refused">
                This backup cannot be restored ({up.refusal_codes.map((c) => REFUSAL_LABEL[c].toLowerCase()).join(", ")}).
                Nothing was written.
              </p>
              <div className={g.formActions}>
                <Button small onClick={discard}>
                  Discard
                </Button>
              </div>
            </>
          )}
        </div>
      )}
      {result && (
        <div data-testid="restore-result">
          {result.restored ? (
            <>
              <p className={g.status} role="status">
                Restored and verified.{" "}
                {result.case_id && (
                  <Link className={u.link} href={caseHref(result.case_id)}>
                    Open the case
                  </Link>
                )}
              </p>
              <ChecksTable checks={result.verified} caption="Verification of the restored case" testId="restore-verified" />
            </>
          ) : (
            <>
              <p className={g.alert} role="alert" data-testid="restore-refused">
                Restore refused ({result.refusal_codes.map((c) => REFUSAL_LABEL[c].toLowerCase()).join(", ")}). Nothing of
                the case was written; the refusal is recorded.
              </p>
              <ChecksTable checks={result.checks} caption="Failure report" testId="restore-failures" />
            </>
          )}
        </div>
      )}
    </Panel>
  );
}
