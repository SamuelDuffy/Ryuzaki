import { InvestigatorGate } from "./InvestigatorGate";

export const metadata = { title: "Investigator release gate · Ryuzaki research" };

/** AI-GATE: the investigator release gate, read from the committed gate run. */
export default function InvestigatorGatePage() {
  return <InvestigatorGate />;
}
