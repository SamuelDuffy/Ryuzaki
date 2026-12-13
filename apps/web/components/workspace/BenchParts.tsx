"use client";

// The bench's inputs: account search, account cards and the evidence pool.
import { useState } from "react";
import type { ParsePreviewResponse } from "@/lib/api/types";
import s from "./workspace.module.css";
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
  const d = (x: string) => new Date(x).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  return `${d(first)} – ${d(last)}`;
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
        <div className={b.filters} role="group" aria-label={`${label}: limit to one file`}>
          <button type="button" aria-pressed={!only} onClick={() => choose(null)}>
            All files
          </button>
          {ready.map((f) => (
            <button key={f.id} type="button" aria-pressed={only === f.id} onClick={() => choose(only === f.id ? null : f.id)}>
              {f.id} · {f.file.name}
            </button>
          ))}
        </div>
      )}
      {!open && (
        <p className={b.listHint}>
          {ready.reduce((n, f) => n + f.preview.speakers.length, 0)} accounts in {ready.length} file
          {ready.length === 1 ? "" : "s"}. Click the search box or a file to browse.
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
}: {
  account: AccountRef;
  file: PoolFile | undefined;
  tone: "q" | "k";
  onRead: () => void;
  onRemove: () => void;
}) {
  const sp = f?.state === "read" ? f.preview.speakers.find((x) => x.speaker === p.speaker) : undefined;
  const initial = p.speaker.replace(/[^\p{L}\p{N}]/gu, "").charAt(0).toUpperCase() || "?";
  return (
    <li className={b.card}>
      <span className={`${b.avatar} ${tone === "q" ? b.avatarQ : b.avatarK}`} aria-hidden>
        {initial}
      </span>
      <span className={b.cardMain}>
        <strong className={b.cardName}>{p.speaker}</strong>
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

/** The files compared from. `sides`: which side uses each file ("q", "k"). */
export function EvidencePool({
  pool,
  sides,
  onAdd,
  onDemo,
  onRead,
}: {
  pool: PoolFile[];
  sides: (fileId: string) => { q: boolean; k: boolean };
  onAdd: (files: File[]) => void;
  onDemo: (() => void) | null;
  onRead: (f: PoolFile) => void;
}) {
  const [input, setInput] = useState<HTMLInputElement | null>(null);
  return (
    <section className={b.pool} aria-labelledby="p-h">
      <div className={b.poolHead}>
        <h2 id="p-h">Evidence pool</h2>
        <div className={b.poolActions}>
          {!pool.length && onDemo && (
            <button type="button" className={s.secondary} onClick={onDemo}>
              Load demo case
            </button>
          )}
          <button type="button" className={s.secondary} onClick={() => input?.click()}>
            + Add files
          </button>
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
        </div>
      </div>
      {!pool.length && (
        <p className={b.hint}>
          Add chat exports (WhatsApp, Discord, Telegram, Slack, email), or load the synthetic demo case.
        </p>
      )}
      <ul className={b.files}>
        {pool.map((f) => (
          <li key={f.id} className={b.file}>
            <span className={b.fileTop}>
              <span className={b.badge}>{f.id}</span>
              <span className={b.fmt}>{platform(f)}</span>
              {sides(f.id).q && <span className={`${b.used} ${b.usedQ}`}>Questioned</span>}
              {sides(f.id).k && <span className={`${b.used} ${b.usedK}`}>Known</span>}
            </span>
            <strong>{f.file.name}</strong>
            <span className={b.fileFoot}>
              <span className={b.count}>{fileCount(f)}</span>
              {f.state === "read" && (
                <button type="button" className={b.textBtn} aria-label={`Read the whole chat in ${f.file.name}`} onClick={() => onRead(f)}>
                  Read
                </button>
              )}
            </span>
          </li>
        ))}
      </ul>
      {pool.some((f) => f.file.name.startsWith("harbour")) && (
        <p className={b.hint}>Demo files are synthetic: every person and message is invented.</p>
      )}
    </section>
  );
}
