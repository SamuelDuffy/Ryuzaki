"use client";

// Optional 11: the "Mentions" section of an opened message. The extractor's email addresses and
// handles (and spans the examiner marked) are listed one per row and marked in the text. The
// examiner confirms, retypes, adjusts the span (from a text selection), dismisses, links to an
// entity, unlinks, or undoes the last change. Links are the examiner's assertions only: a shared
// string never links anything, and the row says when the same string appears elsewhere or is
// linked to several entities. Values come from the opened text in this pane, never from the API.
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  announceEntities,
  entitiesApi,
  MENTION_TYPES,
  onEntities,
  STATUS_NAME,
  TYPE_NAME,
  type EntityKind,
  type EntityOut,
  type MentionOut,
  type MentionType,
  type ReviewBody,
} from "@/lib/api/entities";
import type { EvidenceMessageView } from "@/lib/api/types";
import x from "./entities.module.css";
import type { TextMark } from "./MarkedText";
import r from "./review.module.css";
import { useWorkspace } from "./workspace";

const KINDS: EntityKind[] = ["person", "account", "organisation", "other"];
const KIND_NAME: Record<EntityKind, string> = { person: "Person", account: "Account", organisation: "Organisation", other: "Other" };
const ACTION_NAME: Record<string, string> = {
  add: "Marked",
  confirm: "Confirmed",
  retype: "Retyped",
  adjust: "Span adjusted",
  dismiss: "Dismissed",
  link: "Linked",
  unlink: "Unlinked",
  undo: "Undone",
};

/** The page's selection inside the opened message text, in UTF-16 units of that text. */
function selectedSpan(text: string): { start: number; end: number } | null {
  const el = document.querySelector('[data-testid="evidence-text"] p');
  const s = window.getSelection();
  if (!el || !s || s.rangeCount === 0 || s.isCollapsed || el.textContent !== text) return null;
  const range = s.getRangeAt(0);
  if (!el.contains(range.startContainer) || !el.contains(range.endContainer)) return null;
  const pre = document.createRange();
  pre.selectNodeContents(el);
  pre.setEnd(range.startContainer, range.startOffset);
  const start = pre.toString().length;
  const end = start + range.toString().length;
  return end > start ? { start, end } : null;
}

/** One opened message's mentions, and the marks to draw on its text. */
export function useMessageMentions(caseId: string, view: EvidenceMessageView | null) {
  const key = view ? `${view.event.ref.file_id}.${view.event.ref.parse_revision}.${view.event.ref.row_index}.${view.view_sha256}` : "";
  const [data, setData] = useState<{ key: string; mentions: MentionOut[]; error: string | null } | null>(null);
  const [current, setCurrent] = useState<string | null>(null);
  const [again, setAgain] = useState(0);
  useEffect(() => onEntities(() => setAgain((n) => n + 1)), []);
  useEffect(() => {
    if (!view) return;
    let live = true;
    entitiesApi
      .message(caseId, view.event.ref, view.view_sha256)
      .then((m) => live && setData({ key, mentions: m.mentions, error: null }))
      .catch((e: unknown) => live && setData({ key, mentions: [], error: errorText(e, "The mentions could not be read.") }));
    return () => {
      live = false;
    };
    // The view's identity is its key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, key, again]);
  const mentions = data?.key === key ? data.mentions : [];
  const marks: TextMark[] = mentions
    .filter((m) => m.span_status === "resolved")
    .map((m) => ({
      start: m.span.start_utf16,
      end: m.span.end_utf16,
      key: m.mention.mention_id,
      current: m.mention.mention_id === current,
      dismissed: m.status === "dismissed",
    }));
  return { view, mentions, marks, error: data?.key === key ? data.error : null, loading: !!view && data?.key !== key, current, setCurrent };
}

export type MessageMentionsState = ReturnType<typeof useMessageMentions>;

function valueOf(m: MentionOut, text: string): string | null {
  if (m.span_status !== "resolved" || m.span.end_utf16 > text.length) return null;
  return text.slice(m.span.start_utf16, m.span.end_utf16);
}

function sameString(m: MentionOut): string {
  const g = m.group;
  if (!g) return "Span no longer matches this text";
  const parts = [g.n_mentions === 1 ? "Only here" : `Same string ${g.n_mentions} times in the case`];
  if (g.n_namespaces > 1) parts.push(`${g.n_namespaces} namespaces`);
  if (g.entity_ids.length > 1) parts.push(`linked to ${g.entity_ids.length} entities`);
  return parts.join(" · ");
}

function shownValue(m: MentionOut, text: string): string {
  const v = valueOf(m, text);
  if (v !== null) return v;
  return m.span_status === "resolved" ? "Beyond the shown text" : "Unresolved span";
}

type Named = (id: string) => string;

function MentionTable({ mentions, text, current, onPick, entityName }: { mentions: MentionOut[]; text: string; current: string | null; onPick: (id: string | null) => void; entityName: Named }) {
  return (
    <table className={x.table} aria-label="Mentions in this message">
      <thead>
        <tr>
          <th className={x.cMention}>Mention</th>
          <th className={x.cType}>Type</th>
          <th>Review</th>
        </tr>
      </thead>
      <tbody>
        {mentions.map((m) => {
          const id = m.mention.mention_id;
          const on = id === current;
          return (
            <tr key={id} aria-selected={on} data-mention-row={id}>
              <td>
                <button type="button" className={x.pick} onClick={() => onPick(on ? null : id)} aria-pressed={on}>
                  {shownValue(m, text)}
                </button>
                {m.mention.in_quote && <span className={x.sub}>On a quoted line</span>}
              </td>
              <td>
                {TYPE_NAME[m.type]}
                <span className={x.sub}>{m.mention.provenance.source === "extractor" ? `Extractor ${m.mention.provenance.extractor_version}` : "Marked by examiner"}</span>
              </td>
              <td data-testid="mention-review">
                {STATUS_NAME[m.status]}
                {m.entity_id ? ` · refers to ${entityName(m.entity_id)}` : ""}
                <span className={x.sub}>{sameString(m)}</span>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function History({ sel, entityName }: { sel: MentionOut; entityName: Named }) {
  const prov = sel.mention.provenance;
  const detail = (h: MentionOut["history"][number]) => {
    if (h.type) return TYPE_NAME[h.type];
    if (h.entity_id) return entityName(h.entity_id);
    if (h.span) return `characters ${h.span.start}–${h.span.end}`;
    if (h.undoes) return (ACTION_NAME[sel.history.find((o) => o.op_id === h.undoes)?.action ?? ""] ?? "").toLowerCase();
    return "";
  };
  return (
    <table className={x.hist} aria-label="Review history">
      <thead>
        <tr>
          <th>Change</th>
          <th>Detail</th>
          <th>Time (UTC)</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>{prov.source === "extractor" ? "Found" : "Marked"}</td>
          <td>{prov.source === "extractor" ? `${prov.extractor} ${prov.extractor_version}` : "Examiner"}</td>
          <td>–</td>
        </tr>
        {sel.history
          .filter((h) => h.action !== "add")
          .map((h) => (
            <tr key={h.op_id}>
              <td>{ACTION_NAME[h.action]}</td>
              <td>{detail(h)}</td>
              <td>{new Date(h.at).toISOString().slice(0, 16).replace("T", " ")}</td>
            </tr>
          ))}
      </tbody>
    </table>
  );
}

type Act = (action: ReviewBody["action"], extra?: Partial<ReviewBody>, done?: string) => Promise<boolean>;
type Shared = { caseId: string; sel: MentionOut; entities: EntityOut[]; busy: boolean; act: Act; setStatus: (s: string) => void; entityName: Named };

function NewEntity({ caseId, busy, act, setStatus }: Shared) {
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState<EntityKind>("person");
  const makeAndLink = async () => {
    try {
      const e = await entitiesApi.create(caseId, label, kind);
      setLabel("");
      await act("link", { entity_id: e.entity_id }, `Linked to the new entity ${e.label}.`);
    } catch (err) {
      setStatus(errorText(err, "The entity could not be made."));
    }
  };
  return (
    <form
      className={r.inline}
      onSubmit={(e) => {
        e.preventDefault();
        if (label.trim()) void makeAndLink();
      }}
    >
      <label className={r.field}>
        <span>New entity</span>
        <input value={label} maxLength={120} onChange={(e) => setLabel(e.target.value)} aria-label="New entity label" />
      </label>
      <label className={r.field}>
        <span>Kind</span>
        <select value={kind} onChange={(e) => setKind(e.target.value as EntityKind)} aria-label="Entity kind">
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {KIND_NAME[k]}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className={r.btn} disabled={busy || !label.trim()}>
        Make and link
      </button>
    </form>
  );
}

function LinkControls(props: Shared) {
  const { sel, entities, busy, act, entityName } = props;
  const { go } = useWorkspace();
  const [linkTo, setLinkTo] = useState("");
  const linked = sel.entity_id;
  if (linked)
    return (
      <div className={r.inline}>
        <span className={r.live}>Refers to {entityName(linked)} (your assertion).</span>
        <button type="button" className={r.btn} disabled={busy} onClick={() => void act("unlink", {}, "Unlinked.")}>
          Unlink
        </button>
        <button type="button" className={r.btnQuiet} onClick={() => go({ merge: { mn: `e.${linked}` } })}>
          Rows linked to this entity
        </button>
      </div>
    );
  return (
    <>
      <div className={r.inline}>
        <label className={r.field}>
          <span>Link to entity</span>
          <select value={linkTo} onChange={(e) => setLinkTo(e.target.value)} aria-label="Link to entity">
            <option value="">Choose…</option>
            {entities.map((e) => (
              <option key={e.entity_id} value={e.entity_id}>
                {e.label}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className={r.btn} disabled={busy || !linkTo} onClick={() => void act("link", { entity_id: linkTo }, `Linked to ${entityName(linkTo)}.`)}>
          Link
        </button>
      </div>
      <NewEntity {...props} />
    </>
  );
}

function SelectedMention(props: Shared & { spanFromSelection: () => ReviewBody["span"] | null }) {
  const { sel, busy, act, spanFromSelection } = props;
  const { go } = useWorkspace();
  const [retype, setRetype] = useState<MentionType>("name");
  const undone = new Set(sel.history.map((h) => h.undoes).filter(Boolean));
  const canUndo = sel.history.some((h) => h.action !== "add" && h.action !== "undo" && !undone.has(h.op_id));
  const group = sel.group;
  return (
    <div className={r.section} role="group" aria-label="Selected mention">
      <h4>Selected mention</h4>
      <div className={r.states}>
        <button type="button" className={r.btn} disabled={busy || sel.status === "confirmed"} onClick={() => void act("confirm", {}, "Confirmed.")}>
          Confirm
        </button>
        <button type="button" className={r.btn} disabled={busy || sel.status === "dismissed"} onClick={() => void act("dismiss", {}, "Dismissed.")}>
          Dismiss
        </button>
        <button type="button" className={r.btn} disabled={busy || !canUndo} onClick={() => void act("undo", {}, "Last change undone.")}>
          Undo last change
        </button>
      </div>
      <div className={r.inline}>
        <label className={r.field}>
          <span>Type</span>
          <select value={retype} onChange={(e) => setRetype(e.target.value as MentionType)} aria-label="New type">
            {MENTION_TYPES.map((t) => (
              <option key={t} value={t}>
                {TYPE_NAME[t]}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className={r.btn} disabled={busy || retype === sel.type} onClick={() => void act("retype", { type: retype }, `Retyped as ${TYPE_NAME[retype]}.`)}>
          Retype
        </button>
        <button
          type="button"
          className={r.btn}
          disabled={busy}
          onClick={() => {
            const span = spanFromSelection();
            if (span) void act("adjust", { span }, "Span adjusted to the selected text.");
          }}
        >
          Adjust to selected text
        </button>
      </div>
      <LinkControls {...props} />
      {group && group.n_mentions > 1 && (
        <div className={r.inline}>
          <button type="button" className={r.btnQuiet} onClick={() => go({ merge: { mn: `g.${group.group_id}` } })}>
            Rows with the same string
          </button>
        </div>
      )}
      <History sel={sel} entityName={props.entityName} />
    </div>
  );
}

type Send = (body: Omit<ReviewBody, "ref">, done: string) => Promise<boolean>;

function MarkAndExport(props: { caseId: string; view: EvidenceMessageView; mentions: MentionOut[]; busy: boolean; send: Send; spanFromSelection: () => ReviewBody["span"] | null; setStatus: (s: string) => void }) {
  const { caseId, view, mentions, busy, send, spanFromSelection, setStatus } = props;
  const [markType, setMarkType] = useState<MentionType>("name");
  const [withValues, setWithValues] = useState(false);
  const exportMentions = async () => {
    try {
      const ids = mentions.map((m) => m.mention.mention_id);
      const doc = await entitiesApi.exportDoc(caseId, withValues ? { include_values: true, mention_ids: ids } : { mention_ids: ids });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 1)], { type: "application/json" }));
      a.download = `${view.event.ref.file_id}-row${view.event.ref.row_index}-mentions.json`;
      a.click();
      URL.revokeObjectURL(a.href);
      setStatus(withValues ? "Exported with the values (recorded in the case history)." : "Exported without values.");
    } catch (e) {
      setStatus(errorText(e, "The export failed."));
    }
  };
  return (
    <>
      <div className={r.inline}>
        <label className={r.field}>
          <span>Mark selected text as</span>
          <select value={markType} onChange={(e) => setMarkType(e.target.value as MentionType)} aria-label="Mark selected text as">
            {MENTION_TYPES.map((t) => (
              <option key={t} value={t}>
                {TYPE_NAME[t]}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className={r.btn}
          disabled={busy}
          onClick={() => {
            const span = spanFromSelection();
            if (span) void send({ action: "add", type: markType, span }, `Marked as ${TYPE_NAME[markType]}.`);
          }}
        >
          Mark selected text
        </button>
      </div>
      {mentions.length > 0 && (
        <div className={r.inline}>
          <label className={r.anchorPick}>
            <span>
              <input type="checkbox" checked={withValues} onChange={(e) => setWithValues(e.target.checked)} /> Include the values (copies message text)
            </span>
          </label>
          <button type="button" className={r.btnQuiet} onClick={() => void exportMentions()}>
            Export these mentions
          </button>
        </div>
      )}
    </>
  );
}

function useEntityList(caseId: string): EntityOut[] {
  const [entities, setEntities] = useState<EntityOut[]>([]);
  const load = useCallback(() => {
    entitiesApi
      .overview(caseId)
      .then((o) => setEntities(o.entities))
      .catch(() => setEntities([]));
  }, [caseId]);
  useEffect(() => load(), [load]);
  useEffect(() => onEntities(load), [load]);
  return entities;
}

export function MentionsSection({ caseId, state }: { caseId: string; state: MessageMentionsState }) {
  const { view, mentions, error, loading, current, setCurrent } = state;
  const entities = useEntityList(caseId);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  if (!view) return null;
  const sel = mentions.find((m) => m.mention.mention_id === current) ?? null;
  const entityName: Named = (id) => entities.find((e) => e.entity_id === id)?.label ?? "an entity";
  const send: Send = async (body, done) => {
    setBusy(true);
    try {
      const out = await entitiesApi.review(caseId, { ref: view.event.ref, ...body });
      setCurrent(out.mention.mention_id);
      setStatus(done);
      return true;
    } catch (e) {
      setStatus(errorText(e, "The change could not be saved."));
      return false;
    } finally {
      setBusy(false);
      announceEntities();
    }
  };
  const act: Act = (action, extra = {}, done = "Saved.") =>
    sel ? send({ action, mention_id: sel.mention.mention_id, expected_rev: sel.rev, ...extra }, done) : Promise.resolve(false);
  const spanFromSelection = () => {
    const s = selectedSpan(view.text);
    if (!s) setStatus("Select the words in the message text first.");
    return s ? { view_sha256: view.view_sha256, start_utf16: s.start, end_utf16: s.end } : null;
  };
  let body: React.ReactNode = <p className={r.live}>No mentions found in this message.</p>;
  if (loading) body = <p className={r.live}>Reading mentions…</p>;
  else if (mentions.length) body = <MentionTable mentions={mentions} text={view.text} current={current} onPick={setCurrent} entityName={entityName} />;

  return (
    <section className={r.section} aria-label="Mentions" data-testid="mentions-section">
      <h3>Mentions</h3>
      <p className={r.live}>Email addresses and handles found in this text, and spans you marked. A shared string never links anything: links are your assertions.</p>
      {error && (
        <p className={r.warn} role="alert">
          {error}
        </p>
      )}
      {body}
      {sel && <SelectedMention caseId={caseId} sel={sel} entities={entities} busy={busy} act={act} setStatus={setStatus} entityName={entityName} spanFromSelection={spanFromSelection} />}
      <MarkAndExport caseId={caseId} view={view} mentions={mentions} busy={busy} send={send} spanFromSelection={spanFromSelection} setStatus={setStatus} />
      <p className={r.live} role="status" aria-live="polite">
        {status}
      </p>
    </section>
  );
}
