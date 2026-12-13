import "@fontsource-variable/schibsted-grotesk";
import { ComparisonBench } from "@/components/workspace/ComparisonBench";

export const metadata = {
  title: "Compare · Ryuzaki",
  description:
    "Questioned writing on the left, the known writer on the right, the evidence pool below.",
};

/** Home: the comparison bench. With ?case=<id> it works inside that saved case. */
export default async function BenchPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const q = await searchParams;
  const id =
    typeof q.case === "string" && /^[0-9a-f]{32}$/.test(q.case) ? q.case : null;
  // From cross-compare: ?q=E1:account&k=E2:account preselects the two sides (case mode only).
  const pick = (v: unknown) => {
    if (typeof v !== "string") return null;
    const [, fileId, speaker] = /^(E[1-9][0-9]{0,3}):(.{1,200})$/.exec(v) ?? [];
    return fileId && speaker ? { fileId, speaker } : null;
  };
  const preset = id ? { questioned: pick(q.q), known: pick(q.k) } : null;
  // T02: an opaque reference to a comparison specification (?spec=<id>), or to a pair of a
  // recorded Cross-compare screen (?pair=<ref>) that the bench turns into one. Case mode only.
  const opaque = (v: unknown, re: RegExp) => (typeof v === "string" && re.test(v) ? v : null);
  const specId = opaque(q.spec, /^[0-9a-f]{32}$/);
  const pair = opaque(q.pair, /^[0-9a-f]{32}\.[0-9]{1,5}\.[0-9]{1,5}$/);
  let specRef: { spec: string } | { pair: string } | null = null;
  if (id && specId) specRef = { spec: specId };
  else if (id && pair) specRef = { pair };
  return <ComparisonBench caseId={id} preset={specRef ? null : preset} specRef={specRef} />;
}
