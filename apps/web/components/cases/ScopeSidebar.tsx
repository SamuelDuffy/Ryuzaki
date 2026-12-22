"use client";

// The case workspace's one scope, as a left sidebar shared by every module: dates and display
// zone and time policy at the top, then the exhibits (one per row: tag, file, format, messages,
// date span) and the accounts (one per row, grouped by exhibit: the same label in two exhibits
// is two accounts), then the declared export coverage (CoverageDeclarations). Checkboxes
// select; with none ticked a list means "all". The scope lives in
// the URL (lib/caseScope.ts), so moving between modules keeps it. A case with non-message
// exhibits (RP03) also lists them (from the case manifest) and gets an "Evidence types" section
// whose counts are the artifact table's facets over the current scope. `sections` is the slot
// later lanes (search and review facets) add their own sections through.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { artifactsApi, type ArtifactKind, type ManifestExhibit } from "@/lib/api/artifacts";
import type { CaseFileOut } from "@/lib/api/types";
import { fmtDay, scopeBounds, validZone, zoneList, zoneName, type ArtifactKindParam } from "@/lib/caseScope";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { CoverageDeclarations } from "./CoverageDeclarations";
import { recordsByFile } from "./useScopeAccounts";
import { useWorkspace } from "./workspace";
import { buttonClass } from "@/components/ui";

/** One list's ticks. Nothing narrowed (an empty selection) means every row is included and
 *  ticked. Unticking the header clears the ticks so the examiner can pick rows; the scope only
 *  changes when a row is ticked. Ticking every row is the same as nothing narrowed. */
function useTicks(all: string[], selected: string[], set: (next: string[]) => void) {
  const [picking, setPicking] = useState(false);
  const isAll = !selected.length;
  const ticked = (x: string) => (picking ? false : isAll || selected.includes(x));
  const head = { checked: isAll && !picking, indeterminate: !isAll && !picking };
  const flip = (x: string) => {
    let next: string[];
    if (picking) next = [x];
    else if (isAll) next = all.filter((y) => y !== x);
    else next = selected.includes(x) ? selected.filter((y) => y !== x) : [...selected, x];
    setPicking(false);
    if (!next.length) return setPicking(true);
    set(next.length >= all.length && all.every((y) => next.includes(y)) ? [] : [...next].sort());
  };
  const flipHead = () => {
    if (head.checked) return setPicking(true);
    setPicking(false);
    set([]);
  };
  return { ticked, head, flip, flipHead, picking };
}

function HeadBox({ head, onChange, label }: { head: { checked: boolean; indeterminate: boolean }; onChange: () => void; label: string }) {
  return (
    <input
      type="checkbox"
      checked={head.checked}
      ref={(el) => {
        if (el) el.indeterminate = head.indeterminate;
      }}
      onChange={onChange}
      aria-label={label}
      aria-checked={head.indeterminate ? "mixed" : head.checked}
    />
  );
}
const FORMAT: Record<string, string> = {
  discord: "Discord",
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  email: "Email",
  mapped: "Mapped records",
  txt: "Text",
  json: "JSON",
};

export const KIND_NAME: Record<ArtifactKind, string> = {
  message: "Messages",
  record: "Records",
  image: "Images",
  document: "Documents",
  video: "Video",
  audio: "Audio",
  unsupported: "Unsupported files",
};

const READER_NAME: Record<string, string> = {
  image_png: "PNG image",
  device_log_csv: "Device log",
  mp4_timing: "MP4 video",
  location_csv: "Location points",
  carrier_cdr_csv: "Carrier call records",
  unsupported: "Unsupported file",
};

/** A non-message exhibit in words: what it is, then what was read from it. */
function exhibitFacts(x: ManifestExhibit): string {
  if (x.state !== "readable" && x.state !== "unsupported") return "can’t be read now";
  if (x.dimensions) return `${x.dimensions.width} × ${x.dimensions.height} px`;
  if (x.artifact_kind === "record") return `${x.n_artifacts ?? 0} records`;
  if (x.artifact_kind === "video") return `timing read · ${x.n_bytes.toLocaleString("en-GB")} bytes`;
  return `not read · ${x.n_bytes.toLocaleString("en-GB")} bytes`;
}

/** Full-site review: a non-message exhibit is named by its file, like a message exhibit
 *  ("E7-gate-camera.png", then "PNG image · 320 × 240 px"). Before, the row was named by its
 *  reader alone, so eight videos all read "MP4 video". Without the file name (still loading),
 *  the reader names it as before. */
export function exhibitText(x: ManifestExhibit, filename?: string): { name: string; sub: string } {
  const reader = READER_NAME[x.source.importer] ?? KIND_NAME[x.artifact_kind];
  if (!filename) return { name: reader, sub: exhibitFacts(x) };
  return { name: filename, sub: `${reader} · ${exhibitFacts(x)}` };
}

/** The file name of every exhibit (the artifact table's sources), read once per case state. */
function useSourceNames(caseId: string, epoch: number, enabled: boolean): Map<string, string> {
  const [names, setNames] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    artifactsApi
      .page(caseId, { limit: 1 })
      .then((p) => live && setNames(new Map(p.sources.map((x) => [x.file_id, x.filename]))))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [caseId, epoch, enabled]);
  return names;
}

/** The artifact table's kind counts over the scope (counted without the kind filter). */
function useKindCounts(caseId: string, enabled: boolean): Map<string, number> | null {
  const { loc, epoch } = useWorkspace();
  const sc = loc.scope;
  const bounds = scopeBounds(sc);
  const key = enabled ? JSON.stringify([sc.fileIds, sc.accountRefs, bounds.start ?? "", bounds.end ?? "", epoch]) : null;
  const [counts, setCounts] = useState<Map<string, number> | null>(null);
  useEffect(() => {
    if (key === null) return;
    let live = true;
    const [fileIds, accountRefs, start, end] = JSON.parse(key) as [string[], string[], string, string];
    artifactsApi
      .page(caseId, { fileIds, accountRefs, start: start || undefined, end: end || undefined, limit: 1 })
      .then((p) => live && setCounts(new Map(p.facets.kinds.map((k) => [k.kind, k.n_rows]))))
      .catch(() => live && setCounts(null));
    return () => {
      live = false;
    };
  }, [caseId, key]);
  return counts;
}

/** The marker's reason (owner decision, full-site review), on hover and for screen readers. */
export const NAME_ONLY = "known by display name only: two people with this name in the export would be one account";

/** Accounts beyond this many get a filter box. */
const FILTER_FROM = 8;

/** The first and last message time of an exhibit, from its parse preview (UTC instants). */
function span(f: CaseFileOut): [string, string] | null {
  const firsts = f.preview.speakers.map((x) => x.first_message_utc).filter((x): x is string => !!x).sort();
  const lasts = f.preview.speakers.map((x) => x.last_message_utc).filter((x): x is string => !!x).sort();
  const a = firsts[0];
  const z = lasts.at(-1);
  return a && z ? [a, z] : null;
}

function spanText(f: CaseFileOut, tz: string): string {
  const s = span(f);
  if (!s) return "no dated messages";
  const [a, z] = [fmtDay(s[0], tz), fmtDay(s[1], tz)];
  return a === z ? a : `${a} – ${z}`;
}

type ExhibitRow = { id: string; f: CaseFileOut | null; x: ManifestExhibit | null };

export function ScopeSidebar({
  add,
  sections,
  open,
  onToggle,
}: {
  add?: ReactNode;
  /** Extra sidebar sections (search and review facets), shown after the evidence types. */
  sections?: ReactNode;
  open: boolean;
  onToggle: () => void;
}) {
  const { caseData, loc, go, accounts, manifest, epoch } = useWorkspace();
  const sel = loc.scope;
  const [q, setQ] = useState("");
  const badDates = !!(sel.from && sel.to && sel.from > sel.to);
  const zones = useMemo(() => {
    const z = zoneList();
    return z.includes(sel.tz) ? z : [sel.tz, ...z];
  }, [sel.tz]);
  const records = recordsByFile(accounts);
  const active = sel.fileIds.length + sel.accountRefs.length + (sel.from || sel.to ? 1 : 0) + (sel.kinds.length ? 1 : 0);

  // Message exhibits from the case, the others from the manifest, in exhibit order.
  const others = (manifest?.exhibits ?? []).filter((x) => x.artifact_kind !== "message");
  const exhibitRows: ExhibitRow[] = [
    ...caseData.files.map((f) => ({ id: f.file_id, f, x: null })),
    ...others.map((x) => ({ id: x.source.file_id, f: null, x })),
  ].sort((a, b) => Number(a.id.slice(1)) - Number(b.id.slice(1)));
  const kindsPresent = [...new Set<ArtifactKindParam>(["message", ...others.map((x) => x.artifact_kind)])];
  const showTypes = others.length > 0 || sel.kinds.length > 0;
  const kindCounts = useKindCounts(caseData.case_id, showTypes && open);
  const sourceNames = useSourceNames(caseData.case_id, epoch, others.length > 0);

  const shownFiles = sel.fileIds.length ? caseData.files.filter((f) => sel.fileIds.includes(f.file_id)) : caseData.files;
  const list = (accounts?.list ?? []).filter((a) => shownFiles.some((f) => f.file_id === a.fileId));
  const needle = q.trim().toLowerCase();
  const filtered = needle ? list.filter((a) => a.label.toLowerCase().includes(needle)) : list;
  const groups = shownFiles
    .map((f) => ({ f, rows: filtered.filter((a) => a.fileId === f.file_id) }))
    .filter((g) => g.rows.length);

  /** Ticking exhibits keeps only the accounts that are still in them. */
  const setFiles = (fileIds: string[]) => {
    const keep = (accounts?.list ?? []).filter((a) => !fileIds.length || fileIds.includes(a.fileId)).map((a) => a.ref);
    go({ scope: { fileIds, accountRefs: sel.accountRefs.filter((r) => keep.includes(r)) } });
  };
  const files = useTicks(
    exhibitRows.map((r) => r.id),
    sel.fileIds,
    setFiles,
  );
  const kinds = useTicks(kindsPresent, sel.kinds, (next) => go({ scope: { kinds: next as ArtifactKindParam[] } }));
  const accs = useTicks(
    list.map((a) => a.ref),
    sel.accountRefs,
    (accountRefs) => go({ scope: { accountRefs } }),
  );

  if (!open)
    return (
      <aside className={`${m.side} ${m.sideClosed}`} aria-label="Scope">
        <button type="button" className={m.sideToggle} onClick={onToggle} aria-expanded={false} aria-controls="scope-side">
          <span className={m.sideToggleIcon} aria-hidden>
            ›
          </span>
          <span className={m.vertical}>Scope{active ? ` · ${active}` : ""}</span>
        </button>
      </aside>
    );

  const exhibitRow = ({ id, f, x }: ExhibitRow) => {
    if (x) {
      const t = exhibitText(x, sourceNames.get(id));
      return (
        <li key={id}>
          <label className={m.rowLabel} title={t.name}>
            <input type="checkbox" checked={files.ticked(id)} onChange={() => files.flip(id)} aria-label={`${id} ${t.name}`} />
            <span className={`${v.ex} ${m.noShrink}`}>{id}</span>
            <span className={m.rowMain}>
              <span className={m.rowName}>{t.name}</span>
              <span className={m.rowSub}>{t.sub}</span>
            </span>
          </label>
        </li>
      );
    }
    if (!f) return null;
    return (
      <li key={id}>
        <label className={m.rowLabel} title={f.filename}>
          <input
            type="checkbox"
            checked={files.ticked(f.file_id)}
            onChange={() => files.flip(f.file_id)}
            aria-label={`${f.file_id} ${f.filename}`}
          />
          <span className={`${v.ex} ${m.noShrink}`}>{f.file_id}</span>
          <span className={m.rowMain}>
            <span className={m.rowName}>{f.filename}</span>
            <span className={m.rowSub}>
              {FORMAT[f.preview.format] ?? f.preview.format} · {records?.get(f.file_id) ?? f.preview.n_messages} messages
            </span>
            <span className={m.rowSub}>{spanText(f, sel.tz)}</span>
          </span>
        </label>
      </li>
    );
  };

  return (
    <aside className={m.side} aria-label="Scope" id="scope-side" data-testid="scope-bar">
      <div className={m.sideHead}>
        <h2>Scope</h2>
        <button type="button" className={buttonClass("ghost", { small: true })} onClick={onToggle} aria-expanded>
          Hide
        </button>
      </div>

      <section className={m.sideSec} role="group" aria-label={`Dates (${zoneName(sel.tz)})`}>
        <div className={m.dateRow}>
          <label className={m.field}>
            <span>From</span>
            <input type="date" value={sel.from} onChange={(x) => go({ scope: { from: x.target.value } })} />
          </label>
          <label className={m.field}>
            <span>To</span>
            <input type="date" value={sel.to} onChange={(x) => go({ scope: { to: x.target.value } })} />
          </label>
        </div>
        {badDates && (
          <span className={e.warn} role="alert">
            The start is after the end.
          </span>
        )}
        <label className={m.field}>
          <span>Display time zone</span>
          <select aria-label="Display time zone" value={sel.tz} onChange={(x) => validZone(x.target.value) && go({ scope: { tz: x.target.value } })}>
            {zones.map((z) => (
              <option key={z} value={z}>
                {zoneName(z)}
              </option>
            ))}
          </select>
        </label>
        <span className={m.field}>
          <span>Times counted</span>
          <span className={m.segGroup} role="group" aria-label="Time policy">
            <button type="button" className={m.seg} aria-pressed={!sel.assumed} onClick={() => go({ scope: { assumed: false } })}>
              Explicit only
            </button>
            <button
              type="button"
              className={m.seg}
              aria-pressed={sel.assumed}
              onClick={() => go({ scope: { assumed: true } })}
              title="Zoneless source times read as UTC are counted too, and labelled assumed."
            >
              Explicit + assumed
            </button>
          </span>
        </span>
        {(sel.from || sel.to) && (
          <button type="button" className={`${m.link} ${m.start}`} onClick={() => go({ scope: { from: "", to: "" } })}>
            Clear dates
          </button>
        )}
      </section>

      <section className={m.sideSec} role="group" aria-label="Exhibits">
        <label className={m.listHead}>
          <HeadBox head={files.head} onChange={files.flipHead} label="All exhibits" />
          <span>Exhibits</span>
          <span className={m.listCount}>{exhibitRows.length}</span>
        </label>
        <ul className={m.rows}>
          {exhibitRows.map(exhibitRow)}
          {!exhibitRows.length && <li className={m.muted}>No exhibits yet.</li>}
        </ul>
        <div className={m.listFoot}>{add}</div>
      </section>

      {showTypes && (
        <section className={m.sideSec} role="group" aria-label="Evidence types">
          <label className={m.listHead}>
            <HeadBox head={kinds.head} onChange={kinds.flipHead} label="All evidence types" />
            <span>Evidence types</span>
            <span className={m.listCount}>{kindsPresent.length}</span>
          </label>
          <ul className={m.rows}>
            {kindsPresent.map((k) => (
              <li key={k}>
                <label className={m.rowLabel}>
                  <input type="checkbox" checked={kinds.ticked(k)} onChange={() => kinds.flip(k)} aria-label={KIND_NAME[k]} />
                  <span className={m.rowName}>{KIND_NAME[k]}</span>
                  <span className={m.rowNum} data-kind-count={k}>
                    {kindCounts ? (kindCounts.get(k) ?? 0) : "–"}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </section>
      )}

      {sections}

      <section className={m.sideSec} role="group" aria-label="Accounts">
        <label className={m.listHead}>
          <HeadBox head={accs.head} onChange={accs.flipHead} label="All accounts" />
          <span>Accounts</span>
          <span className={m.listCount}>{list.length}</span>
        </label>
        {list.length > FILTER_FROM && (
          <label className={m.field}>
            <span className={m.srOnly}>Filter accounts</span>
            <input type="search" placeholder="Filter accounts" value={q} onChange={(x) => setQ(x.target.value)} />
          </label>
        )}
        {groups.map(({ f, rows }) => (
          <div key={f.file_id} className={m.group}>
            <p className={m.groupHead}>
              <span className={`${v.ex} ${m.noShrink}`}>{f.file_id}</span> <span className={m.rowName}>{f.filename}</span>
            </p>
            <ul className={m.rows}>
              {rows.map((a) => (
                <li key={a.ref}>
                  <label className={m.rowLabel}>
                    <input
                      type="checkbox"
                      checked={accs.ticked(a.ref)}
                      onChange={() => accs.flip(a.ref)}
                      aria-label={`${a.label} in ${a.fileId}`}
                    />
                    <span className={m.rowName}>{a.label}</span>
                    {a.nameOnly && (
                      <span className={m.nameOnly} title={NAME_ONLY}>
                        name only<span className={m.srOnly}>: {NAME_ONLY}</span>
                      </span>
                    )}
                    <span className={m.rowNum}>{a.n}</span>
                  </label>
                </li>
              ))}
            </ul>
          </div>
        ))}
        {accounts && !filtered.length && <p className={m.muted}>{needle ? "No account matches." : "No accounts."}</p>}
        {!accounts && caseData.files.length > 0 && <p className={m.muted}>Reading the accounts…</p>}
        {!caseData.files.length && <p className={m.muted}>No accounts yet.</p>}
        {accounts?.capped && <p className={m.foot}>First 1,000 accounts listed.</p>}
      </section>

      <CoverageDeclarations />
    </aside>
  );
}
