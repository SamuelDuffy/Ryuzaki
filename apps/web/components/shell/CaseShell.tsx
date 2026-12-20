"use client";

// The case shell: one per open case, mounted by app/(workspace)/case/[id]/layout.tsx so it stays
// up across every section and the full-page modes (/compare, /cross-compare). It owns the case,
// its manifest, the shared location (module, scope, module keys and selection: the URL hash on
// /case/<id>), navigation, the review session, intake and the inspector. Layout: the case header
// across the top, section navigation at left, the workspace in the middle, the inspector at right.
//
// URL: /case/<id>#<module>?<scope>&<module keys> (lib/caseScope.ts). Filter edits replace the
// history entry; module changes and drilldowns push one, so Back returns to the previous view.
// On a path route (/case/<id>/compare) the last scope is kept in this tab's session storage and
// navigation to a hash module goes back to /case/<id> with it.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ApiError, api } from "@/lib/api/client";
import { artifactsApi, type CaseManifest } from "@/lib/api/artifacts";
import type { CaseResponse } from "@/lib/api/types";
import { CASE_TABS, EMPTY_SCOPE, caseHash, parseCaseHash, type CaseLocation, type CaseParams } from "@/lib/caseScope";
import { rememberCase } from "@/lib/prefs";
import { useAddExhibit } from "@/components/cases/AddExhibit";
import { ReviewSessionBar, ReviewSessionPlan, useReviewSessions } from "@/components/cases/ReviewSession";
import { useScopeAccounts } from "@/components/cases/useScopeAccounts";
import { WorkspaceContext, type Workspace } from "@/components/cases/workspace";
import { AvailabilityState } from "@/components/ui/States";
import { InspectorPane, InspectorProvider } from "@/components/ui/Inspector";
import { buttonClass } from "@/components/ui/primitives";
import { CaseHeader } from "./CaseHeader";
import { CaseShellContext, type CaseShellState } from "./caseShellContext";
import { rememberLocation } from "./lastLocation";
import { SectionNav } from "./SectionNav";
import a from "./shell.module.css";

const GONE = "This case is no longer available: it was deleted or its retention period ended.";
const DOWN = "This case could not be opened. Is the Ryuzaki service running?";
const SCOPE_KEY = (id: string) => `ryuzaki.scope.${id}`;

export function CaseShell({ caseId, children }: { caseId: string; children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const base = `/case/${caseId}`;
  const onBase = pathname === base || pathname === `${base}/`;
  const onBaseRef = useRef(onBase);
  onBaseRef.current = onBase;

  const [k, setK] = useState<CaseResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loc, setLoc] = useState<CaseLocation>({ tab: "overview", scope: EMPTY_SCOPE, params: {} });
  const [epoch, setEpoch] = useState(0);
  const [note, setNote] = useState("");
  const [coverageProblem, setCoverageProblem] = useState<Workspace["coverageProblem"]>(null);
  const [planning, setPlanning] = useState(false);
  const [sideOpen, setSideOpenState] = useState(true);
  const pin = useRef<string | null>(null);
  const locRef = useRef(loc);
  locRef.current = loc;

  // The location from the hash (reload keeps it) and again on Back/Forward. Off the base path,
  // the last scope of this case in this tab.
  useEffect(() => {
    const read = () => {
      if (onBaseRef.current) setLoc(parseCaseHash(window.location.hash));
      else {
        let saved = "";
        try {
          saved = window.sessionStorage.getItem(SCOPE_KEY(caseId)) ?? "";
        } catch {
          /* none */
        }
        setLoc({ ...parseCaseHash(saved), tab: locRef.current.tab });
      }
    };
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, [caseId, onBase]);

  useEffect(() => {
    try {
      window.sessionStorage.setItem(SCOPE_KEY(caseId), caseHash({ ...loc, params: {} }) || "#overview");
    } catch {
      /* not kept */
    }
    if (onBaseRef.current) rememberLocation(caseId, caseHash(loc));
  }, [caseId, loc]);

  const go = useCallback<Workspace["go"]>(
    (to, push = false) => {
      const cur = locRef.current;
      const tab = to.tab ?? cur.tab;
      const scope = { ...cur.scope, ...to.scope };
      const scopeMoved =
        !!to.scope && (scope.fileIds.join() !== cur.scope.fileIds.join() || scope.accountRefs.join() !== cur.scope.accountRefs.join());
      const timeMoved =
        !!to.scope && (scope.from !== cur.scope.from || scope.to !== cur.scope.to || scope.tz !== cur.scope.tz || scope.assumed !== cur.scope.assumed);
      // A selection made inside the old scope is dropped when the scope moves, unless the same
      // change names it again.
      const drop = [...(scopeMoved ? ["m", "x", "edge", "sw", "ra", "rp", "wf"] : []), ...(timeMoved ? ["b", "cell"] : [])];
      const params: CaseParams = to.params ?? { ...Object.fromEntries(Object.entries(cur.params).filter(([key]) => !drop.includes(key))), ...to.merge };
      const next: CaseLocation = { tab, scope, params };
      locRef.current = next;
      const hash = caseHash(next);
      if (!onBaseRef.current) {
        router.push(`${base}${hash || "#overview"}`);
        setLoc(next);
        return;
      }
      const url = `${window.location.pathname}${window.location.search}${hash}`;
      if (`${window.location.pathname}${window.location.search}${window.location.hash}` !== url) {
        if (push) window.history.pushState(null, "", url);
        else window.history.replaceState(null, "", url);
      }
      setLoc(next);
    },
    [base, router],
  );

  // Hash links to this case's own page (Next Link, ButtonLink, EvidenceRef's Open, a plain <a>):
  // the App Router changes only the URL on a hash-only navigation, so the shell would not see
  // it. Handled once here, not per view: a plain click on such a link becomes go() with a
  // pushed entry, so the module, the section highlight, the scope and the selection follow. A
  // view whose own click handler already navigated wins; modified clicks, other targets and
  // downloads are left to the browser. A hash edited by hand (hashchange) is read the same way.
  useEffect(() => {
    const hashOf = (e: MouseEvent): string | null => {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || !onBaseRef.current) return null;
      const el = e.target instanceof Element ? e.target.closest("a[href]") : null;
      if (!(el instanceof HTMLAnchorElement) || (el.target && el.target !== "_self") || el.hasAttribute("download")) return null;
      const url = new URL(el.href, window.location.href);
      const here = window.location;
      if (url.origin !== here.origin || url.pathname.replace(/\/$/, "") !== base || url.search !== here.search) return null;
      const tab = url.hash.replace(/^#/, "").split("?", 1)[0] ?? "";
      return (CASE_TABS as readonly string[]).includes(tab) ? url.hash : null;
    };
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented) return;
      const hash = hashOf(e);
      if (hash === null) return;
      e.preventDefault(); // Next's Link then does nothing; a plain anchor does not jump
      const before = locRef.current;
      // After every handler of this click (a view's own may navigate, or stop propagation).
      window.setTimeout(() => {
        if (locRef.current !== before || !onBaseRef.current) return;
        const to = parseCaseHash(hash);
        go({ tab: to.tab, scope: to.scope, params: to.params }, true);
      }, 0);
    };
    const onHash = () => {
      if (onBaseRef.current) setLoc(parseCaseHash(window.location.hash));
    };
    document.addEventListener("click", onClick, true);
    window.addEventListener("hashchange", onHash);
    return () => {
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("hashchange", onHash);
    };
  }, [base, go]);

  const load = useCallback(
    () =>
      api
        .getCase(caseId)
        .then((x) => {
          setK(x);
          rememberCase(x.case_id, x.name);
        })
        .catch((e: unknown) => setError(e instanceof ApiError && e.status === 404 ? GONE : DOWN)),
    [caseId],
  );
  useEffect(() => {
    if (!caseId) {
      setError(GONE);
      return;
    }
    void load();
  }, [load, caseId]);

  const refresh = useCallback(async () => {
    pin.current = null;
    await load().catch(() => undefined);
    setEpoch((n) => n + 1);
  }, [load]);

  // The case manifest (every exhibit, message or not), read again whenever the case is.
  const [manifest, setManifest] = useState<CaseManifest | null>(null);
  const nFiles = k?.files.length ?? -1;
  useEffect(() => {
    if (nFiles < 0) return;
    let live = true;
    artifactsApi
      .manifest(caseId)
      .then((x) => live && setManifest((x as Partial<CaseManifest> | null)?.snapshot ? x : null))
      .catch(() => live && setManifest(null));
    return () => {
      live = false;
    };
  }, [caseId, epoch, nFiles]);

  const adder = useAddExhibit(caseId, refresh);
  // ER07: a review session limits the whole case to released material (enforced by the API).
  const review = useReviewSessions(caseId, epoch);
  const onReview = useCallback(async () => {
    setPlanning(false);
    go({ scope: { fileIds: [], accountRefs: [], coverage: [] }, params: {} });
    await refresh();
  }, [go, refresh]);
  const accounts = useScopeAccounts(caseId, epoch, k?.files.length ?? 0);

  const workspace = useMemo<Workspace | null>(
    () => (k ? { caseData: k, loc, go, pin, epoch, refresh, accounts, setNote, manifest, coverageProblem, setCoverageProblem } : null),
    [k, loc, go, epoch, refresh, accounts, manifest, coverageProblem],
  );
  const shell = useMemo<CaseShellState>(
    () => ({ caseId, base, adder, review, sideOpen, setSideOpen: setSideOpenState, note }),
    [caseId, base, adder, review, sideOpen, note],
  );

  if (error)
    return (
      <div className={a.frame}>
        <main id="main" className={a.page} style={{ paddingTop: 32 }}>
          <AvailabilityState
            kind={error === GONE ? "unavailable" : "error"}
            title={error === GONE ? "Case not available" : "Case could not be opened"}
            data-testid="case-error"
            role="alert"
          >
            <p style={{ margin: 0 }}>{error}</p>
            <p style={{ margin: "10px 0 0", display: "flex", gap: 8 }}>
              {error !== GONE && (
                <button
                  type="button"
                  className={buttonClass("secondary", { small: true })}
                  onClick={() => {
                    setError(null);
                    void load();
                  }}
                >
                  Try again
                </button>
              )}
              <Link href="/" className={buttonClass("secondary", { small: true })}>
                Back to cases
              </Link>
            </p>
          </AvailabilityState>
        </main>
      </div>
    );
  if (!k || !workspace)
    return (
      <div className={a.frame}>
        <main id="main" className={a.page} style={{ paddingTop: 32 }}>
          <p className={a.crumbNote} role="status">
            Opening the case…
          </p>
        </main>
      </div>
    );

  return (
    <WorkspaceContext.Provider value={workspace}>
      <CaseShellContext.Provider value={shell}>
        <InspectorProvider>
          <div className={a.frame}>
            <CaseHeader planning={planning} onPlan={() => setPlanning((x) => !x)} />
            {review.active && (
              <div className={a.banner}>
                <ReviewSessionBar caseId={caseId} session={review.active} onChange={onReview} />
              </div>
            )}
            {!review.active && planning && (
              <div className={a.banner}>
                <ReviewSessionPlan caseId={caseId} manifest={manifest} sessions={review.sessions} onStarted={onReview} onCancel={() => setPlanning(false)} />
              </div>
            )}
            <div className={a.body}>
              <SectionNav />
              <div className={a.workspace} id="case-workspace">
                {children}
              </div>
              <InspectorPane />
            </div>
          </div>
        </InspectorProvider>
      </CaseShellContext.Provider>
    </WorkspaceContext.Provider>
  );
}
