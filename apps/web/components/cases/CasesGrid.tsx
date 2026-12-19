"use client";

// Cases home: one card per saved case (name, description, size, stage, deletion date), plus
// "New case". Everything lives on this computer; the service must be running.
import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api/client";
import type { CaseSummary } from "@/lib/api/types";
import { SiteNav } from "@/components/site/SiteNav";
import s from "@/components/workspace/workspace.module.css";
import c from "./cases.module.css";

const DEMO_FILES = [
  "harbour-crew-discord.json",
  "texts-bob25.txt",
  "harbour-tips-telegram.json",
];

const DAY = 86_400_000;

/** "today", the one-day word, or "n days" phrased by `many`. */
function days(d: number, today: string, one: string, many: (n: number) => string): string {
  if (d <= 0) return today;
  return d === 1 ? one : many(d);
}
const daysLeft = (iso: string) =>
  days(Math.ceil((new Date(iso).getTime() - Date.now()) / DAY), "Deleted today", "Deleted tomorrow", (n) => `Deleted in ${n} days`);
const updated = (iso: string) =>
  days(Math.floor((Date.now() - new Date(iso).getTime()) / DAY), "Updated today", "Updated yesterday", (n) => `Updated ${n} days ago`);

export function CasesGrid() {
  const router = useRouter();
  const [cases, setCases] = useState<CaseSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .listCases()
      .then(setCases)
      .catch(() =>
        setError("Cases need the Ryuzaki service running on this computer."),
      );
  }, []);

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
      setError(
        "The case could not be created. Is the Ryuzaki service running?",
      );
      setBusy(false);
    }
  };

  return (
    <div className={s.root}>
      <SiteNav />
      <main className={c.main}>
        <div className={c.head}>
          <div>
            <h1>Cases</h1>
            <p className={c.sub}>
              Each case keeps its files, the people you have linked and every
              comparison run.
            </p>
          </div>
          <button
            type="button"
            className={c.primary}
            onClick={() => setCreating(true)}
          >
            New case
          </button>
        </div>

        {error && <p className={c.err}>{error}</p>}

        {creating && (
          <form
            className={c.newForm}
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) void create(name.trim(), desc.trim());
            }}
          >
            <label>
              <span>Name</span>
              <input
                autoFocus
                value={name}
                maxLength={200}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Harbour tips leak"
              />
            </label>
            <label>
              <span>Description</span>
              <input
                value={desc}
                maxLength={500}
                onChange={(e) => setDesc(e.target.value)}
                placeholder="optional: what is being asked"
              />
            </label>
            <div className={c.formActions}>
              <button
                type="submit"
                className={c.primary}
                disabled={!name.trim() || busy}
              >
                Create case
              </button>
              <button
                type="button"
                className={c.ghost}
                onClick={() => setCreating(false)}
              >
                Cancel
              </button>
            </div>
          </form>
        )}

        {cases && (
          <ul className={c.grid}>
            {cases.map((k) => (
              <li key={k.case_id}>
                <Link href={`/case/${k.case_id}`} className={c.card}>
                  <span className={c.cardName}>{k.name}</span>
                  <span className={c.cardDesc}>
                    {k.description || "No description"}
                  </span>
                  <span className={c.counts}>
                    <span>
                      <b>{k.n_files}</b> message files
                    </span>
                    <span>
                      <b>{k.n_links}</b> links
                    </span>
                    <span>
                      <b>{k.n_comparisons}</b> comparisons
                    </span>
                  </span>
                  <span className={c.meta}>
                    {updated(k.updated_at)} · {daysLeft(k.delete_after)}
                  </span>
                </Link>
              </li>
            ))}
            <li>
              <button
                type="button"
                className={c.newCard}
                onClick={() => setCreating(true)}
              >
                New case
              </button>
            </li>
          </ul>
        )}

        {cases && cases.length === 0 && (
          <div className={c.empty}>
            <p>
              No cases yet. Start one, or try the synthetic demo: three chat
              exports where one anonymous account was written by someone in the
              others.
            </p>
            <button
              type="button"
              className={c.ghost}
              disabled={busy}
              onClick={() =>
                void create(
                  "Harbour tips (demo)",
                  "Synthetic demo: who writes like the anonymous tipster bobby_tides?",
                  true,
                )
              }
            >
              Create demo case
            </button>
          </div>
        )}
      </main>
    </div>
  );
}
