"use client";

// The case header's search (RP04), on every tab. Enter runs the query (POST, the text in the
// body only) over the workspace's shared scope and opens Evidence filtered to the hits
// (`#evidence?s=<run id>`). The URL holds the run id (`s`) and a saved query's id (`sq`), never
// the text; the text lives in this input's memory and in case storage (the stored run and saved
// queries), so a reload reads it back from the run. A refused query names the reason and the
// character, and the input selects that character. Saved queries and a syntax note are menus
// beside the input. Other tabs say that search applies to Evidence.
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { REFUSAL, searchApi, type SavedQuery, type SearchFilters } from "@/lib/api/search";
import { fmtDateTime } from "@/lib/caseScope";
import sr from "./search.module.css";
import { forgetRuns, searchScope, useCaseSearch } from "./useCaseSearch";
import { useWorkspace } from "./workspace";

type Refusal = { position: number; reason: string } | { message: string };

const REFUSED_RUN: Record<string, string> = {
  search_other_case: "This search link belongs to another case, so it is not shown here.",
  search_not_found: "This search is not in this case’s history (only the last 200 runs are kept).",
};

function refusal(err: unknown): Refusal {
  if (err instanceof ApiError && (err.code === "invalid_query" || err.code === "pattern_refused")) {
    const m = /at character (\d+) \(([a-z_]+)\)/.exec(err.message);
    if (m) return { position: Number(m[1]), reason: m[2] ?? "" };
  }
  return { message: errorText(err, "The search could not run. Is the Ryuzaki service running?") };
}

function SyntaxHelp() {
  return (
    <div className={sr.pop} role="dialog" aria-label="Search syntax">
      <h3>Search syntax</h3>
      <dl className={sr.syntax}>
        <dt>berth</dt>
        <dd>a word, any case</dd>
        <dt>&quot;pier gate&quot;</dt>
        <dd>words in this order</dd>
        <dt>a AND b, a b</dt>
        <dd>both</dd>
        <dt>a OR b</dt>
        <dd>either</dd>
        <dt>a NOT b</dt>
        <dd>a without b (never NOT alone)</dd>
        <dt>( … )</dt>
        <dd>grouping, up to 4 deep</dd>
        <dt>note:word</dt>
        <dd>one field: text, text_ocr or a record column</dd>
        <dt>~berth*</dt>
        <dd>pattern: * any letters, ? one; at most 4, with 3 letters in a row</dd>
      </dl>
      <p>Up to 500 characters and 32 terms. Regular expressions are not supported. OCR text is searched only once its derivative is approved.</p>
    </div>
  );
}

export function CaseSearchBar() {
  const { caseData, loc, go } = useWorkspace();
  const caseId = caseData.case_id;
  const s = loc.params.s ?? null;
  const sq = loc.params.sq ?? null;
  const run = useCaseSearch();
  const [text, setText] = useState("");
  const [edited, setEdited] = useState(false);
  const [refused, setRefused] = useState<Refusal | null>(null);
  const [busy, setBusy] = useState(false);
  const [menu, setMenu] = useState<"saved" | "help" | null>(null);
  const [saved, setSaved] = useState<SavedQuery[] | null>(null);
  const [note, setNote] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const locRef = useRef(loc);
  locRef.current = loc;

  const submit = useCallback(
    async (q: string, savedId?: string, filters?: SearchFilters) => {
      if (!q.trim()) return;
      setBusy(true);
      setRefused(null);
      setNote("");
      try {
        const r = await searchApi.run(caseId, { query: q, scope: searchScope(locRef.current.scope), filters });
        setEdited(false);
        go({ tab: "evidence", merge: { s: r.search_id, sq: savedId, m: undefined, x: undefined } }, true);
      } catch (err) {
        const why = refusal(err);
        setRefused(why);
        if ("position" in why && input.current) {
          input.current.focus();
          input.current.setSelectionRange(Math.max(0, why.position - 1), why.position);
        }
      } finally {
        setBusy(false);
      }
    },
    [caseId, go],
  );

  // A reload (or Back) with `s`: the stored run's query fills the box, in memory only.
  useEffect(() => {
    if (run.kind === "ready" && !edited) setText(run.run.breadcrumb.query);
    if (run.kind === "none" && !edited) setText("");
  }, [run, edited]);

  // `sq` alone (a saved query opened from a link): read it and run it.
  const savedRun = useRef<string | null>(null);
  useEffect(() => {
    if (!sq || s || savedRun.current === sq) return;
    savedRun.current = sq;
    searchApi
      .savedOne(caseId, sq)
      .then((q) => {
        setText(q.query);
        return submit(q.query, sq, q.filters);
      })
      .catch(() => go({ merge: { sq: undefined } }));
  }, [caseId, sq, s, submit, go]);

  // The shared scope moved while a search is shown: run the same search on the new scope.
  const scopeKey = JSON.stringify(searchScope(loc.scope));
  const lastScope = useRef(scopeKey);
  useEffect(() => {
    if (lastScope.current === scopeKey) return;
    lastScope.current = scopeKey;
    if (!s || run.kind !== "ready") return;
    searchApi
      .rerun(caseId, s, searchScope(locRef.current.scope))
      .then((r) => go({ merge: { s: r.search_id } }))
      .catch((err: unknown) => setRefused(refusal(err)));
  }, [scopeKey, s, run.kind, caseId, go]);

  const again = async () => {
    if (!s) return;
    setBusy(true);
    try {
      const r = await searchApi.rerun(caseId, s);
      forgetRuns();
      go({ merge: { s: r.search_id } });
    } catch (err) {
      setRefused(refusal(err));
    } finally {
      setBusy(false);
    }
  };

  const clear = () => {
    setText("");
    setEdited(false);
    setRefused(null);
    setNote("");
    go({ merge: { s: undefined, sq: undefined } });
  };

  const save = async () => {
    if (!s) return;
    try {
      const q = await searchApi.save(caseId, s);
      setSaved(null);
      setNote("Saved in this case.");
      go({ merge: { sq: q.saved_id } });
    } catch (err) {
      setNote(errorText(err, "The query could not be saved."));
    }
  };

  const openSaved = () => {
    setMenu((m) => (m === "saved" ? null : "saved"));
    searchApi
      .saved(caseId)
      .then((x) => setSaved(x.saved))
      .catch(() => setSaved([]));
  };

  useEffect(() => {
    if (!menu) return;
    const onKey = (k: KeyboardEvent) => k.key === "Escape" && setMenu(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menu]);

  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault();
    setMenu(null);
    void submit(text, edited ? undefined : (sq ?? undefined));
  };

  const ready = run.kind === "ready" ? run.run : null;
  return (
    <div className={sr.bar} data-testid="case-search">
      <form className={sr.row} role="search" aria-label="Search this case" onSubmit={onSubmit} autoComplete="off">
        <div className={sr.box}>
          <input
            ref={input}
            type="search"
            name="case-search"
            aria-label="Search this case"
            aria-describedby="case-search-note"
            placeholder="Search this case"
            autoComplete="off"
            spellCheck={false}
            maxLength={2000}
            value={text}
            onChange={(x) => {
              setText(x.target.value);
              setEdited(true);
              setRefused(null);
            }}
          />
          {(text || s) && (
            <button type="button" className={sr.clear} onClick={clear}>
              Clear
            </button>
          )}
        </div>
        <button type="submit" className={`${sr.btn} ${sr.primary}`} disabled={busy || !text.trim()}>
          {busy ? "Searching…" : "Search"}
        </button>
        <button type="button" className={sr.btn} aria-expanded={menu === "saved"} onClick={openSaved}>
          Saved
        </button>
        <button type="button" className={sr.btn} aria-expanded={menu === "help"} onClick={() => setMenu((m) => (m === "help" ? null : "help"))}>
          Syntax
        </button>
      </form>
      {menu === "help" && <SyntaxHelp />}
      {menu === "saved" && (
        <div className={sr.pop} role="dialog" aria-label="Saved queries">
          <h3>Saved queries</h3>
          {ready && !edited && (
            <button type="button" className={sr.link} onClick={() => void save()}>
              Save this search
            </button>
          )}
          {saved === null && <p>Reading…</p>}
          {saved?.length === 0 && <p>No saved queries in this case yet.</p>}
          {!!saved?.length && (
            <ul className={sr.saved}>
              {saved.map((q) => (
                <li key={q.saved_id}>
                  <button
                    type="button"
                    onClick={() => {
                      setMenu(null);
                      setText(q.query);
                      void submit(q.query, q.saved_id, q.filters);
                    }}
                  >
                    {q.query}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div id="case-search-note" aria-live="polite">
        {refused && (
          <p className={sr.refused} role="alert" data-testid="search-refused">
            {"position" in refused
              ? `Not searched: ${REFUSAL[refused.reason] ?? refused.reason} (at character ${refused.position}).`
              : refused.message}
          </p>
        )}
        {run.kind === "refused" && (
          <p className={sr.refused} role="alert" data-testid="search-run-refused">
            {REFUSED_RUN[run.code] ?? "This search can’t be read."}{" "}
            <button type="button" className={sr.link} onClick={clear}>
              Clear search
            </button>
          </p>
        )}
        {ready && (
          <p className={sr.note} data-testid="search-breadcrumb">
            <span>
              <b>{ready.n_hits}</b> {ready.n_hits === 1 ? "match" : "matches"} in <b>{ready.n_artifacts_hit}</b>{" "}
              {ready.n_artifacts_hit === 1 ? "item" : "items"}
            </span>
            <span>
              run {fmtDateTime(ready.breadcrumb.created_at, loc.scope.tz)} · snapshot {ready.breadcrumb.snapshot_id.slice(0, 8)}
            </span>
            {ready.status === "stale" && (
              <span>
                The case changed since this search ran.{" "}
                <button type="button" className={sr.link} onClick={() => void again()} disabled={busy}>
                  Run it again
                </button>
              </span>
            )}
            {loc.tab !== "evidence" && (
              <span data-testid="search-applies">
                Search applies to Evidence.{" "}
                <button type="button" className={sr.link} onClick={() => go({ tab: "evidence" }, true)}>
                  Show the results
                </button>
              </span>
            )}
            {note && <span>{note}</span>}
          </p>
        )}
      </div>
    </div>
  );
}
