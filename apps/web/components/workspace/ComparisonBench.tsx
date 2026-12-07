"use client";

// The comparison bench: questioned writing on the left (one account in one file), the known person
// on the right (one or more accounts, possibly across files: the examiner's assumption), the
// evidence pool underneath, and the result right under Compare. Nicknames are display labels only;
// the account names as they appear in the files are always shown and are what the report records.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { clientFor } from "@/lib/mode";
import { SiteNav } from "@/components/site/SiteNav";
import type { ParsePreviewResponse, ReportResponse } from "@/lib/api/types";
import { REASON_TEXT, lrSentence, strength } from "./WorkspaceReport";
import s from "./workspace.module.css";
import b from "./ComparisonBench.module.css";

type PoolFile = {
  id: string;
  file: File;
  preview?: ParsePreviewResponse;
  error?: string;
};
type Pick = { fileId: string; speaker: string };
type Run = { questioned: string; known: string; decision: string };
type Result =
  | { kind: "running" }
  | { kind: "error"; text: string }
  | { kind: "done"; job: string; report: ReportResponse };

const DEMO = [
  "harbour-crew-discord.json",
  "texts-bob25.txt",
  "harbour-tips-telegram.json",
];
const FORMAT: Record<string, string> = {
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
const KIND: Record<string, string> = {
  forum: "forum-style posts",
  irc: "group chat",
  email: "business email",
  email_technical: "technical email",
  sms: "text messages",
};
const POPULATION: Record<string, string> = {
  forum: "forum writers on Reddit",
  irc: "Ubuntu IRC chat users",
  email: "Enron email writers",
  email_technical: "Apache mailing-list writers",
  sms: "NUS SMS texters",
};
const VERDICT: Record<string, string> = {
  SUPPORTS: "Supports",
  INCONSISTENT: "Inconsistent",
  INCONCLUSIVE: "Inconclusive",
};
/** Job states after which the status no longer changes. */
const DONE = new Set(["COMPLETED", "INCONCLUSIVE", "FAILED_PERMANENT", "FAILED_RETRY_EXHAUSTED", "CANCELLED", "EXPIRED"]);
const key = (p: Pick) => `${p.fileId}\u0000${p.speaker}`;
const pct = (v: number | null | undefined) =>
  v == null ? "unavailable" : `${Math.round(v * 1000) / 10} in 100`;

function AccountSearch({
  pool,
  label,
  exclude,
  onPick,
}: {
  pool: PoolFile[];
  label: string;
  exclude: Set<string>;
  onPick: (p: Pick) => void;
}) {
  const ready = pool.filter((f) => f.preview);
  const [only, setOnly] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const needle = q.trim().toLowerCase();
  const hits = ready
    .filter((f) => !only || f.id === only)
    .flatMap((f) => (f.preview?.speakers ?? []).map((sp) => ({ f, sp })))
    .filter(
      ({ f, sp }) =>
        sp.speaker.toLowerCase().includes(needle) &&
        !exclude.has(key({ fileId: f.id, speaker: sp.speaker })),
    )
    .sort((x, y) => y.sp.n_messages - x.sp.n_messages)
    .slice(0, 6);
  if (!ready.length)
    return (
      <p className={b.empty}>
        Add files to the evidence pool below, then pick an account here.
      </p>
    );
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
        <div
          className={b.filters}
          role="group"
          aria-label={`${label}: limit to one file`}
        >
          <button
            type="button"
            aria-pressed={!only}
            onClick={() => {
              setOnly(null);
              setOpen(true);
            }}
          >
            All files
          </button>
          {ready.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={only === f.id}
              onClick={() => {
                setOnly(only === f.id ? null : f.id);
                setOpen(true);
              }}
            >
              {f.id} · {f.file.name}
            </button>
          ))}
        </div>
      )}
      {!open && (
        <p className={b.listHint}>
          {ready.reduce((n, f) => n + (f.preview?.speakers.length ?? 0), 0)}{" "}
          accounts in {ready.length} file
          {ready.length === 1 ? "" : "s"}. Click the search box or a file to
          browse.
        </p>
      )}
      {open && (
        <ul className={b.hits}>
          {hits.map(({ f, sp }) => (
            <li key={key({ fileId: f.id, speaker: sp.speaker })}>
              <button
                type="button"
                onClick={() => onPick({ fileId: f.id, speaker: sp.speaker })}
              >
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

function platform(f: PoolFile | undefined): string {
  const fmt = f?.preview?.format ?? "";
  return (FORMAT[fmt] ?? fmt).replace(" export", "");
}

function span(first?: string | null, last?: string | null): string {
  if (!first || !last) return "";
  const d = (x: string) =>
    new Date(x).toLocaleDateString("en-GB", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  return `${d(first)} – ${d(last)}`;
}

type Rep = NonNullable<ReportResponse["report"]>;
const BANDS = [
  { at: 1, label: "weak" },
  { at: 2, label: "moderate" },
  { at: 3, label: "moderately strong" },
  { at: 4, label: "strong" },
];
const SPAN = 6; // the scale runs from -6 to +6 (log10 likelihood ratio)

/** Evidence scale: where this case's likelihood ratio sits, with the verbal strength bands. */
function EvidenceScale({ lr }: { lr: number }) {
  const pos = (v: number) =>
    `${((Math.max(-SPAN, Math.min(SPAN, v)) + SPAN) / (2 * SPAN)) * 100}%`;
  const ratio = Math.pow(10, Math.abs(lr));
  const times =
    ratio >= 100 ? Math.round(ratio).toLocaleString("en-GB") : ratio.toFixed(1);
  return (
    <figure className={b.fig}>
      <figcaption className={b.figTitle}>Strength of the evidence</figcaption>
      <div
        className={b.scale}
        role="img"
        aria-label={`Likelihood ratio about ${times} to 1 ${lr >= 0 ? "for the same writer" : "for different writers"}`}
      >
        {[-4, -3, -2, -1, 1, 2, 3, 4].map((t) => (
          <span key={t} className={b.tick} style={{ left: pos(t) }} />
        ))}
        <span className={b.mid} style={{ left: pos(0) }} />
        <span className={b.marker} style={{ left: pos(lr) }}>
          <span className={b.markerLabel}>{times}×</span>
        </span>
      </div>
      <div className={b.scaleAxis}>
        <span>Favours different writers</span>
        <span>No information</span>
        <span>Favours the same writer</span>
      </div>
      <p className={b.figNote}>
        Ticks mark the strength bands ({BANDS.map((x) => x.label).join(", ")})
        on each side; the scale is a log scale, so each tick is ten times the
        last.
      </p>
    </figure>
  );
}

const OUTCOMES = [
  ["supports", "Supports", b.segS],
  ["inconclusive", "Inconclusive", b.segN],
  ["inconsistent", "Inconsistent", b.segX],
] as const;

/** How validation pairs with this amount of writing came out, same writer vs different writers. */
function TestOutcomes({ rep }: { rep: Rep }) {
  const cv = rep.case_validation!;
  const rows = [
    ["Same writer", cv.same_author],
    ["Different writers", cv.different_author],
  ] as const;
  return (
    <figure className={b.fig}>
      <figcaption className={b.figTitle}>Outcomes in those tests</figcaption>
      {rows.map(([label, o]) => (
        <div key={label} className={b.outRow}>
          <span className={b.outLabel}>
            {label}
            <span className={b.outN}>{o.n_authors} people</span>
          </span>
          <span
            className={b.stack}
            role="img"
            aria-label={OUTCOMES.map(
              ([k, l]) => `${l} ${pct(o[k].value)}`,
            ).join(", ")}
          >
            {OUTCOMES.map(([k, l, cls]) => {
              const v = (o[k].value ?? 0) * 100;
              return v > 0 ? (
                <span
                  key={k}
                  className={`${b.seg} ${cls} ${rep.decision.toLowerCase() === k ? b.segThis : ""}`}
                  style={{ width: `${v}%` }}
                  title={`${l}: ${pct(o[k].value)}`}
                >
                  {v >= 12 ? `${Math.round(v)}` : ""}
                </span>
              ) : null;
            })}
          </span>
        </div>
      ))}
      <div className={b.key}>
        {OUTCOMES.map(([k, l, cls]) => (
          <span key={k}>
            <i className={`${b.keyDot} ${cls}`} />
            {l}
          </span>
        ))}
      </div>
      <p className={b.figNote}>
        Per 100 test pairs with {cv.condition_known_messages} known and{" "}
        {cv.condition_questioned_messages} questioned messages, on people the
        tool had not seen. Outlined: this case’s answer.
      </p>
    </figure>
  );
}

/** Readable habits: where each side sits among the calibration writers (percentile). */
function Habits({ rep, q, k }: { rep: Rep; q: string; k: string }) {
  const feats = rep.style_features?.features ?? [];
  if (!feats.length) return null;
  return (
    <figure className={b.fig}>
      <figcaption className={b.figTitle}>
        Writing habits compared with everyone
      </figcaption>
      <ul className={b.habits}>
        {feats.map((f) => (
          <li key={f.name}>
            <span className={b.habitLabel}>
              {f.label}
              {f.shared_unusual && (
                <span className={b.shared}>shared and unusual</span>
              )}
            </span>
            <span className={b.habitTrack}>
              <span className={b.habitMid} />
              {f.percentile_known != null && (
                <span
                  className={`${b.habitDot} ${b.dotK}`}
                  style={{
                    left: `calc(7px + ${f.percentile_known} * (100% - 14px) / 100)`,
                  }}
                  title={`${k}: percentile ${Math.round(f.percentile_known)}`}
                />
              )}
              {f.percentile_questioned != null && (
                <span
                  className={`${b.habitDot} ${b.dotQ}`}
                  style={{
                    left: `calc(7px + ${f.percentile_questioned} * (100% - 14px) / 100)`,
                  }}
                  title={`${q}: percentile ${Math.round(f.percentile_questioned)}`}
                />
              )}
            </span>
          </li>
        ))}
      </ul>
      <div className={b.key}>
        <span>
          <i className={`${b.keyDot} ${b.dotQ}`} />
          {q}
        </span>
        <span>
          <i className={`${b.keyDot} ${b.dotK}`} />
          {k}
        </span>
        <span className={b.axisNote}>
          left: rarer than most writers · right: more than most
        </span>
      </div>
      <p className={b.figNote}>
        Each habit is weak evidence on its own; these illustrate the result and
        are not how it was reached.
      </p>
    </figure>
  );
}

type Preset = { questioned: Pick | null; known: Pick | null } | null;

export function ComparisonBench({ caseId = null, preset = null }: { caseId?: string | null; preset?: Preset }) {
  const [pool, setPool] = useState<PoolFile[]>([]);
  const [questioned, setQuestioned] = useState<Pick | null>(null);
  const [known, setKnown] = useState<Pick[]>([]);
  const [nick, setNick] = useState({ questioned: "", known: "" });
  const [addingKnown, setAddingKnown] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const next = useRef(1);
  const [caseName, setCaseName] = useState<string | null>(null);

  // Case mode: the pool is the case's files; new files are saved to the case.
  useEffect(() => {
    if (!caseId) return;
    let live = true;
    (async () => {
      const api = clientFor("live");
      const k = await api.getCase(caseId);
      if (!live) return;
      setCaseName(k.name);
      const files = await Promise.all(
        k.files.map(async (f) => ({
          id: f.file_id,
          file: await api.getCaseFileContent(caseId, f),
          preview: f.preview,
        })),
      );
      if (!live) return;
      next.current =
        Math.max(0, ...k.files.map((f) => Number(f.file_id.slice(1)))) + 1;
      setPool(files);
      // Preselect only accounts that exist in the case's files.
      const has = (p: Pick | null | undefined): p is Pick =>
        !!p && files.some((f) => f.id === p.fileId && f.preview?.speakers.some((x) => x.speaker === p.speaker));
      if (has(preset?.questioned)) setQuestioned(preset.questioned);
      if (has(preset?.known)) setKnown([preset.known]);
    })().catch(() => live && setCaseName("(could not open the case)"));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the preset applies once, on open
  }, [caseId]);

  const addFiles = useCallback(
    async (files: File[]) => {
      const added = files.map((file) => ({ id: `E${next.current++}`, file }));
      setPool((p) => [...p, ...added]);
      for (const f of added) {
        let done: PoolFile;
        try {
          if (caseId) await clientFor("live").addCaseFile(caseId, f.file, f.id);
          done = {
            ...f,
            preview: await clientFor("live").parsePreview(f.file),
          };
        } catch {
          done = {
            ...f,
            error: "Couldn’t read this file. Is the Ryuzaki service running?",
          };
        }
        setPool((p) => p.map((x) => (x.id === f.id ? done : x)));
      }
    },
    [caseId],
  );

  const loadDemo = async () => {
    const files = await Promise.all(
      DEMO.map(
        async (n) =>
          new File([await (await fetch(`/bench-demo/${n}`)).blob()], n),
      ),
    );
    await addFiles(files);
  };

  const byId = (id: string) => pool.find((f) => f.id === id);
  const msgs = (p: Pick) =>
    byId(p.fileId)?.preview?.speakers.find((x) => x.speaker === p.speaker)
      ?.n_messages ?? 0;
  const used = useMemo(
    () =>
      new Set([...(questioned ? [key(questioned)] : []), ...known.map(key)]),
    [questioned, known],
  );
  const side = (id: string) =>
    [
      questioned?.fileId === id && "Q",
      known.some((k) => k.fileId === id) && "K",
    ]
      .filter(Boolean)
      .join(" ");
  const qLabel = questioned ? nick.questioned.trim() || questioned.speaker : "";
  const kLabel = nick.known.trim() || known[0]?.speaker || "";
  const ready = questioned && known.length > 0 && result?.kind !== "running";

  const compare = async () => {
    if (!questioned || !known.length) return;
    const fileOf = (p: Pick) => byId(p.fileId)!.file;
    setResult({ kind: "running" });
    try {
      const api = clientFor("live");
      const [first, ...rest] = known;
      const job = await api.createComparison({
        file_a: fileOf(first),
        speaker_a: first.speaker,
        file_b: fileOf(questioned),
        speaker_b: questioned.speaker,
        ...(caseId
          ? {
              case_id: caseId,
              known_file_id: first.fileId,
              questioned_file_id: questioned.fileId,
            }
          : {}),
        ...(rest.length
          ? {
              pool_a: rest.map((k) => ({
                file: fileOf(k),
                speaker: k.speaker,
                file_id: k.fileId,
              })),
            }
          : {}),
      });
      let status = job;
      for (
        let i = 0;
        i < 90 && !DONE.has(status.status);
        i++
      ) {
        await new Promise((r) => setTimeout(r, 1000));
        status = await api.getStatus(job.job_id);
      }
      const report = await api.getReport(job.job_id);
      setResult({ kind: "done", job: job.job_id, report });
      setRuns((r) => [
        {
          questioned: qLabel,
          known: kLabel,
          decision: report.report?.decision ?? "?",
        },
        ...r,
      ]);
    } catch {
      setResult({
        kind: "error",
        text: "The comparison could not be run. Is the Ryuzaki service running?",
      });
    }
  };

  const card = (p: Pick, tone: "q" | "k", onRemove: () => void) => {
    const f = byId(p.fileId);
    const sp = f?.preview?.speakers.find((x) => x.speaker === p.speaker);
    return (
      <li key={key(p)} className={b.card}>
        <span
          className={`${b.avatar} ${tone === "q" ? b.avatarQ : b.avatarK}`}
          aria-hidden
        >
          {p.speaker
            .replace(/[^\p{L}\p{N}]/gu, "")
            .charAt(0)
            .toUpperCase() || "?"}
        </span>
        <span className={b.cardMain}>
          <strong className={b.cardName}>{p.speaker}</strong>
          <span className={b.cardMeta}>
            {platform(f)} · {f?.file.name}
          </span>
          <span className={b.cardMeta}>
            {sp?.n_messages ?? 0} messages
            {sp ? ` · ${span(sp.first_message_utc, sp.last_message_utc)}` : ""}
          </span>
        </span>
        <button
          type="button"
          className={b.textBtn}
          aria-label={`Remove ${p.speaker}`}
          onClick={onRemove}
        >
          Remove
        </button>
      </li>
    );
  };

  const done = result?.kind === "done" ? result : null;
  const rep = done ? done.report.report : null;
  const cv = rep?.case_validation;
  const others = runs.slice(1).filter((r) => r.questioned === qLabel);

  return (
    <div className={s.root}>
      <SiteNav />
      {caseId && (
        <div className={b.caseBar}>
          <span>
            Working in case <b>{caseName ?? "…"}</b>. Files you add and every
            comparison are saved to it.
          </span>
          <Link href={`/case/${caseId}`}>Back to the case</Link>
        </div>
      )}

      <main className={b.main}>
        <h1 className={b.question}>
          Is the writing of{" "}
          {qLabel ? (
            <span className={`${b.token} ${b.tokenQ}`}>{qLabel}</span>
          ) : (
            <span className={b.slot}>questioned account</span>
          )}{" "}
          consistent with{" "}
          {kLabel ? (
            <span className={`${b.token} ${b.tokenK}`}>{kLabel}</span>
          ) : (
            <span className={b.slot}>known writer</span>
          )}
          , or with someone else?
        </h1>

        <div className={b.sides}>
          <section className={`${b.side} ${b.sideQ}`} aria-labelledby="q-h">
            <header className={b.sideHead}>
              <h2 id="q-h">Questioned writing</h2>
              <span className={b.sideNote}>one account</span>
            </header>
            {questioned ? (
              <>
                <ul className={b.cards}>
                  {card(questioned, "q", () => setQuestioned(null))}
                </ul>
                <label className={b.nick}>
                  <span>Nickname</span>
                  <input
                    value={nick.questioned}
                    onChange={(e) =>
                      setNick({ ...nick, questioned: e.target.value })
                    }
                    placeholder="optional, e.g. Anon"
                  />
                </label>
              </>
            ) : (
              <AccountSearch
                pool={pool}
                label="Questioned"
                exclude={used}
                onPick={setQuestioned}
              />
            )}
          </section>

          <section className={`${b.side} ${b.sideK}`} aria-labelledby="k-h">
            <header className={b.sideHead}>
              <h2 id="k-h">Known writer</h2>
              <span className={b.sideNote}>
                one person, one or more accounts
              </span>
            </header>
            {known.length > 0 && (
              <ul className={b.cards}>
                {known.map((k) =>
                  card(k, "k", () =>
                    setKnown(known.filter((x) => key(x) !== key(k))),
                  ),
                )}
              </ul>
            )}
            {known.length > 1 && !addingKnown && (
              <p className={b.assume}>
                Linked as one person: your assumption, recorded in the report.
              </p>
            )}
            {(!known.length || addingKnown) && (
              <AccountSearch
                pool={pool}
                label="Known"
                exclude={used}
                onPick={(p) => {
                  setKnown([...known, p]);
                  setAddingKnown(false);
                }}
              />
            )}
            {known.length > 0 && !addingKnown && (
              <>
                <button
                  type="button"
                  className={b.linkBtn}
                  onClick={() => setAddingKnown(true)}
                >
                  Add another account of the same person
                </button>
                <label className={b.nick}>
                  <span>Nickname</span>
                  <input
                    value={nick.known}
                    onChange={(e) =>
                      setNick({ ...nick, known: e.target.value })
                    }
                    placeholder="optional, e.g. Bob"
                  />
                </label>
              </>
            )}
          </section>
        </div>

        <div className={b.go}>
          <button
            type="button"
            className={b.compare}
            disabled={!ready}
            onClick={compare}
          >
            {result?.kind === "running" ? "Comparing…" : "Compare"}
          </button>
          {!questioned || !known.length ? (
            <span className={b.goHint}>Choose an account on each side.</span>
          ) : null}
        </div>

        {result && (
          <section
            className={`${b.result} ${rep ? b[`r${rep.decision}`] : ""}`}
            aria-live="polite"
            aria-labelledby="r-h"
          >
            <h2 id="r-h" className={s.srOnly}>
              Result
            </h2>
            {result.kind === "running" && <p>Comparing writing styles…</p>}
            {result.kind === "error" && <p className={b.err}>{result.text}</p>}
            {rep && (
              <>
                <div className={b.verdictRow}>
                  <span className={`${b.verdict} ${b[`v${rep.decision}`]}`}>
                    {VERDICT[rep.decision]}
                  </span>
                  <p className={b.lead}>
                    {rep.decision === "SUPPORTS" &&
                      `The writing of ${qLabel} is consistent with ${kLabel}.`}
                    {rep.decision === "INCONSISTENT" &&
                      `The writing of ${qLabel} differs from ${kLabel}’s more than one person’s usually does.`}
                    {rep.decision === "INCONCLUSIVE" &&
                      (REASON_TEXT[rep.abstention_reason ?? ""] ??
                        "The evidence doesn’t point clearly either way.")}
                  </p>
                </div>
                <div className={b.thisCase}>
                  {rep.log10_likelihood_ratio != null && (
                    <EvidenceScale lr={rep.log10_likelihood_ratio} />
                  )}
                  <dl className={b.caseFacts}>
                    {rep.log10_likelihood_ratio != null && (
                      <div>
                        <dt>Strength</dt>
                        <dd>{strength(rep.log10_likelihood_ratio)}</dd>
                      </div>
                    )}
                    {cv && (
                      <div>
                        <dt>Messages compared</dt>
                        <dd>
                          {cv.case_known_messages} known,{" "}
                          {cv.case_questioned_messages} questioned
                        </dd>
                      </div>
                    )}
                  </dl>
                </div>
                {rep.log10_likelihood_ratio != null && (
                  <p className={b.small}>
                    {lrSentence(rep.log10_likelihood_ratio)}
                  </p>
                )}
                {cv && (
                  <section className={b.reliability} aria-labelledby="rel-h">
                    <h3 id="rel-h">How reliable results like this are</h3>
                    <p className={b.relNote}>
                      From tests on other people with the same amount of
                      writing, not from this case.
                    </p>
                    <div className={b.relGrid}>
                      <dl className={b.relFacts}>
                        <div>
                          <dt>Real matches found</dt>
                          <dd>{pct(cv.same_author.supports.value)}</dd>
                        </div>
                        <div>
                          <dt>Different people wrongly matched</dt>
                          <dd>{pct(cv.different_author.supports.value)}</dd>
                        </div>
                      </dl>
                      <TestOutcomes rep={rep} />
                    </div>
                  </section>
                )}
                <Habits rep={rep} q={qLabel} k={kLabel} />
                {cv && (
                  <p className={b.small}>
                    Read as{" "}
                    {KIND[cv.writing_register] ??
                      cv.writing_register.replaceAll("_", " ")}
                    , and tested against{" "}
                    {POPULATION[cv.writing_register] ??
                      "its calibration writers"}
                    . Test figures are for this amount of writing (
                    {cv.condition_known_messages} known,{" "}
                    {cv.condition_questioned_messages} questioned).
                    {known.length > 1 &&
                      " Known side pools the accounts you linked (your assumption)."}
                  </p>
                )}
                {others.length > 0 && (
                  <p className={b.small}>
                    Also compared in this session for {qLabel}:{" "}
                    {others
                      .map(
                        (r) =>
                          `${r.known} (${VERDICT[r.decision] ?? r.decision})`,
                      )
                      .join(", ")}
                    . Comparisons are never ranked against each other.
                  </p>
                )}
                <Link
                  className={b.full}
                  href={`/report/${encodeURIComponent(done!.job)}`}
                >
                  Full report →
                </Link>
              </>
            )}
          </section>
        )}

        <section className={b.pool} aria-labelledby="p-h">
          <div className={b.poolHead}>
            <h2 id="p-h">Evidence pool</h2>
            <div className={b.poolActions}>
              {!pool.length && !caseId && (
                <button
                  type="button"
                  className={s.secondary}
                  onClick={loadDemo}
                >
                  Load demo case
                </button>
              )}
              <button
                type="button"
                className={s.secondary}
                onClick={() => input.current?.click()}
              >
                + Add files
              </button>
              <input
                ref={input}
                type="file"
                multiple
                hidden
                onChange={(e) => {
                  void addFiles(Array.from(e.target.files ?? []));
                  e.target.value = "";
                }}
              />
            </div>
          </div>
          {!pool.length && (
            <p className={b.hint}>
              Add chat exports (WhatsApp, Discord, Telegram, Slack, email), or
              load the synthetic demo case.
            </p>
          )}
          <ul className={b.files}>
            {pool.map((f) => (
              <li key={f.id} className={b.file}>
                <span className={b.fileTop}>
                  <span className={b.badge}>{f.id}</span>
                  <span className={b.fmt}>{f.preview ? platform(f) : ""}</span>
                  {side(f.id).includes("Q") && (
                    <span className={`${b.used} ${b.usedQ}`}>Questioned</span>
                  )}
                  {side(f.id).includes("K") && (
                    <span className={`${b.used} ${b.usedK}`}>Known</span>
                  )}
                </span>
                <strong>{f.file.name}</strong>
                <span className={b.count}>
                  {f.error
                    ? f.error
                    : f.preview
                      ? `${f.preview.speakers.length} accounts · ${f.preview.n_messages} messages`
                      : "Reading…"}
                </span>
              </li>
            ))}
          </ul>
          {pool.some((f) => f.file.name.startsWith("harbour")) && (
            <p className={b.hint}>
              Demo files are synthetic: every person and message is invented.
            </p>
          )}
        </section>
      </main>
    </div>
  );
}
