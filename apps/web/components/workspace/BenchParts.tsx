"use client";

// The bench's inputs: account search, account cards and the evidence pool.
import { useState } from "react";
import { instantText } from "@/lib/format/time";
import { Button, DataTable, HelpTip, Panel, type Column } from "@/components/ui";
import type { ParsePreviewResponse } from "@/lib/api/types";
import b from "./ComparisonBench.module.css";

/** A file in the evidence pool: being read, read by the API, or unreadable. */
export type PoolFile = { id: string; file: File } & (
  | { state: "reading" }
  | { state: "read"; preview: ParsePreviewResponse }
  | { state: "error"; error: string }
);
export type AccountRef = { fileId: string; speaker: string };

export const refKey = (p: AccountRef) => `${p.fileId}\u0000${p.speaker}`;

const FORMAT: Partial<Record<string, string>> = {
  discord: "Discord export",
  telegram: "Telegram export",
  whatsapp: "WhatsApp export",
  slack: "Slack export",
  email: "Email",
  mbox: "Mailbox",
  json_chat: "Chat (JSON)",
  txt_chat: "Chat (text)",
  txt_single: "Single text",
  mapped: "Mapped file",
};

function platform(f: PoolFile | undefined): string {
  if (f?.state !== "read") return "";
  const fmt = f.preview.format;
  return (FORMAT[fmt] ?? fmt).replace(" export", "");
}

function dateSpan(first?: string | null, last?: string | null): string {
  if (!first || !last) return "";
  // The app's one formatter, always with its zone.
  return `${instantText(first, "UTC", "date")} to ${instantText(last, "UTC", "date")}`;
}

export function AccountSearch({
  pool,
  label,
  exclude,
  onPick,
}: {
  pool: PoolFile[];
  label: string;
  exclude: Set<string>;
  onPick: (p: AccountRef) => void;
}) {
  const ready = pool.flatMap((f) => (f.state === "read" ? [f] : []));
  const [only, setOnly] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const needle = q.trim().toLowerCase();
  const hits = ready
    .filter((f) => !only || f.id === only)
    .flatMap((f) => f.preview.speakers.map((sp) => ({ f, sp, ref: { fileId: f.id, speaker: sp.speaker } })))
    .filter(({ sp, ref }) => sp.speaker.toLowerCase().includes(needle) && !exclude.has(refKey(ref)))
    .sort((x, y) => y.sp.n_messages - x.sp.n_messages)
    .slice(0, 6);
  const choose = (id: string | null) => {
    setOnly(id);
    setOpen(true);
  };
  if (!ready.length) return <p className={b.empty}>Add files to the evidence pool below, then pick an account here.</p>;
  return (
    <div className={b.search}>
      <div className={b.searchRow}>
        <input
          type="search"
          aria-label={`${label}: search accounts`}
          placeholder="Search accounts by name or ID"
          value={q}
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            setQ(e.target.value);
            setOpen(true);
          }}
        />
        {ready.length > 1 && (
          <select aria-label={`${label}: limit to one file`} value={only ?? ""} onChange={(e) => choose(e.target.value || null)}>
            <option value="">All files</option>
            {ready.map((f) => (
              <option key={f.id} value={f.id}>
                {f.id} · {f.file.name}
              </option>
            ))}
          </select>
        )}
      </div>
      {!open && (
        <p className={b.listHint}>
          {ready.reduce((n, f) => n + f.preview.speakers.length, 0)} accounts in {ready.length} file
          {ready.length === 1 ? "" : "s"}. Click the search box or choose a file to browse.
        </p>
      )}
      {open && (
        <ul className={b.hits}>
          {hits.map(({ f, sp, ref }) => (
            <li key={refKey(ref)}>
              <button type="button" onClick={() => onPick(ref)}>
                <span className={b.hitName}>{sp.speaker}</span>
                <span className={b.hitMeta}>
                  {f.id} · {f.file.name} · {sp.n_messages} messages
                </span>
              </button>
            </li>
          ))}
          {!hits.length && <li className={b.empty}>No matching account.</li>}
        </ul>
      )}
    </div>
  );
}

export function AccountCard({
  account: p,
  file: f,
  tone,
  onRead,
  onRemove,
  onSelect,
  active,
}: {
  account: AccountRef;
  file: PoolFile | undefined;
  tone: "q" | "k";
  onRead: () => void;
  onRemove: () => void;
  /** Open the account in the inspector (case mode). */
  onSelect?: () => void;
  active?: boolean;
}) {
  const sp = f?.state === "read" ? f.preview.speakers.find((x) => x.speaker === p.speaker) : undefined;
  return (
    <li className={b.card} data-tone={tone} data-active={active || undefined}>
      <span className={b.cardMain}>
        {onSelect ? (
          <button type="button" className={`${b.linkBtn} ${b.cardName}`} aria-label={`Details of ${p.speaker}`} onClick={onSelect}>
            {p.speaker}
          </button>
        ) : (
          <strong className={b.cardName}>{p.speaker}</strong>
        )}
        <span className={b.cardMeta}>
          {platform(f)} · {f?.file.name}
        </span>
        <span className={b.cardMeta}>
          {sp?.n_messages ?? 0} messages
          {sp ? ` · ${dateSpan(sp.first_message_utc, sp.last_message_utc)}` : ""}
        </span>
      </span>
      <span className={b.cardActions}>
        <button type="button" className={b.textBtn} aria-label={`Read ${p.speaker}’s messages`} onClick={onRead}>
          Read
        </button>
        <button type="button" className={b.textBtn} aria-label={`Remove ${p.speaker}`} onClick={onRemove}>
          Remove
        </button>
      </span>
    </li>
  );
}

function fileCount(f: PoolFile): string {
  switch (f.state) {
    case "reading":
      return "Reading…";
    case "error":
      return f.error;
    case "read":
      return `${f.preview.speakers.length} accounts · ${f.preview.n_messages} messages`;
  }
}

/** The files compared from, one per row. `sides`: which side uses each file. `onSelect`: the
 *  row opens in the inspector (case mode); without it, Enter on a row reads the whole chat. */
export function EvidencePool({
  pool,
  sides,
  onAdd,
  onDemo,
  onRead,
  active,
  onSelect,
}: {
  pool: PoolFile[];
  sides: (fileId: string) => { q: boolean; k: boolean };
  onAdd: (files: File[]) => void;
  onDemo: (() => void) | null;
  onRead: (f: PoolFile) => void;
  active?: string | null;
  onSelect?: (id: string | null) => void;
}) {
  const [input, setInput] = useState<HTMLInputElement | null>(null);
  const used = (id: string) => {
    const u = sides(id);
    return [u.q && "Questioned", u.k && "Known"].filter(Boolean).join(", ");
  };
  const cols: Column<PoolFile>[] = [
    { id: "id", header: "Exhibit", cell: (f) => <span className={b.badge}>{f.id}</span>, width: "80px", sortValue: (f) => Number(f.id.slice(1)) },
    { id: "name", header: "File", cell: (f) => <strong title={f.file.name}>{f.file.name}</strong>, sortValue: (f) => f.file.name },
    { id: "fmt", header: "Format", cell: (f) => <span className={b.fmt}>{platform(f) || "–"}</span>, width: "120px" },
    { id: "count", header: "Contents", cell: (f) => <span className={f.state === "error" ? b.err : b.count}>{fileCount(f)}</span>, width: "30%" },
    { id: "used", header: "Used as", cell: (f) => used(f.id) || <span className={b.count}>–</span>, width: "140px" },
    {
      id: "read",
      header: <span className={b.count}>Read</span>,
      headerText: "Read",
      cell: (f) =>
        f.state === "read" ? (
          <button
            type="button"
            className={b.textBtn}
            aria-label={`Read the whole chat in ${f.file.name}`}
            onClick={(e) => {
              e.stopPropagation();
              onRead(f);
            }}
          >
            Read
          </button>
        ) : null,
      width: "64px",
    },
  ];
  return (
    <Panel
      title="Evidence pool"
      titleId="p-h"
      meta={pool.length ? `${pool.length} file${pool.length === 1 ? "" : "s"}` : undefined}
      help={
        <HelpTip title="Evidence pool">
          The files the two samples are picked from. In a case these are the case’s message exhibits, and files you add are saved to the case.
          Reading a chat opens the audited reader.
        </HelpTip>
      }
      actions={
        <span className={b.poolActions}>
          {!pool.length && onDemo && (
            <Button small onClick={onDemo}>
              Load demo case
            </Button>
          )}
          <Button small icon="plus" onClick={() => input?.click()}>
            Add files
          </Button>
          <input
            ref={setInput}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              onAdd(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
        </span>
      }
      flush
    >
      {pool.length > 0 && (
        <DataTable
          caption="Files in the evidence pool"
          hideCaption
          columns={cols}
          rows={pool}
          rowKey={(f) => f.id}
          activeKey={onSelect ? (active ?? null) : undefined}
          onActiveChange={onSelect ? (id) => onSelect(id) : undefined}
          onOpen={(f) => {
            if (f.state !== "read") return;
            if (onSelect) onSelect(f.id);
            else onRead(f);
          }}
          rowLabel={(f) => `${f.id} ${f.file.name}`}
        />
      )}
      {!pool.length && <p className={b.hint}>Add chat exports (WhatsApp, Discord, Telegram, Slack, email), or load the synthetic demo case.</p>}
      {pool.some((f) => f.file.name.startsWith("harbour")) && <p className={b.hint}>Demo files are synthetic: every person and message is invented.</p>}
    </Panel>
  );
}
