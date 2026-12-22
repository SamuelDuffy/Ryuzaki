"use client";

// FF13: integrity verification, shared by Settings > Integrity (the deployment: audit trail and
// every case's custody and lifecycle logs) and Case > Reports > Integrity (one case: its trail
// entries, logs and originals). Everything shown comes from the report the service returns
// (GET .../integrity); "Check against a saved report" and the downloads are recorded in the
// trail. The trust boundaries are the report's own fixed statements, so the page and the offline
// verifier say the same thing.
import Link from "next/link";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { errorText } from "@/lib/api/client";
import { integrityApi, type AnchorCheck, type IntegrityReport, type LogCheck } from "@/lib/api/integrity";
import { AvailabilityState, Button, DataTable, HelpTip, Icon, LiveRegion, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import g from "@/components/global/global.module.css";
import s from "./integrity.module.css";

type Tone = "ok" | "danger" | "muted" | "warn";
type Glyph = "check" | "warning" | "info" | "lock";
type AnchorLog = AnchorCheck["logs"][number];

const LOG_NAME: Record<LogCheck["log_id"], string> = {
  audit_trail: "Audit trail",
  custody: "Custody log",
  lifecycle: "Lifecycle log",
};
const STATUS: Record<LogCheck["status"], { text: string; tone: Tone; icon: Glyph }> = {
  intact: { text: "Intact", tone: "ok", icon: "check" },
  broken: { text: "Broken", tone: "danger", icon: "warning" },
  empty: { text: "No entries", tone: "muted", icon: "info" },
  unreadable: { text: "Unreadable", tone: "danger", icon: "warning" },
};
const HEAD: Record<AnchorLog["status"], string> = {
  not_attested: "Not in the saved report",
  matches: "Same head",
  extends: "Saved head held; entries added",
  truncated: "Truncated or rolled back",
  diverged: "Rewritten",
};
const ORIGINAL: Record<string, string> = {
  match: "Matches",
  bytes_changed: "Bytes changed since intake",
  missing: "Bytes missing",
  trail_disagrees: "Case record and trail disagree",
  not_in_trail: "No intake entry in the trail",
};
const PROBLEM = { sequence: "Numbering", link: "Link to the entry before", edited: "Content changed" } as const;
const INTACT: Record<LogCheck["status"], string> = { intact: "Every entry", empty: "None", unreadable: "None", broken: "" };

const short = (h: string | null | undefined) => (h ? h.slice(0, 12) : "none");
const range = (l: LogCheck) => (l.checked_from_seq == null ? "None" : `${l.checked_from_seq} to ${l.checked_to_seq}`);
const bad = (st: AnchorLog["status"]) => st === "truncated" || st === "diverged";
const anchorLogName = (key: string) => {
  const id = key === "audit_trail" ? "audit_trail" : (key.split("/")[1] ?? "");
  return id in LOG_NAME ? LOG_NAME[id as LogCheck["log_id"]] : key;
};

function State({ tone, icon, children }: { tone: Tone; icon: Glyph; children: ReactNode }) {
  return (
    <span className={g.state} data-tone={tone}>
      <Icon name={icon} size={13} />
      {children}
    </span>
  );
}

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// ------------------------------------------------------------------------------ panels

function ResultPanel({ report, zone, onReload, busy }: { report: IntegrityReport; zone: string; onReload: () => void; busy: boolean }) {
  const trail = report.logs.find((l) => l.log_id === "audit_trail");
  const ct = report.case_trail;
  const pass = report.result === "pass";
  return (
    <Panel
      title="Result"
      titleId="int-result-h"
      meta={<Timestamp value={report.generated_at} zone={zone} />}
      actions={
        <Button small icon="refresh" onClick={onReload} disabled={busy}>
          Check again
        </Button>
      }
      flush
    >
      <div className={s.label} data-tone={pass ? "ok" : "warn"} role="status" data-testid="integrity-result">
        <Icon name={pass ? "check" : "warning"} size={14} />
        {pass ? "Every check passed." : `${report.n_failures} ${report.n_failures === 1 ? "check" : "checks"} failed.`}
      </div>
      {report.failures.length > 0 && (
        <ul className={s.failures} aria-label="Failed checks">
          {report.failures.map((f, i) => (
            <li key={i}>{f}</li>
          ))}
        </ul>
      )}
      <dl className={s.facts}>
        <dt>Scope</dt>
        <dd>{report.scope === "case" ? "This case" : "This installation"}</dd>
        {trail && (
          <>
            <dt>Audit trail head</dt>
            <dd>
              <span className={s.hash} data-testid="trail-head">
                {trail.head_seq == null ? "No entries" : `Entry ${trail.head_seq} · ${trail.head_sha256}`}
              </span>
            </dd>
          </>
        )}
        {ct && (
          <>
            <dt>This case in the trail</dt>
            <dd>
              {ct.n_entries.toLocaleString("en-GB")} entries
              {ct.first_seq != null && `, entries ${ct.first_seq} to ${ct.last_seq}`}, checked through entry {ct.through_seq ?? "none"}
            </dd>
          </>
        )}
        <dt>Build</dt>
        <dd className={s.hash}>{report.build_id}</dd>
      </dl>
    </Panel>
  );
}

function PersistencePanel({ p }: { p: IntegrityReport["persistence"] }) {
  return (
    <Panel
      title="Persistence"
      titleId="int-persist-h"
      help={
        <HelpTip title="Persistence">
          Where the records this check reads are kept. A trail kept in memory is lost when the service stops, so nothing recorded in it can be checked later. Label an in-memory launch before any
          examination.
        </HelpTip>
      }
      flush
    >
      <p className={s.label} data-tone={p.fit_for_examination ? "ok" : "warn"} data-testid="persistence-label">
        <Icon name={p.fit_for_examination ? "check" : "warning"} size={14} />
        {p.label}
      </p>
      <dl className={s.facts}>
        <dt>Audit trail</dt>
        <dd>
          {p.audit_trail === "file" ? "Written to a file" : "In memory only"}{" "}
          <span className={g.source}>
            Set by <code>{p.audit_controlled_by}</code>
          </span>
        </dd>
        <dt>Launch</dt>
        <dd>{p.launch_mode === "compose" ? "Docker Compose (named volumes)" : "Local service"}</dd>
        <dt>Head this service wrote</dt>
        <dd className={s.hash}>{p.service_head_seq == null ? "None" : `Entry ${p.service_head_seq} · ${p.service_head_sha256}`}</dd>
      </dl>
    </Panel>
  );
}

function CrossCell({ l }: { l: LogCheck }) {
  const c = l.cross_check;
  if (c.status === "not_applicable") return <span className={g.muted}>{c.detail}</span>;
  const ok = c.status === "consistent";
  return (
    <span>
      <State tone={ok ? "ok" : "danger"} icon={ok ? "check" : "warning"}>
        {ok ? "Consistent" : "Inconsistent"}
      </State>{" "}
      <span className={g.muted}>{c.detail}</span>
    </span>
  );
}

function intactText(l: LogCheck): string {
  if (l.status !== "broken") return INTACT[l.status];
  return l.intact_through_seq == null ? "No entry" : `Entry ${l.intact_through_seq}`;
}

function LogsPanel({ logs, caseId, caseNames }: { logs: LogCheck[]; caseId?: string; caseNames?: Record<string, string> }) {
  const name = (l: LogCheck) => {
    if (!l.case_id || caseId) return LOG_NAME[l.log_id];
    return (
      <>
        {LOG_NAME[l.log_id]},{" "}
        <Link href={`/case/${l.case_id}#integrity`} className={u.link}>
          {caseNames?.[l.case_id] ?? `Case ${l.case_id.slice(0, 8)}`}
        </Link>
      </>
    );
  };
  const cols: Column<LogCheck>[] = [
    { id: "log", header: "Log", cell: name, width: "20%" },
    { id: "status", header: "Chain", cell: (l) => <State {...STATUS[l.status]}>{STATUS[l.status].text}</State>, sortValue: (l) => l.status, width: "10%" },
    { id: "n", header: "Entries", cell: (l) => l.n_entries.toLocaleString("en-GB"), sortValue: (l) => l.n_entries, align: "end", width: "8%" },
    { id: "range", header: "Range checked", cell: range, nowrap: true, width: "11%" },
    {
      id: "head",
      header: "Head",
      cell: (l) =>
        l.head_seq == null ? (
          <span className={g.muted}>None</span>
        ) : (
          <span className={s.hash} title={l.head_sha256 ?? ""}>{`${l.head_seq} · ${short(l.head_sha256)}`}</span>
        ),
      width: "14%",
    },
    { id: "intact", header: "Intact through", cell: intactText, width: "11%" },
    { id: "cross", header: "Cross-check", cell: (l) => <CrossCell l={l} /> },
  ];
  return (
    <>
      <Panel title="Logs checked" titleId="int-logs-h" meta={`${logs.length}`} flush>
        <DataTable caption="Logs checked" hideCaption columns={cols} rows={logs} rowKey={(l) => l.key} rowAttrs={(l) => ({ "data-log": l.key })} />
      </Panel>
      {logs
        .filter((l) => l.problems.length > 0)
        .map((l) => (
          <Panel key={l.key} title={`Where the ${LOG_NAME[l.log_id].toLowerCase()} fails`} titleId={`int-prob-${l.key.replace("/", "-")}`} meta={`${l.n_problems}`} flush>
            <DataTable
              caption={`Problems in ${LOG_NAME[l.log_id].toLowerCase()}`}
              hideCaption
              columns={[
                { id: "pos", header: "Line in file", cell: (x) => x.position, align: "end", width: "14%" },
                { id: "seq", header: "Entry", cell: (x) => x.seq, align: "end", width: "12%" },
                { id: "code", header: "Problem", cell: (x) => PROBLEM[x.code], width: "22%" },
                { id: "detail", header: "Detail", cell: (x) => x.detail },
              ]}
              rows={l.problems}
              rowKey={(x) => `${x.position}-${x.code}`}
            />
            {l.n_problems > l.problems.length && (
              <p className={g.panelNote}>
                First {l.problems.length} of {l.n_problems} problems.
              </p>
            )}
          </Panel>
        ))}
    </>
  );
}

function OriginalsPanel({ o }: { o: NonNullable<IntegrityReport["originals"]> }) {
  return (
    <Panel title="Originals" titleId="int-orig-h" meta={`${o.n_match} of ${o.n_exhibits} match`} flush>
      <DataTable
        caption="Originals checked"
        hideCaption
        columns={[
          { id: "id", header: "Exhibit", cell: (r) => r.file_id, width: "12%" },
          {
            id: "st",
            header: "Bytes",
            cell: (r) => (
              <State tone={r.status === "match" ? "ok" : "danger"} icon={r.status === "match" ? "check" : "warning"}>
                {ORIGINAL[r.status]}
              </State>
            ),
            width: "30%",
          },
          { id: "sha", header: "SHA-256 recorded at intake", cell: (r) => <span className={s.hash}>{r.recorded_sha256}</span> },
        ]}
        rows={o.rows}
        rowKey={(r) => r.file_id}
        rowAttrs={(r) => ({ "data-exhibit": r.file_id })}
        empty="No exhibits in this case."
      />
    </Panel>
  );
}

function AnchorResult({ anchor }: { anchor: AnchorCheck | null }) {
  if (!anchor) return <p className={s.note}>No saved report chosen: entries after the last head you saved elsewhere are chained, not anchored.</p>;
  if (anchor.status === "rejected") {
    return (
      <p className={s.label} data-tone="warn" data-testid="anchor-rejected">
        <Icon name="warning" size={14} />
        {anchor.detail}
      </p>
    );
  }
  const cols: Column<AnchorLog>[] = [
    { id: "k", header: "Log", cell: (a) => anchorLogName(a.key), width: "16%" },
    {
      id: "st",
      header: "Result",
      cell: (a) => (
        <State tone={bad(a.status) ? "danger" : "ok"} icon={bad(a.status) ? "warning" : "check"}>
          {HEAD[a.status]}
        </State>
      ),
      width: "24%",
    },
    { id: "h", header: "Saved head", cell: (a) => (a.anchored_seq == null ? "None" : <span className={s.hash}>{`${a.anchored_seq} · ${short(a.anchored_sha256)}`}</span>), width: "16%" },
    { id: "u", header: "Not anchored", cell: (a) => (a.unanchored_from_seq == null ? "None" : `From entry ${a.unanchored_from_seq}`), width: "14%" },
    { id: "d", header: "Detail", cell: (a) => a.detail },
  ];
  return (
    <DataTable
      caption="Against the saved report"
      columns={cols}
      rows={anchor.logs}
      rowKey={(a) => a.key}
      rowAttrs={(a) => ({ "data-anchor": a.key })}
      empty="The saved report attests none of these logs."
    />
  );
}

function TrustPanel({ report }: { report: IntegrityReport }) {
  return (
    <>
      <Panel title="Signed checkpoints" titleId="int-ckpt-h" flush>
        <p className={s.label} data-tone="warn" data-testid="checkpoint">
          <Icon name="lock" size={14} />
          Unavailable. {report.checkpoint.reason}
        </p>
      </Panel>
      <Panel title="What verification proves" titleId="int-trust-h" flush>
        <div className={s.trust} data-testid="trust-boundaries">
          <div>
            <h3>A pass proves</h3>
            <ul className={s.list}>
              {report.proves.map((t, i) => (
                <li key={i}>{t}</li>
              ))}
            </ul>
          </div>
          <div>
            <h3>It does not prove</h3>
            <ul className={s.list}>
              {report.does_not_prove.map((t, i) => (
                <li key={i}>{t}</li>
              ))}
            </ul>
          </div>
        </div>
      </Panel>
    </>
  );
}

// ------------------------------------------------------------------------------ view

/** Verify a deployment (no caseId) or one case. `caseNames` labels per-case logs. */
export function IntegrityView({ caseId, caseNames, zone = "UTC" }: { caseId?: string; caseNames?: Record<string, string>; zone?: string }) {
  const [report, setReport] = useState<IntegrityReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState("");
  const [anchor, setAnchor] = useState<unknown>(null);
  const [anchorError, setAnchorError] = useState("");

  const load = useCallback(() => {
    setError("");
    integrityApi
      .read(caseId)
      .then(setReport)
      .catch((e) => setError(errorText(e, "The integrity check could not be run.")));
  }, [caseId]);
  useEffect(load, [load]);

  const pick = async (f: File | undefined) => {
    setAnchorError("");
    setAnchor(null);
    if (!f) return;
    try {
      setAnchor(JSON.parse(await f.text()));
    } catch {
      setAnchorError("That file is not a JSON report.");
    }
  };

  const run = async (what: "check" | "report" | "package") => {
    setBusy(true);
    const who = caseId ? caseId.slice(0, 8) : "deployment";
    try {
      if (what === "package") {
        save(`ryuzaki-integrity-${who}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.zip`, await integrityApi.package(caseId, anchor));
        setLive("Verification package saved and recorded in the audit trail.");
        load();
        return;
      }
      const r = await integrityApi.check(caseId, anchor);
      setReport(r);
      if (what === "report") {
        save(`ryuzaki-integrity-report-${who}-${r.report_sha256.slice(0, 12)}.json`, new Blob([JSON.stringify(r, null, 1)], { type: "application/json" }));
        setLive(`Report saved and recorded (SHA-256 ${r.report_sha256.slice(0, 12)}). Keep a copy away from this computer.`);
      } else {
        setLive(`Checked and recorded: ${r.result === "pass" ? "every check passed" : `${r.n_failures} failed`}.`);
      }
    } catch (e) {
      setLive(errorText(e, "The check could not be run."));
    } finally {
      setBusy(false);
    }
  };

  if (error) {
    return (
      <AvailabilityState kind="error" title="Integrity could not be checked" action={{ label: "Try again", onClick: load }}>
        {error}
      </AvailabilityState>
    );
  }
  if (!report) {
    return (
      <AvailabilityState kind="loading" title="Checking the logs">
        Reading every entry and recomputing its hash.
      </AvailabilityState>
    );
  }

  return (
    <div className={s.stack} data-testid="integrity-view">
      <LiveRegion>{live}</LiveRegion>
      <ResultPanel report={report} zone={zone} onReload={load} busy={busy} />
      <PersistencePanel p={report.persistence} />
      <LogsPanel logs={report.logs} caseId={caseId} caseNames={caseNames} />
      {report.originals && <OriginalsPanel o={report.originals} />}

      <Panel
        title="Check against a saved report"
        titleId="int-anchor-h"
        help={
          <HelpTip title="Saved reports">
            A hash chain cannot show that its newest entries were removed. A report saved earlier and kept apart can: the log must still hold the head that report attests.
          </HelpTip>
        }
        flush
      >
        <div className={s.actions}>
          <label className={g.rowLabel} htmlFor="int-anchor-file">
            Saved report
          </label>
          <input id="int-anchor-file" type="file" accept="application/json,.json" onChange={(e) => void pick(e.target.files?.[0])} />
          <Button variant="primary" small icon="check" onClick={() => void run("check")} disabled={busy}>
            {anchor ? "Check against saved report" : "Check and record"}
          </Button>
        </div>
        {anchorError && (
          <p className={s.note} role="alert">
            {anchorError}
          </p>
        )}
        <AnchorResult anchor={report.anchor} />
      </Panel>

      <Panel title="Portable verification" titleId="int-port-h" flush>
        <div className={s.actions}>
          <Button small icon="download" onClick={() => void run("report")} disabled={busy}>
            Save report
          </Button>
          <Button small icon="package" onClick={() => void run("package")} disabled={busy}>
            Download verification package
          </Button>
        </div>
        <p className={s.note}>
          {caseId
            ? "The package holds report.json, the case's custody and lifecycle logs as stored, and VERIFY.txt. The deployment audit trail is not included (it holds other cases' entries); supply it with --audit-log."
            : "The package holds report.json, the audit trail as stored and VERIFY.txt. Each case's logs are verified from that case's package."}{" "}
          Saving either is recorded in the audit trail. Verify offline with Python and nothing else:
        </p>
        <pre className={s.command}>{`python -m ryuzaki_api.integrity_verify PACKAGE.zip [--anchor OLDER_REPORT.json]${caseId ? " [--audit-log audit.jsonl]" : ""}`}</pre>
      </Panel>

      <TrustPanel report={report} />
    </div>
  );
}
