"use client";

import { useCallback, useEffect, useRef, useState, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import { errorText } from "@/lib/api/client";
import type { CaseChoice, CaseLink, CaseResponse, CaseSummary } from "@/lib/api/types";
import { pairKey, type AliasLink } from "@/lib/aliases";
import { FILES, fileFromPreview, type CaseFile, type SideRef, type WsRules } from "@/lib/demo/caseWorkspace";
import { clientFor } from "@/lib/mode";
import { tagsKey, type FileTags } from "@/lib/tags";
import { CaseHistory } from "./CaseHistory";
import s from "./workspace.module.css";
import b from "./CaseBar.module.css";

/** Next exhibit number: one past the highest E-number in view (ids are never reused). */
export function nextExhibitNumber(files: { id: string }[]): number {
  return Math.max(files.length, ...files.map((f) => Number(/^E(\d+)$/.exec(f.id)?.[1] ?? 0)));
}

type SaveState = "off" | "unsaved" | "saving" | "saved" | "error";

const RETENTION = [7, 30, 90, 365] as const;
const CASE_ID = /^[0-9a-f]{32}$/;

const when = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

const toChoice = (ref: SideRef | null, stored: Set<string>): CaseChoice | null =>
  ref && stored.has(ref.fileId) ? { file_id: ref.fileId, account: ref.account } : null;

/** Links between accounts on stored files only (demo files are never saved). */
const toLinks = (links: AliasLink[], stored: Set<string>): CaseLink[] =>
  links
    .filter((k) => stored.has(k.a.fileId) && stored.has(k.b.fileId))
    .map((k) => ({
      a: { file_id: k.a.fileId, account: k.a.account },
      b: { file_id: k.b.fileId, account: k.b.account },
      source: k.source,
      basis: k.basis ?? null,
      // Trimmed as the service stores it, so a saved link compares equal and isn't re-sent.
      basis_note: k.note?.trim() || null,
    }));

const fromLinks = (links: CaseLink[] | undefined): AliasLink[] =>
  (links ?? []).map((k) => ({
    a: { fileId: k.a.file_id, account: k.a.account },
    b: { fileId: k.b.file_id, account: k.b.account },
    source: k.source,
    basis: k.basis ?? null,
    note: k.basis_note ?? null,
  }));

const linksKey = (links: CaseLink[] | undefined) =>
  fromLinks(links)
    .map((k) => `${pairKey(k.a, k.b)}\u0002${k.source}\u0002${k.basis ?? ""}\u0002${k.note ?? ""}`)
    .join("\u0003");

function sameChoice(a: CaseChoice | null | undefined, c: CaseChoice | null): boolean {
  if (!a || !c) return !a && !c;
  return a.file_id === c.file_id && a.account === c.account;
}

/**
 * Case storage on this machine. Files added to a saved case are stored as they are added;
 * known/questioned choices are saved as they change. Only uploaded files are saved, never the
 * built-in demo files.
 */
export function useSavedCase(w: {
  uploads: MutableRefObject<Map<string, File>>;
  known: SideRef | null;
  questioned: SideRef | null;
  /** Accounts linked as one person (F6): saved with the case like the choices. */
  links: AliasLink[];
  setLinks: (l: AliasLink[]) => void;
  /** Examiner tags (F10): saved per stored file like the choices; never used in scoring. */
  tags: FileTags;
  setTags: Dispatch<SetStateAction<FileTags>>;
  rules: WsRules;
  setFiles: Dispatch<SetStateAction<CaseFile[]>>;
  setKnown: (r: SideRef | null) => void;
  setQuestioned: (r: SideRef | null) => void;
  setSelected: (id: string) => void;
}) {
  const [saved, setSaved] = useState<CaseResponse | null>(null);
  const [state, setState] = useState<SaveState>("off");
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [message, setMessage] = useState("");
  const pending = useRef(0);
  const failed = useRef(false);
  /** The examiner's notes as typed (F3 notes): saved only when they press Save notes. */
  const [notesDraft, setNotesDraft] = useState("");
  /**
   * The saved notes the draft was started from. Every case response carries the notes, so a
   * choice or link saved here can bring back notes saved meanwhile in another tab. Comparing the
   * draft with those would show the other tab's save as "unsaved changes" here, and saving would
   * quietly overwrite it. So the draft is compared with the version it was opened from, and a
   * save sends that revision: the service refuses it (409) if the notes were saved since.
   */
  const [notesBase, setNotesBase] = useState({ revision: 0, text: "" });
  const notesDirty = !!saved && notesDraft !== notesBase.text;
  const loadNotes = (c: CaseResponse | null) => {
    setNotesDraft(c?.notes ?? "");
    setNotesBase({ revision: c?.notes_revision ?? 0, text: c?.notes ?? "" });
  };

  // Notes saved elsewhere (another tab) arrived with a case response: take them when nothing
  // has been typed here; otherwise keep the draft (its save is then refused, never overwrites).
  const savedRevision = saved?.notes_revision;
  useEffect(() => {
    if (!saved || savedRevision === notesBase.revision) return;
    if (notesDraft === notesBase.text) loadNotes(saved);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the saved revision changes
  }, [savedRevision]);

  // Leaving or reloading the page with unsaved notes asks first (the browser's own prompt).
  useEffect(() => {
    if (!notesDirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [notesDirty]);

  const refresh = useCallback(async () => {
    try {
      setCases(await clientFor("live").listCases());
      setState((st) => (st === "off" ? "unsaved" : st));
    } catch {
      setState((st) => (st === "unsaved" ? "off" : st));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  /** Run a write against the saved case, tracking "Saving…" until every write has finished. */
  const write = useCallback(async <T,>(fn: () => Promise<T>, fallback: string): Promise<T | undefined> => {
    pending.current += 1;
    setState("saving");
    try {
      return await fn();
    } catch (e) {
      failed.current = true;
      setMessage(errorText(e, fallback));
      return undefined;
    } finally {
      pending.current -= 1;
      if (pending.current === 0) {
        setState(failed.current ? "error" : "saved");
        failed.current = false;
      }
    }
  }, []);

  const save = async (name: string, retentionDays: number) => {
    const client = clientFor("live");
    const created = await write(async () => {
      let c = await client.createCase({ name, retention_days: retentionDays });
      for (const [id, f] of w.uploads.current) {
        await client.addCaseFile(c.case_id, f, id);
        if (w.tags[id]?.length) await client.setCaseFileTags(c.case_id, id, w.tags[id]);
      }
      const stored = new Set(w.uploads.current.keys());
      const links = toLinks(w.links, stored);
      c = await client.updateCase(c.case_id, {
        known: toChoice(w.known, stored),
        questioned: toChoice(w.questioned, stored),
        ...(links.length ? { links } : {}),
      });
      return c;
    }, "The case could not be saved. Is the Ryuzaki service running?");
    if (!created) {
      // A partly created case stays listed under "Saved cases" so it can be opened or deleted.
      setState("unsaved");
      void refresh();
    } else {
      setSaved(created);
      setMessage(`Saved “${created.name}” with ${created.files.length} file${created.files.length === 1 ? "" : "s"}.`);
      void refresh();
    }
  };

  /** Called by the workspace after a file was read: store it in the open case. */
  const fileAdded = (id: string, f: File) => {
    if (!saved) return;
    const caseId = saved.case_id;
    void write(async () => {
      await clientFor("live").addCaseFile(caseId, f, id);
      setSaved(await clientFor("live").getCase(caseId));
    }, `${id} could not be saved to the case.`);
  };

  // Save the known/questioned choice whenever it changes (only sides on stored files).
  useEffect(() => {
    if (!saved) return;
    const stored = new Set(saved.files.map((f) => f.file_id));
    const known = toChoice(w.known, stored);
    const questioned = toChoice(w.questioned, stored);
    if (sameChoice(saved.choices.known, known) && sameChoice(saved.choices.questioned, questioned)) return;
    const caseId = saved.case_id;
    void write(async () => {
      setSaved(await clientFor("live").updateCase(caseId, { known, questioned }));
    }, "The choice could not be saved to the case.");
  }, [saved, w.known, w.questioned, write]);

  // Save linked accounts whenever they change (only links between stored files).
  useEffect(() => {
    if (!saved) return;
    const links = toLinks(w.links, new Set(saved.files.map((f) => f.file_id)));
    if (linksKey(links) === linksKey(saved.links)) return;
    const caseId = saved.case_id;
    void write(async () => {
      setSaved(await clientFor("live").updateCase(caseId, { links }));
    }, "The linked accounts could not be saved to the case.");
  }, [saved, w.links, write]);

  // Save a stored file's tags whenever they change. The service's cleaned list is taken back,
  // so the two always agree (and this never loops).
  useEffect(() => {
    if (!saved) return;
    const changed = saved.files.filter((f) => tagsKey(w.tags[f.file_id]) !== tagsKey(f.tags));
    if (!changed.length) return;
    const caseId = saved.case_id;
    const setTags = w.setTags;
    for (const f of changed) {
      const want = w.tags[f.file_id] ?? [];
      void write(async () => {
        const out = await clientFor("live").setCaseFileTags(caseId, f.file_id, want);
        setTags((cur) => (tagsKey(cur[out.file_id]) === tagsKey(want) ? { ...cur, [out.file_id]: out.tags ?? [] } : cur));
        setSaved((cur) =>
          cur && cur.case_id === caseId
            ? { ...cur, files: cur.files.map((x) => (x.file_id === out.file_id ? { ...x, tags: out.tags } : x)) }
            : cur,
        );
      }, `The tags on ${f.file_id} could not be saved to the case.`);
    }
  }, [saved, w.tags, w.setTags, write]);

  const open = async (caseId: string) => {
    const client = clientFor("live");
    setMessage("Opening the case…");
    try {
      const c = await client.getCase(caseId);
      const bytes = await Promise.all(c.files.map((f) => client.getCaseFileContent(caseId, f)));
      w.uploads.current = new Map(c.files.map((f, i) => [f.file_id, bytes[i]]));
      const cards = c.files.map((f) => fileFromPreview(f.file_id, f.filename, f.preview, new Date(f.added_at), w.rules));
      w.setFiles(cards);
      const ref = (x: CaseChoice | null | undefined) => (x ? { fileId: x.file_id, account: x.account } : null);
      w.setKnown(ref(c.choices.known));
      w.setQuestioned(ref(c.choices.questioned));
      w.setLinks(fromLinks(c.links));
      w.setTags(Object.fromEntries(c.files.map((f) => [f.file_id, f.tags ?? []])));
      if (cards[0]) w.setSelected(cards[0].id);
      loadNotes(c);
      setSaved(c);
      setState("saved");
      setMessage(`Opened “${c.name}”.`);
    } catch (e) {
      setMessage(errorText(e, "The case could not be opened. Is the Ryuzaki service running?"));
    }
  };

  // "Back to the case" from a report links here with ?case=<id>: reopen that saved case once.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    const url = new URL(window.location.href);
    const id = url.searchParams.get("case");
    if (!id) return;
    url.searchParams.delete("case");
    window.history.replaceState(window.history.state, "", url);
    if (CASE_ID.test(id)) void open(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on first render
  }, []);

  /** Record the examiner's approval of an assistant proposal in the open case's history. */
  const planApproved = (known: SideRef, questioned: SideRef) => {
    if (!saved) return;
    const caseId = saved.case_id;
    void write(
      () =>
        clientFor("live").approvePlan(caseId, {
          tool: "compare_accounts",
          known: { file_id: known.fileId, account: known.account },
          questioned: { file_id: questioned.fileId, account: questioned.account },
        }),
      "The approval could not be recorded in the case history.",
    );
  };

  const remove = async () => {
    if (!saved) return;
    try {
      await clientFor("live").deleteCase(saved.case_id);
    } catch (e) {
      setMessage(errorText(e, "The case could not be deleted. Is the Ryuzaki service running?"));
      return;
    }
    const name = saved.name;
    setSaved(null);
    loadNotes(null);
    setState("unsaved");
    w.uploads.current = new Map();
    w.setFiles(FILES);
    w.setKnown(null);
    w.setQuestioned(null);
    w.setLinks([]);
    w.setTags({});
    w.setSelected(FILES[0].id);
    setMessage(`Deleted “${name}” and its files from this computer.`);
    void refresh();
  };

  /**
   * Save the notes as typed. Returns an error sentence, or null when saved. Kept apart from
   * `write` so a failure is reported once, by the notes panel, not also in the case bar.
   */
  const saveNotes = async (): Promise<string | null> => {
    if (!saved) return "Save the case first.";
    const caseId = saved.case_id;
    try {
      const c = await clientFor("live").updateCase(caseId, { notes: notesDraft, notes_base_revision: notesBase.revision });
      setNotesBase({ revision: c.notes_revision, text: c.notes });
      setSaved(c);
      return null;
    } catch (e) {
      return errorText(e, "The notes could not be saved. Is the Ryuzaki service running?");
    }
  };

  return {
    saved,
    state,
    cases,
    message,
    rules: w.rules,
    save,
    open,
    remove,
    fileAdded,
    planApproved,
    notesDraft,
    setNotesDraft,
    notesDirty,
    saveNotes,
    /** Back to the latest saved notes (also notes saved meanwhile in another tab). */
    discardNotes: () => loadNotes(saved),
  };
}

export type SavedCase = ReturnType<typeof useSavedCase>;

/** Case name, saved state, retention deadline and delete, under the workspace header. */
export function CaseBar({ c }: { c: SavedCase }) {
  const [name, setName] = useState("");
  const [days, setDays] = useState<number>(30);
  const [openId, setOpenId] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [hint, setHint] = useState("");
  const nameInput = useRef<HTMLInputElement>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);
  const keepButton = useRef<HTMLButtonElement>(null);
  const historyButton = useRef<HTMLButtonElement>(null);
  const [showHistory, setShowHistory] = useState(false);

  useEffect(() => {
    if (confirming) keepButton.current?.focus();
  }, [confirming]);

  useEffect(() => {
    if (!c.saved) setShowHistory(false);
  }, [c.saved]);

  const saveNow = () => {
    if (!name.trim()) {
      setHint("Give the case a name first.");
      nameInput.current?.focus();
      return;
    }
    setHint("");
    void c.save(name.trim(), days);
  };

  const stateText =
    c.state === "saving" ? "Saving…" : c.state === "error" ? "Not all changes saved" : "Saved on this computer";

  return (
    <>
    <section aria-label="Saved case" className={b.bar}>
      {c.state === "off" ? (
        <p className={b.note}>Saving a case needs the Ryuzaki service running on this computer.</p>
      ) : c.saved ? (
        <>
          <div className={b.group}>
            <span className={b.label}>Case</span>
            <span className={b.name}>{c.saved.name}</span>
            <span className={c.state === "error" ? b.stateProblem : b.state}>{stateText}</span>
          </div>
          <span className={b.note}>
            Kept until <span className={s.num}>{when(c.saved.delete_after)}</span>, then deleted from this computer
          </span>
          <div className={b.group}>
            <button
              type="button"
              ref={historyButton}
              className={s.secondary}
              aria-expanded={showHistory}
              aria-controls="case-history"
              onClick={() => setShowHistory(!showHistory)}
            >
              Case history
            </button>
            {confirming ? (
              <>
                <span className={b.confirm} id="case-delete-q">
                  Delete this case and its files from this computer?
                </span>
                <button
                  type="button"
                  className={s.secondary}
                  aria-describedby="case-delete-q"
                  onClick={() => {
                    setConfirming(false);
                    void c.remove();
                  }}
                >
                  Delete for good
                </button>
                <button
                  type="button"
                  ref={keepButton}
                  className={s.secondary}
                  onClick={() => {
                    setConfirming(false);
                    requestAnimationFrame(() => deleteButton.current?.focus());
                  }}
                >
                  Keep
                </button>
              </>
            ) : (
              <button type="button" ref={deleteButton} className={s.secondary} onClick={() => setConfirming(true)}>
                Delete case
              </button>
            )}
          </div>
        </>
      ) : (
        <>
          <div className={b.group}>
            <label className={b.field}>
              <span className={b.label}>Case name</span>
              <input
                ref={nameInput}
                className={b.input}
                value={name}
                maxLength={200}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") saveNow();
                }}
              />
            </label>
            <label className={b.field}>
              <span className={b.label}>Keep for</span>
              <select className={b.input} value={days} onChange={(e) => setDays(Number(e.target.value))}>
                {RETENTION.map((d) => (
                  <option key={d} value={d}>
                    {d} days
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className={s.secondary} disabled={c.state === "saving"} onClick={saveNow}>
              {c.state === "saving" ? "Saving…" : "Save case"}
            </button>
          </div>
          <span className={b.note}>Not saved. Added files are read but not kept.</span>
          {c.cases.length > 0 && (
            <div className={b.group}>
              <label className={b.field}>
                <span className={b.label}>Saved cases</span>
                <select className={b.input} value={openId} onChange={(e) => setOpenId(e.target.value)}>
                  <option value="">Choose a case</option>
                  {c.cases.map((x) => (
                    <option key={x.case_id} value={x.case_id}>
                      {x.name} ({x.n_files} file{x.n_files === 1 ? "" : "s"})
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className={s.secondary} disabled={!openId} onClick={() => void c.open(openId)}>
                Open
              </button>
            </div>
          )}
        </>
      )}
      <p className={b.message} role="status">
        {hint || c.message}
      </p>
    </section>
    {showHistory && c.saved && (
      <CaseHistory
        saved={c.saved}
        rules={c.rules}
        onClose={() => {
          setShowHistory(false);
          requestAnimationFrame(() => historyButton.current?.focus());
        }}
      />
    )}
    </>
  );
}
