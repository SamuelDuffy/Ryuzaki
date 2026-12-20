# Building a module in the case-first shell

Read this before migrating a screen. The worked examples are Case > Overview
(`apps/web/components/case/overview/CaseOverview.tsx`) and Cases
(`apps/web/components/cases/CasesHome.tsx`). The inventory of what exists and where it goes is
in [inventory.md](inventory.md) and [route-map.md](route-map.md).

## 1. The layout and who owns what

```
┌ GlobalNav: Ryuzaki | Cases  Processing  Settings ............ Files stay on this computer  [kbd] ┐
├ CaseHeader: case name + switcher | case search (RP04) | Scope: … [Reset scope] | Review session ┤
├ ReviewSessionBar (ER07, only while a session is active)                                          ┤
├ SectionNav ─┬ workspace: <main id="main">                                     ┬ Inspector ──────┤
│ Overview    │  crumbs: Section / Module · status · help · "Not applied here"   │ (portal target) │
│ Evidence    │  [ScopeSidebar | your view]   or   [your view]                   │ collapsible,    │
│  Media …    │                                                                  │ resizable       │
└─────────────┴──────────────────────────────────────────────────────────────────┴─────────────────┘
```

- `components/shell/` (shell owner): AppShell, GlobalNav, CaseShell, CaseHeader, SectionNav,
  ModuleHost, ModuleFrame, SettingsNav. Do not edit these from a module lane; ask the shell owner.
- `components/ui/` (design system): every shared component. Import from `@/components/ui`.
- `lib/modules/registry.ts`: one entry per module. Module agents edit their own entries.
- `components/case/<module>/`: your migrated view. Every case module is migrated; the hosted
  wrapper file (`components/case/hosted.tsx`) is gone.
- Hash links: a link (Next `Link`, `ButtonLink`, `EvidenceRef`'s Open, a plain `<a>`) to
  `/case/<id>#<module>?…` just works: the shell turns a plain click on it into `go()` (and reads a
  hash edited by hand), so the module and the section highlight follow. No per-view handler.

## 2. URL and state

The case location is the URL hash of `/case/<id>`: `#<module id>?<scope>&<module keys>`
(`lib/caseScope.ts`). The module id is the hash tab, so old bookmarks keep working. Shared scope
keys: `f` exhibits, `a` accounts, `from`/`to` days in the display zone, `tz`, `tp=all`, `k`
evidence types, `cov` coverage. Selection: `m` (message ref) or `x` (artifact ref). Module keys
are declared with their patterns in `PARAMS` in `lib/caseScope.ts`; never put a label, a value
or text in the URL.

Read and write through the Workspace context (provided by the shell to every module):

```tsx
import { useWorkspace, useLoad, moduleQuery } from "@/components/cases/workspace";

const w = useWorkspace();
w.loc.scope;          // shared scope
w.loc.params.x;       // the shared selection (artifact ref)
w.go({ merge: { x: ref } });              // change a key: replaces the history entry
w.go({ tab: "timeline" }, true);          // open another module: pushes (Back returns)
w.go({ scope: { fileIds: ["E1"] } });     // narrow the scope (drops selections made in the old one)
const [state, retry] = useLoad(key, () => api.timeline(w.caseData.case_id, moduleQuery(w.loc.scope, w.pin)), "The timeline could not be read.");
```

Path routes (`/case/<id>/compare`, `/case/<id>/cross-compare`) are full-page modes under the
same shell; `go()` from there returns to the hash route with the current scope. Shell-only
state (intake, review session, sidebar open) is `useCaseShell()` from
`components/shell/caseShellContext.ts`. Per-viewer conveniences (recent cases, theme, density,
list zone, pane widths) are in `lib/prefs.ts` and local storage; nothing that matters lives there.

## 3. Register the module

Add or edit the entry in `apps/web/lib/modules/registry.ts`. Navigation, the Analysis index,
the scope check and the section shortcuts are generated from it; never edit the nav.

```ts
{
  id: "reuse",                       // stable; for hash modules also the URL tab (add it to CASE_TABS)
  section: "analysis",
  label: "Content reuse",
  nav: "child",                      // "section" = the section's landing; "none" = not listed
  parent: undefined,                 // nest under another module (Authorship > Compare)
  summary: "Exact, normalized and near-copy passages shared between messages.",
  help: "An algorithmic candidate from a bounded search: a missing pair is not proof of no reuse.",
  destination: { kind: "hash", tab: "reuse" },  // or { kind: "route", path: "compare" }, "link", "within"
  view: () => import("@/components/case/reuse/ReuseView"),     // default export, no props
  evidenceTypes: ["message"],        // the shell shows "Nothing to read in this scope" when the type filter excludes them
  requiredInputs: [],
  scopeFields: ["exhibits", "accounts", "range", "displayZone", "timePolicy", "evidenceTypes"],
  contextActions: [{ id: "find-matches", label: "Find matches for this message", appliesTo: ["message"], min: 1, max: 1 }],
  status: { kind: "experimental", gate: "Bounded search with partial recall: candidates, not a complete list." },
  results: { reportable: false, exportable: false, note: "Not part of any report." },
  stateKeys: ["rr", "rc", "rt", "ra", "rp"],
  scopeSidebar: true,                // the shared filters column beside the view
  available: true,                   // or { reason } to keep it registered but unlisted
  specs: ["case-reuse", "case-reuse-anchor"],
}
```

Rules: a module without a working destination stays `available: { reason }` (not listed). An
experimental module must have a `gate` sentence. `scopeFields` must be honest: every active
scope field not listed is shown as "Not applied here" in the crumbs before the examiner runs.

## 4. Build the view from the design system

Tokens are in `apps/web/app/tokens.css` (`--text`, `--text-2`, `--line`, `--accent`, `--ok`,
`--warn`, `--danger`, `--fs-*`, `--sp-*`, `--r-*`, `--row-h`). Never hard-code a colour; status
hues are for status only. Light and dark both come from the tokens.

```tsx
import {
  Panel, ViewHeader, Facts, Button, ButtonLink, StatusLabel, DataTable, FilterBar, SelectionBar,
  Inspector, InspectorSection, EvidenceRef, Timestamp, AvailabilityState, ExperimentalNotice,
  WithheldInterpretation, HelpTip, useShortcuts, Icon, type Column,
} from "@/components/ui";

export default function ReuseView() {
  const w = useWorkspace();
  const [sel, setSel] = useState<Set<string>>(new Set());
  const cols: Column<Pair>[] = [
    { id: "a", header: "First", cell: (p) => <EvidenceRef value={p.a} compact openHref={hrefFor(p.a)} />, width: "28%" },
    { id: "when", header: "Earliest", cell: (p) => <Timestamp value={p.t} zone={w.loc.scope.tz} />, sortValue: (p) => p.t, nowrap: true },
    { id: "n", header: "Passages", cell: (p) => p.n, sortValue: (p) => p.n, align: "end", width: "96px" },
  ];
  return (
    <>
      <ExperimentalNotice gate="Bounded search with partial recall: candidates, not a complete list." />
      <Panel title="Shared passages" titleId="reuse-h" meta={`${pairs.length}`} help={<HelpTip title="Shared passages">…</HelpTip>} flush>
        <FilterBar query={q} onQuery={setQ} count={`${rows.length} pairs`} active={!!q} onReset={() => setQ("")} />
        <SelectionBar count={sel.size} noun="pair" onClear={() => setSel(new Set())}>
          <Button small icon="compare">Open side by side</Button>
        </SelectionBar>
        <DataTable caption="Shared passages in the scope" hideCaption columns={cols} rows={rows} rowKey={(p) => p.id}
          selection={sel} onSelectionChange={setSel}
          activeKey={w.loc.params.rp ?? null} onActiveChange={(k) => w.go({ merge: { rp: k ?? "" } })}
          onOpen={(p) => open(p)} />
      </Panel>
      {active && (
        <Inspector title={`Pair ${active.id}`} subtitle="Content reuse" onClose={() => w.go({ merge: { rp: "" } })}>
          <InspectorSection title="Reference"><EvidenceRef value={active.a} openHref={hrefFor(active.a)} /></InspectorSection>
        </Inspector>
      )}
    </>
  );
}
```

Component contract, in short:

| Component | Use it for | Notes |
| --- | --- | --- |
| `Panel` | every boxed block | white, 1px rule, 8px radius; header row with title (h2), meta, help, actions; `flush` for a table |
| `ViewHeader` | a page heading outside the case (Cases, Settings) | 16px title, never a hero |
| `DataTable` | every list of records | caption says what the list is; one item per row; sortable headers; Up/Down, Home/End, PageUp/PageDown, Enter opens, Space toggles, Shift extends, Cmd/Ctrl-A all, Escape clears; controlled sort and selection for URL-backed state |
| `FilterBar` / `SelectionBar` | above a table | the count lives in the bar; contextual actions only on a selection |
| `Inspector` / `InspectorSection` | the selected record | portal into the shell's right pane; collapse keeps it mounted; `onClose` clears your selection; focus returns to the row |
| `EvidenceRef` | any exhibit, message or artifact reference | Copy reference, Open original (an audited view); ids only |
| `Timestamp` | every time on screen | one formatter (`lib/format/time.ts`), always with its zone; `assumed` marks zoneless times; null reads "Undated" |
| `AvailabilityState` | unavailable, insufficient, empty, error | always name the reason and, when one exists, the recovery action |
| `ExperimentalNotice` | every experimental method's result area | outlined, "EXPERIMENTAL", the unmet-gate sentence; never a chip, never a stripe |
| `WithheldInterpretation` | any agent interpretation outside the review pane | see section 6 |
| `StatusLabel` | validated / descriptive / experimental | one label per row |
| `HelpTip` | every substantial function | what it does, what it never concludes, where inputs come from |
| `useShortcuts` | module keys | listed automatically in the `?` overlay |
| `SplitPane`, `ResizeHandle` | resizable regions | keyboard resizable; widths remembered per viewer |
| `Icon` | all icons | the one SVG set; add a glyph there, never use an emoji or Unicode glyph |

Owner taste, enforced in review: no emoji or glyph icons, no coloured edge stripes, no chip
clouds, one item per row in labelled tables, no card grids or giant headings, no decorative
analytics, times always with a zone.

## 5. Help, status and evidence rules

- Every module's `help` and `status.gate` appear in the crumbs' help tip; put function-level
  help on panels with `HelpTip`.
- Validated output names its calibration population. Raw scores are "uncalibrated similarity".
- Content opens only through the audited routes; keep content in memory, drop it on the next
  selection; nothing text-derived in the URL, local storage or logs.
- During an ER07 review session the API filters the case; do not show anything that could name
  withheld material (the Overview hides the case history while a session is active).

## 6. Agent interpretation: originals first (AI-3)

Any agent-drafted interpretation (lead claims, investigation drafts, assistant proposals)
outside the lead review pane MUST be rendered through `WithheldInterpretation`. Until the
review reveals it, the component renders only the item's id, its status and the count of cited
originals; the prose is a render function that is never called, so it is not in the DOM, a
title or an aria-label.

```tsx
<WithheldInterpretation
  revealed={review.state === "interpretation_shown" || review.state === "verified" || review.state === "promoted"}
  id={lead.lead_id}
  status={STATE_TEXT[review.state]}
  citedOriginals={review.originals.length}
  openedOriginals={review.n_opened}
  action={{ label: "Review originals", onClick: () => w.go({ tab: "leads", merge: { ld: review.review_id } }, true) }}
>
  {() => <p>{lead.claim}</p>}
</WithheldInterpretation>
```

The lead lists read `GET .../investigations/{job}/lead-summaries` (no interpretation) and queue
with `POST .../investigations/{job}/leads/{lead}/review` (the server copies the stored draft), so
a draft's prose never reaches the browser outside the review. The older `GET .../leads` and
`POST .../lead-reviews {draft}` are deprecated for one release (docs/notes/redesign-findings-2.md).

## 7. Tests

- Existing specs keep their intent; update locators only where the UI moved. Section and module
  links: `tab(page, "Content reuse")` from `e2e/caseWorkspace.ts` (a link in the "Case sections"
  navigation, `aria-current="page"` when open). The module workspace is `main#main`.
- Add a spec for your module's new flows (keyboard, inspector, reload and Back).
- Screenshots at 1920x1080 and 1440x900 into the redesign shots folder named in the brief, with a
  `manifest.json` of file, screen and caption.
- Checks: `npm run lint` (0 errors), `npx tsc --noEmit`, the e2e suite
  (`E2E_PORT=<your port> E2E_API_PORT=<port+10> npx playwright test`).
