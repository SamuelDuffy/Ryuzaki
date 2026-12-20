import { redirect } from "next/navigation";
import { searchRedirect } from "@/lib/legacyRoutes";

/** Legacy Cross-compare link: into the case's Analysis > Authorship > Cross-compare, or Cases
 *  with a prompt to choose a case. */
export default async function LegacySearchPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  redirect(searchRedirect(await searchParams));
}
