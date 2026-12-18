"use client";

// The comparison bench: questioned writing on the left (one account in one file), the known person
// on the right (one or more accounts, possibly across files: the examiner's assumption), the
// evidence pool underneath, and the result right under Compare. Nicknames are display labels only;
// the account names as they appear in the files are always shown and are what the report records.
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ApiError, TERMINAL_STATES, api } from "@/lib/api/client";
import { SiteNav } from "@/components/site/SiteNav";
import type { EvidenceReviewIn, JobStatus, PairInput, ReportResponse } from "@/lib/api/types";
import { AccountCard, AccountSearch, EvidencePool, refKey, type AccountRef, type PoolFile } from "./BenchParts";
import { BenchResult } from "./BenchResult";
import { EvidenceChecks, evidenceBlockText, useEvidenceChecks } from "./PairOptions";
import { GenreConfirm, SpecPanel } from "./SpecPanel";
import { specRefs, useSpec, type SpecRef } from "./useSpec";
import { useReader, type OpenRequest } from "@/components/reader/Reader";
import s from "./workspace.module.css";
import b from "./ComparisonBench.module.css";

type Run = { questioned: string; known: string; decision: string };
type Result =
  | { kind: "running" }
  | { kind: "error"; text: string }
  | { kind: "done"; job: string; report: ReportResponse };
type Preset = { questioned: AccountRef | null; known: AccountRef | null } | null;

const DEMO = ["harbour-crew-discord.json", "texts-bob25.txt", "harbour-tips-telegram.json"];
const UNREADABLE = "Couldn’t read this file. Is the Ryuzaki service running?";
const FAILED = "The comparison could not be run. Is the Ryuzaki service running?";

/** Case mode: the pool is the case's files, and the preset sides apply once, on open. Another case
 *  (client or history navigation) empties the pool and the chosen sides until its files are in.
 *  `loaded` names the pool now shown: the case and the load it came from ("" without a case). */
function useCasePool(
  caseId: string | null,
  preset: Preset,
  pick: {
    setPool: (p: PoolFile[]) => void;
    setQuestioned: (p: AccountRef | null) => void;
    setKnown: (p: AccountRef[]) => void;
  },
) {
  const [caseName, setCaseName] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<string | null>(caseId ? null : "");
  const next = useRef(1);
  const loads = useRef(0);
  // The pool's generation: bumped whenever the case changes, so work started on an earlier pool
  // (an upload still in flight) can tell it no longer applies.
  const gen = useRef(0);
  const first = useRef(true);
  useEffect(() => {
    gen.current++;
    if (!first.current) {
      pick.setPool([]);
      pick.setQuestioned(null);
      pick.setKnown([]);
      setCaseName(null);
      next.current = 1;
    }
    first.current = false;
    setLoaded(caseId ? null : "");
    if (!caseId) return;
    const load = `${caseId}#${++loads.current}`;
    const ac = new AbortController();
    const stopped = () => ac.signal.aborted;
    void (async () => {
      const k = await api.getCase(caseId);
      if (stopped()) return;
      setCaseName(k.name);
      const files = await Promise.all(
        k.files.map(async (f) => ({
          id: f.file_id,
          file: await api.getCaseFileContent(caseId, f),
          state: "read" as const,
          preview: f.preview,
        })),
      );
      if (stopped()) return;
      next.current = Math.max(0, ...k.files.map((f) => Number(f.file_id.slice(1)))) + 1;
      pick.setPool(files);
      // Preselect only accounts that exist in the case's files.
      const has = (p: AccountRef | null | undefined): p is AccountRef =>
        !!p && files.some((f) => f.id === p.fileId && f.preview.speakers.some((x) => x.speaker === p.speaker));
      if (has(preset?.questioned)) pick.setQuestioned(preset.questioned);
      if (has(preset?.known)) pick.setKnown([preset.known]);
      setLoaded(load);
    })().catch(() => !stopped() && setCaseName("(could not open the case)"));
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the preset applies once, on open
  }, [caseId]);
  return { caseName, next, loaded, gen };
}

/** Wait (up to 90 s) for a comparison's report. */
async function waitForReport(job: JobStatus): Promise<{ job: string; report: ReportResponse }> {
  let status = job;
  for (let i = 0; i < 90 && !TERMINAL_STATES.has(status.status); i++) {
    await new Promise((r) => setTimeout(r, 1000));
    status = await api.getStatus(job.job_id);
  }
  return { job: job.job_id, report: await api.getReport(job.job_id) };
}

type WithFile = { ref: AccountRef; file: File };

/** The files and accounts a direct comparison sends: the known side's first account is side A;
 *  any further known accounts are pooled into it. The evidence checks (T07) read exactly this. */
function pairInput(questioned: WithFile, known: WithFile[]): PairInput | null {
  const [first, ...rest] = known;
  if (!first) return null;
  return {
    file_a: first.file,
    speaker_a: first.ref.speaker,
    file_b: questioned.file,
    speaker_b: questioned.ref.speaker,
    ...(rest.length ? { pool_a: rest.map((k) => ({ file: k.file, speaker: k.ref.speaker, file_id: k.ref.fileId })) } : {}),
  };
}

/** Run one comparison and wait (up to 90 s) for its report, with the evidence review (T07). */
async function runComparison(
  caseId: string | null,
  questioned: WithFile,
  known: WithFile[],
  evidenceReview: EvidenceReviewIn | undefined,
): Promise<{ job: string; report: ReportResponse } | null> {
  const input = pairInput(questioned, known);
  const first = known[0];
  if (!input || !first) return null;
  const job = await api.createComparison({
    ...input,
    ...(caseId
      ? { case_id: caseId, known_file_id: first.ref.fileId, questioned_file_id: questioned.ref.fileId }
      : {}),
    ...(evidenceReview ? { evidence_review: evidenceReview } : {}),
  });
  return waitForReport(job);
}

function Nickname({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <label className={b.nick}>
      <span>Nickname</span>
      <input value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} />
    </label>
  );
}

function Token({ text, tone, empty }: { text: string; tone: string | undefined; empty: string }) {
  return text ? <span className={`${b.token} ${tone}`}>{text}</span> : <span className={b.slot}>{empty}</span>;
}

type SideProps = {
  pool: PoolFile[];
  used: Set<string>;
  nick: string;
  onNick: (v: string) => void;
  onRead: (a: AccountRef) => void;
};

const fileOf = (pool: PoolFile[], ref: AccountRef) => pool.find((f) => f.id === ref.fileId);

function QuestionedSide({ account, pool, used, nick, onNick, onRead, onPick }: SideProps & {
  account: AccountRef | null;
  onPick: (p: AccountRef | null) => void;
}) {
  return (
    <section className={`${b.side} ${b.sideQ}`} aria-labelledby="q-h">
      <header className={b.sideHead}>
        <h2 id="q-h">Questioned writing</h2>
        <span className={b.sideNote}>one account</span>
      </header>
      {account ? (
        <>
          <ul className={b.cards}>
            <AccountCard
              account={account}
              file={fileOf(pool, account)}
              tone="q"
              onRead={() => onRead(account)}
              onRemove={() => onPick(null)}
            />
          </ul>
          <Nickname value={nick} onChange={onNick} placeholder="optional, e.g. Anon" />
        </>
      ) : (
        <AccountSearch pool={pool} label="Questioned" exclude={used} onPick={onPick} />
      )}
    </section>
  );
}

function KnownSide({ accounts, pool, used, nick, onNick, onRead, onChange }: SideProps & {
  accounts: AccountRef[];
  onChange: (a: AccountRef[]) => void;
}) {
  const [adding, setAdding] = useState(false);
  const searching = !accounts.length || adding;
  return (
    <section className={`${b.side} ${b.sideK}`} aria-labelledby="k-h">
      <header className={b.sideHead}>
        <h2 id="k-h">Known writer</h2>
        <span className={b.sideNote}>one person, one or more accounts</span>
      </header>
      {accounts.length > 0 && (
        <ul className={b.cards}>
          {accounts.map((k) => (
            <AccountCard
              key={refKey(k)}
              account={k}
              file={fileOf(pool, k)}
              tone="k"
              onRead={() => onRead(k)}
              onRemove={() => onChange(accounts.filter((x) => refKey(x) !== refKey(k)))}
            />
          ))}
        </ul>
      )}
      {accounts.length > 1 && !adding && (
        <p className={b.assume}>Linked as one person: your assumption, recorded in the report.</p>
      )}
      {searching ? (
        <AccountSearch
          pool={pool}
          label="Known"
          exclude={used}
          onPick={(p) => {
            onChange([...accounts, p]);
            setAdding(false);
          }}
        />
      ) : (
        <>
          <button type="button" className={b.linkBtn} onClick={() => setAdding(true)}>
            Add another account of the same person
          </button>
          <Nickname value={nick} onChange={onNick} placeholder="optional, e.g. Bob" />
        </>
      )}
    </section>
  );
}

export function ComparisonBench({
  caseId = null,
  preset = null,
  specRef = null,
}: {
  caseId?: string | null;
  preset?: Preset;
  specRef?: SpecRef | null;
}) {
  const [pool, setPool] = useState<PoolFile[]>([]);
  const [questioned, setQuestioned] = useState<AccountRef | null>(null);
  const [known, setKnown] = useState<AccountRef[]>([]);
  const [nick, setNick] = useState({ questioned: "", known: "" });
  const [result, setResult] = useState<Result | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [status, setStatus] = useState("");
  const { caseName, next, loaded, gen } = useCasePool(caseId, preset, { setPool, setQuestioned, setKnown });
  // Earlier comparisons belong to the case they ran in.
  useEffect(() => setRuns([]), [caseId]);
  const pickSides = useCallback(([q, ...k]: AccountRef[]) => {
    setQuestioned(q ?? null);
    setKnown(k);
  }, []);
  const specMode = !!(caseId && specRef);
  const spec = useSpec(caseId, specMode ? specRef : null, loaded !== null && pool.length > 0, pickSides);
  const [confirmed, setConfirmed] = useState(false);
  const [saving, setSaving] = useState(false);
  const specId = spec.spec?.spec_id;
  useEffect(() => setConfirmed(false), [specId]);
  // The reference the bench was opened on. A save still pending when it changes (client or history
  // navigation) belongs to the earlier one and is dropped: it must not replace the spec now shown.
  let refId = "";
  if (specMode) refId = "spec" in specRef ? `spec:${specRef.spec}` : `pair:${specRef.pair}`;
  const saves = useRef(0);
  useEffect(() => {
    saves.current++;
    setSaving(false);
  }, [caseId, refId]);
  const reader = useReader();
  /** Open the chosen sides in the reader (questioned first), with `focus` in front. */
  const read = (focus: AccountRef) => {
    const sides = [
      ...(questioned ? [{ ref: questioned, role: "questioned" as const }] : []),
      ...known.map((ref) => ({ ref, role: "known" as const })),
    ];
    const reqs = sides.flatMap(({ ref, role }): OpenRequest[] => {
      const file = fileOf(pool, ref)?.file;
      return file ? [{ file, fileId: ref.fileId, speaker: ref.speaker, role, caseId }] : [];
    });
    reader.open(reqs, Math.max(0, reqs.findIndex((q) => q.fileId === focus.fileId && q.speaker === focus.speaker)));
  };

  // Uploads belong to the pool they were added to: once the case changes, their completions are
  // dropped (the same exhibit ID in another case is other evidence) and the rest are not sent.
  const addFiles = async (files: File[], g = gen.current) => {
    if (g !== gen.current) return;
    const added = files.map((file): PoolFile => ({ id: `E${next.current++}`, file, state: "reading" }));
    setPool((p) => [...p, ...added]);
    for (const { id, file } of added) {
      let read: PoolFile;
      try {
        if (caseId) await api.addCaseFile(caseId, file, id);
        read = { id, file, state: "read", preview: await api.parsePreview(file) };
      } catch {
        read = { id, file, state: "error", error: UNREADABLE };
      }
      if (g !== gen.current) return;
      setPool((p) => p.map((x) => (x.id === id ? read : x)));
    }
  };

  const loadDemo = async () => {
    const g = gen.current;
    const files = await Promise.all(DEMO.map(async (n) => new File([await (await fetch(`/bench-demo/${n}`)).blob()], n)));
    await addFiles(files, g);
  };

  const withFile = (ref: AccountRef) => {
    const file = fileOf(pool, ref)?.file;
    return file ? [{ ref, file }] : [];
  };
  const used = new Set([...(questioned ? [refKey(questioned)] : []), ...known.map(refKey)]);
  const sides = (id: string) => ({ q: questioned?.fileId === id, k: known.some((k) => k.fileId === id) });
  const qLabel = questioned ? nick.questioned.trim() || questioned.speaker : "";
  const kLabel = nick.known.trim() || known[0]?.speaker || "";
  // A result belongs to the case and loaded files, the accounts and, in spec mode, the
  // specification it was run on: changing any clears it, so an old verdict is never shown under
  // another case, the new pair's names or another spec, and a run that finishes late is dropped.
  const selection = [questioned ? refKey(questioned) : "", ...known.map(refKey)].join("|");
  const runKey = `${loaded ?? ""}|${selection}#${specMode ? (specId ?? "") : ""}`;
  const current = useRef(runKey);
  useEffect(() => {
    current.current = runKey;
    setResult(null);
  }, [runKey]);

  // T07, direct comparisons (no spec): the evidence checks of exactly what Compare sends, reviewed
  // before Compare as in the workspace. A spec carries its own pinned checks instead.
  const directPair = (): PairInput | null => {
    const [q] = questioned ? withFile(questioned) : [];
    const k = known.flatMap(withFile);
    return q && k.length === known.length ? pairInput(q, k) : null;
  };
  // Keyed to the case's loaded files as well as the accounts: the same exhibit and account names
  // in another case are other evidence, checked afresh.
  const evidenceKey = !specMode && loaded !== null && questioned && known.length ? `${loaded}|${selection}` : null;
  const evidence = useEvidenceChecks(evidenceKey, directPair);

  // T02, spec mode: Compare scores the confirmed specification, and only while the bench shows
  // exactly its accounts; an edit needs a new specification first.
  const pinned = spec.spec;
  const edited = !!pinned && selection !== specRefs(pinned).map(refKey).join("|");
  const specReady =
    spec.state?.kind === "loaded" && spec.state.value.check.status === "ready" && !edited && confirmed;
  // Every submission path (Compare and the genre rerun) needs this: a confirmed, unedited, ready
  // spec in spec mode, and the evidence checks' review otherwise.
  const allowed = specMode ? specReady : !evidence.blocked;
  // Compare also waits until the current case's files are in.
  const ready = loaded !== null && !!questioned && known.length > 0 && result?.kind !== "running" && allowed;

  const saveNewSpec = async () => {
    if (!caseId || !pinned || !questioned) return;
    const token = ++saves.current;
    setSaving(true);
    try {
      const choice = (r: AccountRef) => ({ file_id: r.fileId, account: r.speaker });
      const saved = await api.createSpec(caseId, {
        questioned: choice(questioned),
        known: known.map(choice),
        declared_register: pinned.declared_register,
        model_profile: pinned.model_profile,
        supersedes: pinned.spec_id,
      });
      if (token === saves.current) spec.replace(saved);
    } catch (e) {
      if (token === saves.current) setResult({ kind: "error", text: e instanceof ApiError ? e.message : spec.failed });
    } finally {
      if (token === saves.current) setSaving(false);
    }
  };

  // T03: confirmGenre re-runs the spec with its declared genre confirmed by the examiner.
  const compare = async (confirmGenre?: string) => {
    const [q] = questioned ? withFile(questioned) : [];
    if (!q || !allowed) return;
    const ranOn = runKey;
    setResult({ kind: "running" });
    try {
      const done =
        specMode && pinned && caseId
          ? await waitForReport(await api.runSpec(caseId, pinned.spec_id, pinned.spec_sha256, confirmGenre))
          : await runComparison(caseId, q, known.flatMap(withFile), evidence.review());
      if (!done || current.current !== ranOn) return;
      setResult({ kind: "done", ...done });
      setRuns((r) => [{ questioned: qLabel, known: kLabel, decision: done.report.report.decision }, ...r]);
    } catch (e) {
      // A refused spec run (changed evidence, unconfirmed spec) says why.
      const text = specMode && e instanceof ApiError ? e.message : FAILED;
      if (current.current === ranOn) setResult({ kind: "error", text });
    }
  };

  const rep = result?.kind === "done" ? result.report.report : null;

  return (
    <div className={s.root}>
      <SiteNav />
      {caseId && (
        <div className={b.caseBar}>
          <span>
            Working in case <b>{caseName ?? "…"}</b>. Files you add and every comparison are saved to it.
          </span>
          <Link href={`/case/${caseId}`}>Back to the case</Link>
        </div>
      )}

      <main className={b.main}>
        <h1 className={b.question}>
          Is the writing of <Token text={qLabel} tone={b.tokenQ} empty="questioned account" /> consistent with{" "}
          <Token text={kLabel} tone={b.tokenK} empty="known writer" />, or with someone else?
        </h1>

        <div className={b.sides}>
          <QuestionedSide
            account={questioned}
            pool={pool}
            used={used}
            nick={nick.questioned}
            onNick={(v) => setNick({ ...nick, questioned: v })}
            onPick={setQuestioned}
            onRead={read}
          />
          <KnownSide
            accounts={known}
            pool={pool}
            used={used}
            nick={nick.known}
            onNick={(v) => setNick({ ...nick, known: v })}
            onChange={setKnown}
            onRead={read}
          />
        </div>

        {specMode && spec.state && (
          <SpecPanel
            state={spec.state}
            edited={edited}
            confirmed={confirmed}
            saving={saving}
            onConfirm={setConfirmed}
            onSaveNew={() => void saveNewSpec()}
          />
        )}

        {!specMode && <EvidenceChecks e={evidence} onStatus={setStatus} />}
        <p className={s.srOnly} role="status">
          {status}
        </p>

        <div className={b.go}>
          <button type="button" className={b.compare} disabled={!ready} onClick={() => void compare()}>
            {result?.kind === "running" ? "Comparing…" : "Compare"}
          </button>
          {(!questioned || !known.length) && <span className={b.goHint}>Choose an account on each side.</span>}
          {evidenceKey && evidence.blocked && <span className={b.goHint}>{evidenceBlockText(evidence)}</span>}
        </div>

        {result && (
          <section className={`${b.result} ${rep ? b[`r${rep.decision}`] : ""}`} aria-live="polite" aria-labelledby="r-h">
            <h2 id="r-h" className={s.srOnly}>
              Result
            </h2>
            {result.kind === "running" && <p>Comparing writing styles…</p>}
            {result.kind === "error" && <p className={b.err}>{result.text}</p>}
            {result.kind === "done" && (
              <BenchResult
                job={result.job}
                rep={result.report.report}
                labels={{ q: qLabel, k: kLabel }}
                pooledKnown={known.length > 1}
                others={runs.slice(1).filter((r) => r.questioned === qLabel)}
              />
            )}
            {result.kind === "done" && specMode && rep?.abstention_reason === "genre_not_confirmed" && (
              <GenreConfirm
                check={rep.eligibility?.genre_check ?? null}
                disabled={!specReady}
                onConfirm={(g) => void compare(g)}
              />
            )}
          </section>
        )}

        <EvidencePool
          pool={pool}
          sides={sides}
          onAdd={(f) => void addFiles(f)}
          onDemo={caseId ? null : () => void loadDemo()}
          onRead={(f) => reader.open([{ file: f.file, fileId: f.id, speaker: null, caseId }])}
        />
      </main>
    </div>
  );
}
