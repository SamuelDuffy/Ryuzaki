import "@fontsource-variable/schibsted-grotesk";
import { CasesGrid } from "@/components/cases/CasesGrid";

export const metadata = { title: "Cases · Ryuzaki", description: "Saved cases on this computer." };

export default function CasesPage() {
  return <CasesGrid />;
}
