"use client";

// Cases (the default landing): the searchable list of cases on this computer, one per row, with
// status (retention), last activity and the next action; recent cases opened in this browser;
// New case; Open sample case (the synthetic Harbour demo shipped with the app). A legacy link
// that named no valid case lands here with a prompt; ?intent=cross-compare opens the chosen
// case's Cross-compare.
import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api/client";
import type { CaseSummary } from "@/lib/api/types";
import { ageText } from "@/lib/format/time";
import { readPrefs, recentCases, type RecentCase } from "@/lib/prefs";
import { AvailabilityState, Button, ButtonLink, DataTable, FilterBar, HelpTip, Panel, Timestamp, ViewHeader, useShortcuts, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import h from "./casesHome.module.css";

const DEMO_FILES = ["harbour-crew-discord.json", "texts-bob25.txt", "harbour-tips-telegram.json"];
const DAY = 86_400_000;

/** Every exhibit of the case, message or not (n_exhibits); a service older than that field
 *  reports message files only. */
const exhibitsOf = (c: CaseSummary) => (c as { n_exhibits?: number }).n_exhibits ?? c.n_files;

function nextAction(c: CaseSummary): string {
  if (!exhibitsOf(c)) return "Add exhibits";
  if (!c.n_comparisons) return "Review evidence";
  return "Continue review";
}

function retention(c: CaseSummary, now: number): { text: string; soon: boolean } {
  const d = Math.ceil((new Date(c.delete_after).getTime() - now) / DAY);
  if (d <= 0) return { text: "Deleted today", soon: true };
  if (d === 1) return { text: "Deleted tomorrow", soon: true };
  return { text: `Kept ${d} more days`, soon: d <= 7 };
}

export function CasesHome({ notice, intent }: { notice: "invalid-case" | null; intent: "cross-compare" | null }) {
  const router = useRouter();
  const [cases, setCases] = useState<CaseSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<RecentCase[]>([]);
  const [zone, setZone] = useState("UTC");
  const [now, setNow] = useState(0);

  useEffect(() => {
    setNow(Date.now());
    setZone(readPrefs().zone);
    api
      .listCases()
      .then((list) => {
        setCases(list);
        const ids = new Set(list.map((c) => c.case_id));
        setRecent(recentCases().filter((r) => ids.has(r.id)).slice(0, 4));
      })
      .catch(() => setError("Cases need the Ryuzaki service running on this computer."));
  }, []);

  const pageRef = useRef<HTMLElement>(null);
  const shortcuts = useMemo(
    () => [
      { keys: "/", label: "Find a case", group: "Cases", run: () => pageRef.current?.querySelector<HTMLInputElement>('input[type="search"]')?.focus() },
      { keys: "n", label: "New case", group: "Cases", run: () => setCreating(true) },
    ],
    [],
  );
  useShortcuts(shortcuts);

  const target = (id: string) => (intent === "cross-compare" ? `/case/${id}/cross-compare` : `/case/${id}`);

  const create = async (n: string, d: string, demo = false) => {
    setBusy(true);
    try {
      const made = await api.createCase({ name: n, description: d });
      if (demo) {
        for (const [i, f] of DEMO_FILES.entries()) {
          const blob = await (await fetch(`/bench-demo/${f}`)).blob();
          await api.addCaseFile(made.case_id, new File([blob], f), `E${i + 1}`);
        }
      }
      router.push(`/case/${made.case_id}`);
    } catch {
      setError("The case could not be created. Is the Ryuzaki service running?");
      setBusy(false);
    }
  };
  const openSample = () => void create("Harbour tips (demo)", "Synthetic demo: who writes like the anonymous tipster bobby_tides?", true);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (cases ?? []).filter((c) => !q || c.name.toLowerCase().includes(q) || c.description.toLowerCase().includes(q) || c.case_id.startsWith(q));
  }, [cases, query]);

  const cols: Column<CaseSummary>[] = [
    {
      id: "name",
      header: "Case",
      cell: (c) => (
        <span className={h.nameCell}>
          <a href={target(c.case_id)} className={h.name} onClick={(e) => e.stopPropagation()}>
            {c.name}
          </a>
          <span className={h.desc}>{c.description || "No description"}</span>
        </span>
      ),
      sortValue: (c) => c.name,
    },
    {
      id: "exhibits",
      header: "Exhibits",
      // Message files stay as secondary detail: they are what a comparison can read.
      cell: (c) => (
        <span className={h.count} title={`${c.n_files} message file${c.n_files === 1 ? "" : "s"}`}>
          {exhibitsOf(c)}
          {exhibitsOf(c) !== c.n_files && <span className={u.muted}>{c.n_files} message file{c.n_files === 1 ? "" : "s"}</span>}
        </span>
      ),
      sortValue: (c) => exhibitsOf(c),
      align: "end",
      width: "104px",
    },
    { id: "cmp", header: "Comparisons", cell: (c) => c.n_comparisons, sortValue: (c) => c.n_comparisons, align: "end", width: "128px" },
    {
      id: "updated",
      header: "Last activity",
      cell: (c) => (
        <span className={h.when}>
          <Timestamp value={c.updated_at} zone={zone} />
          <span className={u.muted}>{now ? ageText(c.updated_at, now) : ""}</span>
        </span>
      ),
      sortValue: (c) => c.updated_at,
      width: "210px",
    },
    {
      id: "status",
      header: "Retention",
      cell: (c) => {
        const r = retention(c, now || Date.now());
        return <span className={r.soon ? h.soon : undefined}>{r.text}</span>;
      },
      sortValue: (c) => c.delete_after,
      width: "150px",
    },
    { id: "next", header: "Next action", cell: (c) => nextAction(c), width: "140px" },
  ];

  return (
    <main id="main" className={h.page} ref={pageRef}>
      <ViewHeader
        title="Cases"
        description="Each case keeps its exhibits, your review, analyses and findings on this computer."
        help={
          <HelpTip title="Cases">
            Open a case to review its evidence. The sample case holds three synthetic chat exports; nothing in it is real. Compare outside a case runs one comparison without saving it to a case.
          </HelpTip>
        }
        actions={
          <>
            <ButtonLink href="/compare" variant="ghost" small icon="compare">
              Compare outside a case
            </ButtonLink>
            <Button small onClick={openSample} disabled={busy}>
              Open sample case
            </Button>
            <Button variant="primary" small icon="plus" onClick={() => setCreating(true)}>
              New case
            </Button>
          </>
        }
      />

      {notice === "invalid-case" && (
        <AvailabilityState kind="insufficient" title="That link named a case that is not valid" data-testid="legacy-notice">
          Choose a case to continue.
        </AvailabilityState>
      )}
      {intent === "cross-compare" && (
        <AvailabilityState kind="insufficient" title="Choose a case to open Cross-compare" data-testid="legacy-notice">
          Cross-compare now lives in each case, under Analysis &gt; Authorship.
        </AvailabilityState>
      )}
      {error && (
        <p className={h.err} role="alert">
          {error}
        </p>
      )}

      {creating && (
        <Panel title="New case" titleId="new-h">
          <form
            className={h.newForm}
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) void create(name.trim(), desc.trim());
            }}
          >
            <label className={u.field}>
              Name
              <input className={u.input} autoFocus value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="e.g. Harbour tips leak" />
            </label>
            <label className={u.field}>
              Description
              <input className={u.input} value={desc} maxLength={500} onChange={(e) => setDesc(e.target.value)} placeholder="Optional: what is being asked" />
            </label>
            <div className={h.formActions}>
              <Button type="submit" variant="primary" small disabled={!name.trim() || busy}>
                Create case
              </Button>
              <Button small onClick={() => setCreating(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </Panel>
      )}

      {recent.length > 0 && !query && (
        <section className={h.recent} aria-labelledby="recent-h">
          <h2 id="recent-h" className={h.recentTitle}>
            Recent in this browser
          </h2>
          <ul className={h.recentList}>
            {recent.map((r) => (
              <li key={r.id}>
                <a href={target(r.id)} className={h.recentLink}>
                  {r.name}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}

      {cases && (
        <Panel flush aria-label="All cases">
          <FilterBar
            query={query}
            onQuery={setQuery}
            placeholder="Find a case by name, description or id"
            queryLabel="Find a case"
            count={query ? `${rows.length} of ${cases.length} cases` : `${cases.length} ${cases.length === 1 ? "case" : "cases"}`}
            active={!!query}
            onReset={() => setQuery("")}
          />
          <DataTable
            caption="Cases on this computer"
            hideCaption
            columns={cols}
            rows={rows}
            rowKey={(c) => c.case_id}
            defaultSort={{ column: "updated", dir: "desc" }}
            onOpen={(c) => router.push(target(c.case_id))}
            rowLabel={(c) => c.name}
            empty={
              cases.length === 0 ? (
                <AvailabilityState kind="empty" title="No cases yet" inline action={{ label: "Create demo case", onClick: openSample }}>
                  Start one with New case, or open the synthetic sample: three chat exports where one anonymous account was written by someone in the others.
                </AvailabilityState>
              ) : (
                "No case matches the filter."
              )
            }
            data-testid="cases-table"
          />
        </Panel>
      )}
      {!cases && !error && <p className={u.muted}>Reading cases…</p>}
    </main>
  );
}
