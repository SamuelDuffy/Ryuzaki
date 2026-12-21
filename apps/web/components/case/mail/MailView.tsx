"use client";

// Evidence > Mail and containers (FF08). The scoped exhibits that are mailboxes or containers
// (mbox, eml, ZIP, and PST/OST or other archives detected but not opened, with the reason), then
// one exhibit's records or archive members and the content that recurs inside it. A record opens
// in the inspector with its MIME parts in ancestry order (path, parent, byte spans in the
// exhibit), attachment archives listed within explicit limits, a download of any part's or
// member's decoded bytes, and its HTML body rewritten for safe display in a sandboxed frame. The
// listings are metadata only; the HTML view and each download are recorded in the case history.
import { useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  mailApi,
  pointerText,
  type ArchiveListing,
  type ArchiveMember,
  type MailContainer,
  type MailExhibit,
  type MailPointer,
  type MailRecord,
  type HtmlReport,
} from "@/lib/api/mail";
import { caseHash, EMPTY_SCOPE } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import { useLoad, useWorkspace, type Load } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, Facts, HelpTip, Inspector, InspectorSection, Panel, Timestamp, type Column } from "@/components/ui";
import s from "./mail.module.css";

const n = (x: number) => x.toLocaleString("en-GB");
const bytes = (x: number | null | undefined) => (x == null ? "not read" : `${n(x)} B`);
const PROFILE: Record<string, string> = {
  mbox: "mbox mailbox",
  eml: "Single message (eml)",
  pst: "Outlook PST",
  ost: "Outlook OST",
  zip: "ZIP archive",
  gzip: "gzip",
  "7z": "7-Zip",
  rar: "RAR",
  tar: "tar",
};
const ROLE: Record<string, string> = {
  body_plain: "Plain-text body",
  body_html: "HTML body",
  attachment: "Attachment",
  inline: "Inline",
  embedded_message: "Embedded message",
  other: "Structure",
};
const STATE: Record<string, string> = {
  read: "Read",
  directory: "Directory",
  encrypted: "Encrypted: not opened, no password tried",
  over_member_limit: "Not read: over the member size limit",
  over_ratio_limit: "Not read: over the expansion ratio limit",
  over_total_limit: "Not read: per-exhibit read budget used",
  depth_limit: "Not opened: nesting depth limit",
  member_count_limit: "Not listed: member count limit",
  unsupported_method: "Not read: compression method not supported",
  crc_mismatch: "Bytes do not match the stored checksum",
  truncated: "Cut short: data runs past the end",
};
const ISSUE: Record<string, string> = {
  absolute: "absolute path",
  parent_traversal: "parent traversal (..)",
  backslash: "backslash separator",
  drive_letter: "drive letter",
  nul_byte: "NUL byte",
  control_character: "control character",
  empty: "empty name",
  duplicate_name: "duplicate name",
};
const NOT_IMPORTED: Record<string, string> = {
  no_sender: "Not imported: no From address",
  no_plain_body: "Not imported: no plain-text body",
  empty_after_cleaning: "Not imported: empty after quote and signature removal",
  not_imported: "Not added as a message exhibit",
};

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

function parseSel(v: string | undefined): { fileId: string; item: number | null } | null {
  if (!v) return null;
  const [fileId, item] = v.split(".");
  return fileId ? { fileId, item: item === undefined ? null : Number(item) } : null;
}

type MemberRow = {
  key: string;
  depth: number;
  m: ArchiveMember;
  ptr: MailPointer;
  names: (string | null)[];
};

function flatten(listing: ArchiveListing, base: MailPointer, names: (string | null)[], depth = 0): MemberRow[] {
  const out: MemberRow[] = [];
  for (const m of listing.members) {
    const ptr = { ...base, members: [...(base.members ?? []), m.index] };
    const nm = [...names, m.name];
    out.push({ key: ptr.members.join("."), depth, m, ptr, names: nm });
    if (m.archive) out.push(...flatten(m.archive, ptr, nm, depth + 1));
  }
  return out;
}

function Download({ caseId, sha, ptr, name, disabled }: { caseId: string; sha: string; ptr: MailPointer; name: string | null; disabled?: boolean }) {
  const [state, setState] = useState<"idle" | "busy" | "done" | string>("idle");
  const go = async () => {
    setState("busy");
    try {
      const blob = await mailApi.bytes(caseId, ptr, sha);
      save(name?.split(/[\\/]/).pop() || "part.bin", blob);
      setState("done");
    } catch (e) {
      setState(errorText(e, "The bytes could not be read."));
    }
  };
  return (
    <span className={s.dl}>
      <Button
        small
        variant="ghost"
        icon="download"
        onClick={go}
        disabled={disabled || state === "busy"}
        data-testid="mail-download"
        aria-label={`Save bytes of ${pointerText(ptr)}`}
      >
        Save bytes
      </Button>
      {state !== "idle" && state !== "busy" && <span className={s.note}>{state === "done" ? "Saved. Recorded in the case history." : state}</span>}
    </span>
  );
}

function ArchiveTable({
  caseId,
  sha,
  listing,
  base,
  names,
  caption,
}: {
  caseId: string;
  sha: string;
  listing: ArchiveListing;
  base: MailPointer;
  names: (string | null)[];
  caption: string;
}) {
  const rows = useMemo(() => flatten(listing, base, names), [listing, base, names]);
  const cols: Column<MemberRow>[] = [
    {
      id: "name",
      header: "Member",
      cell: (r) => (
        <span className={s.tree} style={{ paddingInlineStart: `${r.depth * 16}px` }}>
          {r.m.name || "(empty name)"}
        </span>
      ),
    },
    {
      id: "issues",
      header: "Name issues",
      cell: (r) => (r.m.issues.length ? r.m.issues.map((i) => ISSUE[i] ?? i).join(", ") : "none"),
    },
    {
      id: "state",
      header: "Read",
      cell: (r) => STATE[r.m.read_state] ?? r.m.read_state,
    },
    {
      id: "size",
      header: "Size",
      cell: (r) => `${n(r.m.declared_size)} B declared, ${n(r.m.compressed_size)} B stored`,
      align: "end",
    },
    {
      id: "at",
      header: "Header offset",
      cell: (r) => n(r.m.local_header_offset),
      align: "end",
      mono: true,
    },
    {
      id: "sha",
      header: "SHA-256",
      cell: (r) => (r.m.sha256 ? r.m.sha256.slice(0, 16) : "not read"),
      mono: true,
    },
    {
      id: "get",
      header: "Bytes",
      cell: (r) => (r.m.read_state === "read" ? <Download caseId={caseId} sha={sha} ptr={r.ptr} name={r.m.name} /> : "unavailable"),
    },
  ];
  return (
    <div data-testid="mail-archive" data-status={listing.status}>
      <p className={s.note}>
        {listing.status === "truncated" ? `${listing.reason} ` : ""}
        {listing.n_members_declared == null ? "Member count not declared." : `${n(listing.n_members_declared)} members declared.`}
        {listing.n_not_listed ? ` ${n(listing.n_not_listed)} not listed (member count limit).` : ""}
        {listing.limits_hit?.length ? ` Limits reached: ${listing.limits_hit.map((h) => STATE[h] ?? h).join("; ")}.` : ""}
      </p>
      <DataTable
        caption={caption}
        hideCaption
        columns={cols}
        rows={rows}
        rowKey={(r) => r.key}
        rowAttrs={(r) => ({
          "data-member": r.names.join("/"),
          "data-state": r.m.read_state,
        })}
        data-testid="mail-members"
      />
    </div>
  );
}

function HtmlBody({ caseId, sha, rec, fileId }: { caseId: string; sha: string; rec: MailRecord; fileId: string }) {
  const [st, setSt] = useState<{ kind: "idle" | "loading" } | { kind: "shown"; html: string; report: HtmlReport } | { kind: "error"; message: string }>({ kind: "idle" });
  if (!rec.has_html) return <p className={s.note}>This record has no HTML body.</p>;
  const open = async () => {
    setSt({ kind: "loading" });
    try {
      const r = await mailApi.html(caseId, { file_id: fileId, item: rec.item, members: [] }, sha);
      setSt({ kind: "shown", html: r.html, report: r.report });
    } catch (e) {
      setSt({
        kind: "error",
        message: errorText(e, "The HTML body could not be read."),
      });
    }
  };
  if (st.kind === "error")
    return (
      <AvailabilityState kind="error" title="HTML body unavailable" inline>
        {st.message}
      </AvailabilityState>
    );
  if (st.kind !== "shown")
    return (
      <div className={s.open}>
        <Button small variant="primary" onClick={open} disabled={st.kind === "loading"} data-testid="mail-html-open">
          {st.kind === "loading" ? "Opening…" : "Show HTML safely"}
        </Button>
        <span className={s.note}>Scripts, remote loads and link targets are removed. Opening is recorded in the case history.</span>
      </div>
    );
  const r = st.report;
  return (
    <div data-testid="mail-html">
      <iframe className={s.frame} title={`HTML body of record ${rec.item}, safe view`} sandbox="" srcDoc={st.html} referrerPolicy="no-referrer" data-testid="mail-html-frame" />
      <Facts
        items={[
          ["Inline images", `${n(r.n_inline_resolved)} shown from this message, ${n(r.n_inline_unresolved)} unavailable`],
          ["Remote resources", `${n(r.n_remote_blocked)} blocked`],
          ["Scripts and handlers", `${n(r.n_scripts_removed)} scripts and ${n(r.n_event_handlers_removed)} event handlers removed`],
          ["Links", `${n(r.n_links_disabled)} kept as text, not followed`],
          ["Styles and other elements", `${n(r.n_styles_removed)} styles and ${n(r.n_elements_removed)} elements removed`],
          ["Character set", `${r.charset ?? "not declared"}${r.truncated ? "; cut at the size limit" : ""}`],
        ]}
      />
    </div>
  );
}

function RecordInspector({ caseId, ex, rec, tz, onClose }: { caseId: string; ex: MailExhibit; rec: MailRecord; tz: string; onClose: () => void }) {
  const fid = ex.container.file_id;
  const sha = ex.container.sha256;
  const evidence = rec.row ? `/case/${caseId}${caseHash({ tab: "evidence", scope: { ...EMPTY_SCOPE, fileIds: [fid] }, params: messageParam(rec.row) })}` : null;
  return (
    <Inspector title={`Mail record ${rec.item} · ${fid}`} subtitle={PROFILE[ex.container.profile]} onClose={onClose} widenable>
      <div data-testid="mail-record" data-item={rec.item}>
        <InspectorSection id="mail-record" title="Record">
          <Facts
            items={[
              ["Bytes in exhibit", `${n(rec.span.start)} to ${n(rec.span.end)}`],
              ["Message-ID", rec.native_id ?? "absent"],
              ["From", rec.sender ?? "absent"],
              ["Date", rec.date_utc ? <Timestamp key="d" value={rec.date_utc} zone={tz} /> : (rec.date_native ?? "absent")],
              ["As written", rec.date_native ?? "absent"],
              [
                "Message row",
                evidence && rec.row ? (
                  <a key="r" href={evidence} data-testid="mail-row-link">{`${fid} row ${rec.row.row_index}`}</a>
                ) : (
                  (NOT_IMPORTED[rec.not_imported ?? ""] ?? "none")
                ),
              ],
              ["Protection", rec.encrypted_body ? "Encrypted body: not decrypted" : "none stated"],
              ["Byte spans", rec.spans_resolved ? "resolved for every part" : "withheld: the boundary scan and the MIME parser disagree"],
            ]}
          />
        </InspectorSection>
        <InspectorSection
          id="mail-parts"
          title="Parts"
          help={
            <HelpTip title="Parts" align="end">
              Every MIME part in ancestry order. The path follows IMAP section numbers (2.1 is the first child of 2). Spans are byte offsets in the exhibit as stored; sizes and
              hashes are of the decoded bytes. Nothing is extracted or copied: Save bytes decodes the part from the exhibit and records it.
            </HelpTip>
          }
        >
          <table className={s.parts} data-testid="mail-parts">
            <caption className={s.srOnly}>MIME parts of record {rec.item}</caption>
            <thead>
              <tr>
                <th scope="col">Part</th>
                <th scope="col">Type and role</th>
                <th scope="col">Name</th>
                <th scope="col">Decoded</th>
                <th scope="col">Body bytes in exhibit</th>
                <th scope="col">Bytes</th>
              </tr>
            </thead>
            <tbody>
              {rec.parts.map((p) => (
                <tr key={p.path} data-part={p.path} data-role={p.role} data-parent={p.parent ?? ""}>
                  <td className={s.mono} style={{ paddingInlineStart: `${8 + p.depth * 14}px` }}>
                    {p.path}
                  </td>
                  <td>
                    {p.content_type}
                    <span className={s.sub}>
                      {ROLE[p.role]}
                      {p.content_id ? `, Content-ID ${p.content_id}` : ""}
                    </span>
                  </td>
                  <td>{p.filename ?? "none"}</td>
                  <td>
                    {bytes(p.n_bytes)}
                    {p.sha256 && <span className={`${s.sub} ${s.mono}`}>{p.sha256.slice(0, 16)}</span>}
                  </td>
                  <td className={s.mono}>{p.body_span ? `${n(p.body_span.start)}–${n(p.body_span.end)}${p.transfer_encoding ? ` (${p.transfer_encoding})` : ""}` : "withheld"}</td>
                  <td>
                    {p.n_bytes != null ? (
                      <Download
                        caseId={caseId}
                        sha={sha}
                        ptr={{
                          file_id: fid,
                          item: rec.item,
                          part: p.path,
                          members: [],
                        }}
                        name={p.filename ?? null}
                      />
                    ) : (
                      "structure"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rec.n_parts_not_listed > 0 && <p className={s.note}>{n(rec.n_parts_not_listed)} more parts not listed (part limit).</p>}
        </InspectorSection>
        {rec.parts
          .flatMap((p) => (p.archive ? [{ p, listing: p.archive }] : []))
          .map(({ p, listing }) => (
            <InspectorSection key={p.path} id={`mail-archive-${p.path}`} title={`Archive in part ${p.path}${p.filename ? `: ${p.filename}` : ""}`}>
              <ArchiveTable
                caseId={caseId}
                sha={sha}
                listing={listing}
                base={{
                  file_id: fid,
                  item: rec.item,
                  part: p.path,
                  members: [],
                }}
                names={[]}
                caption={`Members of part ${p.path}`}
              />
            </InspectorSection>
          ))}
        <InspectorSection id="mail-html" title="HTML body">
          <HtmlBody key={`${fid}.${rec.item}`} caseId={caseId} sha={sha} rec={rec} fileId={fid} />
        </InspectorSection>
      </div>
    </Inspector>
  );
}

function stateOf<T>(l: Load<T>): T | null {
  if (l.kind === "ready") return l.data;
  return l.kind === "loading" ? l.prev : null;
}

function RepeatsAndLimits({ ex }: { ex: MailExhibit }) {
  return (
    <>
      {ex.repeats.length > 0 && (
        <Panel
          title="Repeated content"
          titleId="mail-rep-h"
          meta={`${n(ex.repeats.length)}`}
          help={
            <HelpTip title="Repeated content">
              The same decoded bytes at several places in this exhibit. Each place is listed by its ancestry; the bytes exist once, in the exhibit, and are never copied out.
            </HelpTip>
          }
        >
          <table className={s.parts} data-testid="mail-repeats">
            <caption className={s.srOnly}>Repeated content in {ex.container.file_id}</caption>
            <thead>
              <tr>
                <th scope="col">SHA-256</th>
                <th scope="col">Size</th>
                <th scope="col">Where</th>
              </tr>
            </thead>
            <tbody>
              {ex.repeats.map((g) => (
                <tr key={g.sha256} data-sha={g.sha256} data-count={g.occurrences.length}>
                  <td className={s.mono}>{g.sha256.slice(0, 16)}</td>
                  <td>{n(g.n_bytes)} B</td>
                  <td>
                    <ul className={s.list}>
                      {g.occurrences.map((o, i) => (
                        <li key={i}>
                          {pointerText(o)}
                          {g.names[i] ? `: ${g.names[i]}` : ""}
                        </li>
                      ))}
                    </ul>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}
      {
        <p className={s.note} data-testid="mail-limits">
          Limits: nesting depth {ex.limits.max_depth}, {n(ex.limits.max_members_per_archive)} members per archive, {n(ex.limits.max_member_bytes)} B per member, expansion ratio{" "}
          {ex.limits.max_ratio}:1, {n(ex.limits.max_read_bytes_total)} B read per exhibit, {n(ex.limits.max_parts_per_record)} parts per record, {n(ex.limits.max_html_bytes)}{" "}
          characters of HTML.
        </p>
      }
    </>
  );
}

export default function MailView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const tz = w.loc.scope.tz;
  const sel = parseSel(w.loc.params.ml);
  const scopeKey = w.loc.scope.fileIds.join(",");
  const [list] = useLoad(`mail:${caseId}:${scopeKey}:${w.epoch}`, () => mailApi.containers(caseId, w.loc.scope.fileIds), "The mail containers could not be read.");
  const containers = stateOf(list)?.containers ?? [];
  const chosen = sel && containers.find((c) => c.file_id === sel.fileId) ? sel.fileId : null;
  const [exState] = useLoad(chosen ? `mailx:${caseId}:${chosen}:${w.epoch}` : null, () => mailApi.exhibit(caseId, chosen ?? ""), "The exhibit could not be read.");
  const ex = stateOf(exState);
  const rec = ex && sel?.item != null ? (ex.records.find((r) => r.item === sel.item) ?? null) : null;

  const cCols: Column<MailContainer>[] = [
    {
      id: "id",
      header: "Exhibit",
      cell: (c) => c.file_id,
      sortValue: (c) => Number(c.file_id.slice(1)),
      width: "80px",
    },
    { id: "name", header: "File name", cell: (c) => c.filename || "unnamed" },
    {
      id: "profile",
      header: "Format",
      cell: (c) => `${PROFILE[c.profile] ?? c.profile}${c.variant ? ` (${c.variant})` : ""}`,
    },
    {
      id: "support",
      header: "Status",
      cell: (c) => (c.support === "read" ? "Read" : `Not read: ${c.reason}`),
    },
    {
      id: "size",
      header: "Size",
      cell: (c) => `${n(c.n_bytes)} B`,
      align: "end",
      sortValue: (c) => c.n_bytes,
    },
    {
      id: "sha",
      header: "SHA-256",
      cell: (c) => c.sha256.slice(0, 16),
      mono: true,
    },
  ];
  const rCols: Column<MailRecord>[] = [
    {
      id: "item",
      header: "Record",
      cell: (r) => r.item,
      sortValue: (r) => r.item,
      width: "72px",
    },
    {
      id: "date",
      header: "Date",
      cell: (r) => (r.date_utc ? <Timestamp value={r.date_utc} zone={tz} /> : (r.date_native ?? "Undated")),
      sortValue: (r) => r.date_utc ?? null,
      nowrap: true,
    },
    { id: "from", header: "From", cell: (r) => r.sender ?? "absent" },
    {
      id: "row",
      header: "Message row",
      cell: (r) => (r.row ? `row ${r.row.row_index}` : (NOT_IMPORTED[r.not_imported ?? ""] ?? "none")),
    },
    {
      id: "parts",
      header: "Parts",
      cell: (r) => `${n(r.n_parts)}: ${n(r.n_attachments)} attached, ${n(r.n_inline)} inline`,
      align: "end",
    },
    {
      id: "flags",
      header: "Body",
      cell: (r) => [r.has_plain && "plain", r.has_html && "HTML", r.encrypted_body && "encrypted"].filter(Boolean).join(", ") || "none",
    },
  ];
  const go = (ml: string) => w.go({ merge: { ml } });

  return (
    <div className={s.root}>
      <Panel
        title="Mailboxes and containers"
        titleId="mail-h"
        meta={`${n(containers.length)}`}
        flush
        help={
          <HelpTip title="Mailboxes and containers">
            Exhibits recognised from their bytes (never the file name) as a mailbox or an archive. mbox, eml and ZIP are read within the limits shown below; PST, OST, gzip, 7-Zip,
            RAR and tar are detected and listed with the reason they are not opened. Nothing is extracted or stored: the exhibit stays the one original copy.
          </HelpTip>
        }
      >
        {list.kind === "error" || list.kind === "unavailable" ? (
          <AvailabilityState kind="error" title="Not read" inline>
            {list.message}
          </AvailabilityState>
        ) : (
          <DataTable
            caption="Mailbox and container exhibits in the scope"
            hideCaption
            columns={cCols}
            rows={containers}
            rowKey={(c) => c.file_id}
            activeKey={chosen}
            onActiveChange={(k) => k && go(k)}
            rowAttrs={(c) => ({
              "data-file": c.file_id,
              "data-support": c.support,
            })}
            empty={list.kind === "loading" || list.kind === "idle" ? "Reading…" : "No mailbox or container in the scope."}
            data-testid="mail-containers"
          />
        )}
      </Panel>
      {ex && ex.container.support === "unsupported" && (
        <AvailabilityState kind="unavailable" title={`${ex.container.file_id} is not read`} data-testid="mail-unsupported">
          {ex.container.reason} {ex.container.variant ? `Header: ${ex.container.variant}.` : ""}
        </AvailabilityState>
      )}
      {ex && ex.records.length > 0 && (
        <Panel
          title={`Records in ${ex.container.file_id}`}
          titleId="mail-rec-h"
          meta={`${n(ex.records.length)}${ex.n_records_not_listed ? ` (+${n(ex.n_records_not_listed)} not listed)` : ""}`}
          flush
        >
          <DataTable
            caption={`Mailbox records of ${ex.container.file_id}`}
            hideCaption
            columns={rCols}
            rows={ex.records}
            rowKey={(r) => String(r.item)}
            activeKey={sel?.item != null ? String(sel.item) : null}
            onActiveChange={(k) => go(k == null ? ex.container.file_id : `${ex.container.file_id}.${k}`)}
            rowAttrs={(r) => ({
              "data-item": String(r.item),
              "data-imported": String(!!r.row),
            })}
            data-testid="mail-records"
          />
        </Panel>
      )}
      {ex?.archive && (
        <Panel title={`Members of ${ex.container.file_id}`} titleId="mail-arc-h" meta={ex.archive.status === "read" ? "read" : ex.archive.status} flush>
          <ArchiveTable
            caseId={caseId}
            sha={ex.container.sha256}
            listing={ex.archive}
            base={{ file_id: ex.container.file_id, members: [] }}
            names={[]}
            caption={`Members of ${ex.container.file_id}`}
          />
        </Panel>
      )}
      {ex && <RepeatsAndLimits ex={ex} />}
      {exState.kind === "error" && (
        <AvailabilityState kind="error" title="Exhibit not read" inline>
          {exState.message}
        </AvailabilityState>
      )}
      {ex && rec && <RecordInspector caseId={caseId} ex={ex} rec={rec} tz={tz} onClose={() => go(ex.container.file_id)} />}
    </div>
  );
}
