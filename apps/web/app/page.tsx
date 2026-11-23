import Link from "next/link";

export default function Home() {
  return (
    <>
      <h1>Compare writing-style evidence between two text collections</h1>
      <p>
        TextStyle reports whether the writing style of two message collections is consistent with a common author. It
        does <strong>not</strong> establish identity, and short or insufficient input gives an inconclusive result.
      </p>
      <div className="button-row">
        <Link href="/compare" className="button-link primary">
          Compare two collections
        </Link>
        <Link href="/demo/compare" className="button-link">
          Try demo mode (synthetic fixtures, no upload)
        </Link>
      </div>
    </>
  );
}
