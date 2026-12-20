import { ComparisonBench } from "@/components/workspace/ComparisonBench";
import { ModuleFrame } from "@/components/shell/ModuleFrame";
import { parseCompareDraft } from "@/lib/modules/compareDraft";

export const metadata = {
  title: "Compare · Ryuzaki",
  description: "Analysis > Authorship > Compare: a questioned sample against a known writer, in this case.",
};

/** Analysis > Authorship > Compare (the comparison bench, hosted). Keeps the legacy inputs:
 *  ?q=E1:account&k=E2:account presets, ?spec=<id> or ?pair=<run>.<i>.<j> (lib/legacyRoutes.ts). */
export default async function ComparePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params;
  const q = await searchParams;
  const caseId = /^[0-9a-f]{32}$/.test(id) ? id : null;
  const pick = (v: unknown) => {
    if (typeof v !== "string") return null;
    const [, fileId, speaker] = /^(E[1-9][0-9]{0,3}):(.{1,200})$/.exec(v) ?? [];
    return fileId && speaker ? { fileId, speaker } : null;
  };
  const opaque = (v: unknown, re: RegExp) => (typeof v === "string" && re.test(v) ? v : null);
  const specId = opaque(q.spec, /^[0-9a-f]{32}$/);
  const pair = opaque(q.pair, /^[0-9a-f]{32}\.[0-9]{1,5}\.[0-9]{1,5}$/);
  let specRef: { spec: string } | { pair: string } | null = null;
  if (caseId && specId) specRef = { spec: specId };
  else if (caseId && pair) specRef = { pair };
  const preset = caseId && !specRef ? { questioned: pick(q.q), known: pick(q.k) } : null;
  // Evidence > Compare selected: two slots of ids for the examiner to confirm (lib/modules/compareDraft.ts).
  const draft = caseId && !specRef ? parseCompareDraft(q) : null;
  return (
    <ModuleFrame moduleId="compare">
      <ComparisonBench caseId={caseId} preset={preset} specRef={specRef} draft={draft} />
    </ModuleFrame>
  );
}
