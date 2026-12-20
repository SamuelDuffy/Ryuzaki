import "@fontsource-variable/schibsted-grotesk";
import { redirect } from "next/navigation";
import { CasesHome } from "@/components/cases/CasesHome";
import { rootRedirect } from "@/lib/legacyRoutes";

export const metadata = {
  title: "Cases · Ryuzaki",
  description: "Cases on this computer: open one, start a new one, or open the sample case.",
};

/** Home: Cases. A legacy bench link (/?case=<id>&spec|pair|q|k) goes to the case's Compare. */
export default async function HomePage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const q = await searchParams;
  const to = rootRedirect(q);
  if (to) redirect(to);
  const notice = q.notice === "invalid-case" ? "invalid-case" : null;
  const intent = q.intent === "cross-compare" ? "cross-compare" : null;
  return <CasesHome notice={notice} intent={intent} />;
}
