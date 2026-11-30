"use client";

import { useRef, useState, type ChangeEvent } from "react";
import { errorText } from "@/lib/api/client";
import { clientFor } from "@/lib/mode";
import {
  CASE_TITLE,
  FILES,
  MIN_KNOWN,
  MIN_QUESTIONED,
  REGISTERS,
  RULER_MARKS,
  checkPair,
  fileFromPreview,
  findAccount,
  isUsableFile,
  roleOf,
  rulerPos,
  unreadableFile,
  usesRule,
  type Account,
  type CaseFile,
  type Check,
  type SideRef,
} from "@/lib/demo/caseWorkspace";
import s from "./workspace.module.css";

type Filter = "all" | "usable" | "attention";
type Side = "known" | "questioned";

function tileStatus(f: CaseFile): { text: string; ok: boolean } {
  if (f.origin === "upload" && f.problem)
    return { text: "Couldn’t be read", ok: false };
  if (f.register === "none")
    return { text: "Needs extracting before use", ok: false };
  if (!isUsableFile(f))
    return { text: "Can’t be compared: no calibration", ok: false };
  const usable = f.accounts.filter((a) => a.messages >= MIN_QUESTIONED).length;
  const total = f.accounts.length + (f.smallAccounts?.length ?? 0);
  if (total === 1)
    return {
      text: usable ? "1 account, usable" : "1 account, too short",
      ok: usable > 0,
    };
  if (usable === total)
    return { text: `All ${total} accounts usable`, ok: true };
  return { text: `${usable} of ${total} accounts usable`, ok: usable > 0 };
}

const same = (a: SideRef | null, fileId: string, account: string) =>
  a?.fileId === fileId && a.account === account;

function CheckDot({ tone }: { tone: Check["tone"] }) {
  return <span className={s[`dot_${tone}`]} aria-hidden="true" />;
}

function Slot({
  role,
  side,
  files,
}: {
  role: string;
  side: SideRef | null;
  files: CaseFile[];
}) {
  const x = findAccount(side, files);
  return (
    <span className={x ? `${s.slot} ${s.slotFilled}` : s.slot}>
      <span className={s.slotRole}>{role}</span>
      <span className={s.slotName}>{x ? x.account.name : "Not chosen"}</span>
      <span className={s.slotWhere}>
        {x ? `in ${x.file.id}, ${x.file.name}` : "Pick an account below"}
      </span>
    </span>
  );
}

function Ruler({ n }: { n: number }) {
  return (
    <span className={s.ruler} aria-hidden="true">
      <span className={s.rulerTrack} />
      <span
        className={
          n < MIN_QUESTIONED ? `${s.rulerFill} ${s.rulerFillLow}` : s.rulerFill
        }
        style={{ width: `${rulerPos(n).toFixed(1)}%` }}
      />
      {RULER_MARKS.map((m) => (
        <span
          key={m}
          className={s.rulerMark}
          style={{ left: `${rulerPos(m).toFixed(1)}%` }}
        ></span>
      ))}
    </span>
  );
}

export function CaseWorkspace() {
  const [files, setFiles] = useState<CaseFile[]>(FILES);
  const [reading, setReading] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState("E1");
  const [filter, setFilter] = useState<Filter>("all");
  const [known, setKnown] = useState<SideRef | null>(null);
  const [questioned, setQuestioned] = useState<SideRef | null>(null);
  const [status, setStatus] = useState("");
  const [showSmall, setShowSmall] = useState(false);
  const detailHeading = useRef<HTMLHeadingElement>(null);

  const checks = checkPair(known, questioned, files);
  const problems = checks.filter((c) => c.tone === "problem").length;
  const ready = !!known && !!questioned && problems === 0;
  const blockReason =
    !known || !questioned
      ? "Choose both sides to compare."
      : `Fix ${problems === 1 ? "the problem" : `the ${problems} problems`} above to compare.`;

  const shown = files.filter(
    (f) =>
      filter === "all" ||
      (filter === "usable" ? isUsableFile(f) : !isUsableFile(f)),
  );
  const file = files.find((f) => f.id === selected) ?? files[0];
  const reg = REGISTERS[file.register];
  const filters: { key: Filter; label: string }[] = [
    { key: "all", label: `All ${files.length}` },
    { key: "usable", label: `Usable ${files.filter(isUsableFile).length}` },
    {
      key: "attention",
      label: `Needs attention ${files.filter((f) => !isUsableFile(f)).length}`,
    },
  ];

  /** Assign an account to a side. Pressing the active choice clears it; an account moves off the other side. */
  const pick = (side: Side, fileId: string, account: string) => {
    const mine = side === "known" ? known : questioned;
    const other = side === "known" ? questioned : known;
    const setMine = side === "known" ? setKnown : setQuestioned;
    const setOther = side === "known" ? setQuestioned : setKnown;
    if (same(mine, fileId, account)) {
      setMine(null);
      setStatus(`${account} removed from ${side} writing.`);
      return;
    }
    if (same(other, fileId, account)) setOther(null);
    setMine({ fileId, account });
    setStatus(`${account} set as ${side} writing.`);
  };

  const selectFile = (id: string) => {
    setSelected(id);
    setShowSmall(false);
    if (window.matchMedia("(max-width: 960px)").matches) {
      const reduce = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
      ).matches;
      detailHeading.current?.scrollIntoView({
        behavior: reduce ? "auto" : "smooth",
        block: "start",
      });
      detailHeading.current?.focus({ preventScroll: true });
    }
  };

  const chooseFilter = (key: Filter) => {
    setFilter(key);
    const visible = files.filter(
      (f) =>
        key === "all" ||
        (key === "usable" ? isUsableFile(f) : !isUsableFile(f)),
    );
    if (!visible.some((f) => f.id === selected) && visible[0])
      setSelected(visible[0].id);
  };

  /** Read each chosen file with the local API (counts only come back, never text). */
  const addFiles = async (e: ChangeEvent<HTMLInputElement>) => {
    const chosen = [...(e.target.files ?? [])];
    e.target.value = "";
    if (!chosen.length) return;
    setReading((n) => n + chosen.length);
    setStatus(
      `Reading ${chosen.length} file${chosen.length === 1 ? "" : "s"}…`,
    );
    let next = files.length;
    const added: CaseFile[] = [];
    for (const f of chosen) {
      const id = `E${++next}`;
      const now = new Date();
      try {
        const p = await clientFor("live").parsePreview(f);
        added.push(fileFromPreview(id, f.name, p, now));
      } catch (err) {
        added.push(
          unreadableFile(
            id,
            f.name,
            f.size,
            errorText(
              err,
              "The Ryuzaki service could not be reached. Start it, then add the file again.",
            ),
            now,
          ),
        );
      }
      setReading((n) => n - 1);
    }
    setFiles((cur) => [...cur, ...added]);
    setFilter("all");
    setSelected(added[0].id);
    setStatus(`Added ${added.map((a) => a.id).join(", ")}.`);
  };

  const accountRow = (a: Account, small: boolean) => {
    const kOn = same(known, file.id, a.name);
    const qOn = same(questioned, file.id, a.name);
    return (
      <li key={a.name} className={s.account}>
        <span className={s.accountId}>
          <span className={s.accountName}>{a.name}</span>
          <span className={s.accountMeta}>
            <span className={s.num}>{a.messages.toLocaleString("en-GB")}</span>{" "}
            messages. {roleOf(a)}.
          </span>
        </span>
        <Ruler n={a.messages} />
        <span className={s.picks}>
          <button
            type="button"
            className={s.pick}
            aria-pressed={kOn}
            aria-label={`Use ${a.name} as known writing`}
            disabled={small || !reg.supported || a.messages < MIN_KNOWN}
            onClick={() => pick("known", file.id, a.name)}
          >
            Known
          </button>
          <button
            type="button"
            className={s.pick}
            aria-pressed={qOn}
            aria-label={`Use ${a.name} as questioned writing`}
            disabled={small || !reg.supported || a.messages < MIN_QUESTIONED}
            onClick={() => pick("questioned", file.id, a.name)}
          >
            Questioned
          </button>
        </span>
      </li>
    );
  };

  return (
    <div className={s.root}>
      <header className={s.header}>
        <div className={s.headerLeft}>
          <span className={s.brand}>Ryuzaki</span>
          <h1 className={s.caseTitle}>{CASE_TITLE}</h1>
          <span className={s.demoTag}>Synthetic demo case</span>
        </div>
        <div className={s.headerRight}>
          <span className={s.localNote}>
            <svg
              aria-hidden="true"
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <rect x="4" y="11" width="16" height="10" rx="2" />
              <path d="M8 11V7a4 4 0 0 1 8 0v4" />
            </svg>
            Files stay on this computer
          </span>
          <input
            ref={fileInput}
            type="file"
            multiple
            accept=".txt,.json,.mbox,.eml"
            hidden
            onChange={addFiles}
          />
          <button
            type="button"
            className={s.addFiles}
            onClick={() => fileInput.current?.click()}
            disabled={reading > 0}
          >
            <svg
              aria-hidden="true"
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M12 5v14M5 12h14" />
            </svg>
            {reading > 0 ? `Reading ${reading}…` : "Add files"}
          </button>
        </div>
      </header>

      <main id="main" className={s.body}>
        <section aria-labelledby="q-title" className={s.question}>
          <h2 id="q-title" className={s.questionLabel}>
            The question
          </h2>
          <p className={s.sentence}>
            <span>Was</span>
            <Slot role="Questioned writing" side={questioned} files={files} />
            <span>written by the writer of</span>
            <Slot role="Known writing" side={known} files={files} />
            <span>or by someone else?</span>
          </p>
          <div className={s.checksRow}>
            <ul className={s.checks} aria-live="polite">
              {checks.map((c) => (
                <li
                  key={c.text}
                  className={
                    c.tone === "todo" ? `${s.check} ${s.checkMuted}` : s.check
                  }
                >
                  <CheckDot tone={c.tone} />
                  <span>
                    <span className={s.srOnly}>
                      {c.tone === "ok"
                        ? "Passes: "
                        : c.tone === "problem"
                          ? "Problem: "
                          : "To do: "}
                    </span>
                    {c.text}
                  </span>
                </li>
              ))}
              <li className={`${s.check} ${s.checkMuted}`}>
                <CheckDot tone="todo" />
                <span>The AI-text and topic checks run when you compare.</span>
              </li>
            </ul>
            <div className={s.actions}>
              {!ready && <span className={s.blockReason}>{blockReason}</span>}
              <div className={s.actionButtons}>
                <button
                  type="button"
                  className={s.secondary}
                  disabled={!known && !questioned}
                  onClick={() => {
                    setKnown(questioned);
                    setQuestioned(known);
                    setStatus("Swapped the questioned and known writing.");
                  }}
                >
                  Swap
                </button>
                <button
                  type="button"
                  className={s.secondary}
                  disabled={!known && !questioned}
                  onClick={() => {
                    setKnown(null);
                    setQuestioned(null);
                    setStatus("Both sides cleared.");
                  }}
                >
                  Clear
                </button>
                <button
                  type="button"
                  className={s.primary}
                  disabled={!ready}
                  onClick={() =>
                    setStatus(
                      "This mock stops here. In the app, the validated pipeline runs and the report opens.",
                    )
                  }
                >
                  Compare
                </button>
              </div>
              <p className={s.footerNote} role="status">
                {status}
              </p>
            </div>
          </div>
        </section>

        <div className={s.main}>
          <section aria-labelledby="pool-title" className={s.pool}>
            <div className={s.poolHead}>
              <h2 id="pool-title" className={s.h2}>
                Files in this case
              </h2>
              <div role="group" aria-label="Show files" className={s.filters}>
                {filters.map((fl) => (
                  <button
                    key={fl.key}
                    type="button"
                    className={s.filter}
                    aria-pressed={filter === fl.key}
                    onClick={() => chooseFilter(fl.key)}
                  >
                    {fl.label}
                  </button>
                ))}
              </div>
            </div>
            <div className={s.grid}>
              {shown.map((f) => {
                const st = tileStatus(f);
                return (
                  <button
                    key={f.id}
                    type="button"
                    className={s.tile}
                    aria-pressed={f.id === selected}
                    aria-controls="file-detail"
                    onClick={() => selectFile(f.id)}
                  >
                    <span className={s.tileTop}>
                      <span className={s.exhibit}>
                        <span className={s.exhibitHole} aria-hidden="true" />
                        {f.id}
                      </span>
                      <span className={s.tileSize}>{f.size}</span>
                    </span>
                    <span className={s.tileName}>{f.name}</span>
                    <span className={s.tileDesc}>
                      {f.format}. {f.covers}.
                    </span>
                    <span className={st.ok ? s.statusOk : s.statusProblem}>
                      {st.text}
                    </span>
                  </button>
                );
              })}
            </div>
          </section>

          <section
            id="file-detail"
            aria-labelledby="detail-title"
            className={s.detail}
          >
            <div className={s.detailHead}>
              <span className={s.detailExhibit}>Exhibit {file.id}</span>
              <h2
                id="detail-title"
                ref={detailHeading}
                tabIndex={-1}
                className={s.detailName}
              >
                {file.name}
              </h2>
            </div>
            <dl className={s.facts}>
              <dt>Format</dt>
              <dd>{file.format}</dd>
              <dt>Kind of writing</dt>
              <dd>
                {reg.label}
                {file.origin === "upload" && file.register !== "none" ? (
                  <span className={s.factNote}>
                    {" "}
                    (guessed from the format; checked when you compare)
                  </span>
                ) : (
                  reg.examples && (
                    <span className={s.factNote}> (with {reg.examples})</span>
                  )
                )}
              </dd>
              <dt>Calibration</dt>
              <dd>{reg.calibration}</dd>
              <dt>Uses</dt>
              <dd>{usesRule(file.register)}</dd>
              <dt>Covers</dt>
              <dd>{file.covers}</dd>
              <dt>Cleaning</dt>
              <dd>
                {file.cleaning}
                {file.register !== "none" && file.origin !== "upload" && (
                  <>
                    {" "}
                    <button type="button" className={s.inlineAction}>
                      Review removed text
                    </button>
                  </>
                )}
              </dd>
              <dt>SHA-256</dt>
              <dd className={s.hash}>{file.sha256}</dd>
              <dt>Added</dt>
              <dd>{file.added}</dd>
            </dl>
            {file.problem && (
              <div className={s.problem}>
                <strong>{file.problem.title}</strong>
                <p>{file.problem.text}</p>
                {file.problem.action && (
                  <button type="button" className={s.secondary}>
                    {file.problem.action}
                  </button>
                )}
              </div>
            )}
            {file.accounts.length > 0 && (
              <div className={s.accountsHead}>
                <h3 className={s.h3}>Accounts</h3>
                <p className={s.legend}>
                  Bars show message counts. Ticks mark {MIN_QUESTIONED} to be
                  questioned, then {MIN_KNOWN} to be known, 25 used by default
                  and 100 for large-sample chat.
                </p>
                <ul className={s.accounts}>
                  {file.accounts.map((a) => accountRow(a, false))}
                  {showSmall &&
                    file.smallAccounts?.map((a) => accountRow(a, true))}
                </ul>
                {file.smallAccounts && (
                  <button
                    type="button"
                    className={s.inlineAction}
                    aria-expanded={showSmall}
                    onClick={() => setShowSmall(!showSmall)}
                  >
                    {showSmall
                      ? "Hide accounts with too few messages"
                      : `Show ${file.smallAccounts.length} accounts with fewer than ${MIN_QUESTIONED} messages`}
                  </button>
                )}
              </div>
            )}
          </section>
        </div>
      </main>
    </div>
  );
}
