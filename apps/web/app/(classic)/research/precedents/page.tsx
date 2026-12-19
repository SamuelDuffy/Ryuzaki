import { Suspense } from "react";
import { Precedents } from "./Precedents";

export const metadata = { title: "Precedents · Ryuzaki research" };

/** ER01: a local reference library of published decisions. Not case evidence. */
export default function PrecedentsPage() {
  return (
    <Suspense fallback={<p role="status">Loading…</p>}>
      <Precedents />
    </Suspense>
  );
}
