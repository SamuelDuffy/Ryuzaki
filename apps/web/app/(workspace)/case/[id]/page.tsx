import "@fontsource-variable/schibsted-grotesk";
import { CaseView } from "@/components/cases/CaseView";

export const metadata = {
  title: "Case · Ryuzaki",
  description: "One case: its questions, people, evidence and map.",
};

export default async function CasePage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <CaseView caseId={/^[0-9a-f]{32}$/.test(id) ? id : ""} />;
}
