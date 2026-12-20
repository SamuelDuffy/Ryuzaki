import "@fontsource-variable/schibsted-grotesk";
import Link from "next/link";
import { Panel, ViewHeader } from "@/components/ui";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import a from "./about.module.css";

export const metadata = {
  title: "About · Settings · Ryuzaki",
  description: "What Ryuzaki does, how to use it, how reliable it is, and when to be careful.",
};

// Every figure below comes from the locked final tests on people the tool had never seen
// (artifacts/analyses/w4a_apply-*; docs/examiner-briefing.html lists the same sources).
const BEST = [
  ["Group chat", "100 known, 25 questioned", "99.7", "2.9"],
  ["Forum posts", "25 and 25", "97.9", "1.7"],
  ["Technical email", "25 and 25", "84.5", "0.4"],
  ["Text messages", "50 and 50", "52", "0 seen"],
  ["Business email", "25 and 25", "11", "0 seen"],
];
const MINIMUM = [
  ["Forum posts", "10 known, 5 questioned", "79", "4.3"],
  ["Technical email", "10 and 10", "74", "3.4"],
  ["Group chat", "10 and 5", "37", "1.4"],
  ["Text messages", "10 and 5", "14", "1.1"],
  ["Business email", "10 and 5", "0", "0 seen"],
];
const CAREFUL = [
  [
    "The writer may be disguising their style",
    "When people deliberately wrote unlike themselves, Ryuzaki could hardly tell them from strangers. Disguise did not make strangers look like them.",
    "An Inconsistent result never clears someone who might have disguised their writing.",
  ],
  [
    "AI tools may have written or rewritten the text",
    "If only the questioned side was rewritten by AI, the real writer was almost never recognised. If both sides were AI-written, different people looked alike in up to 81 of 100 email comparisons. Ryuzaki checks for this and answers Inconclusive when it flags it, but the check is not perfect.",
    "Ask whether either side could have been written with an AI tool.",
  ],
  [
    "Someone forged a person’s style using Ryuzaki itself",
    "An attacker who used the tool to pick convincing rewrites got a wrong Supports in 11 of 40 tries. Plain imitation without the tool did not work.",
    "If a frame-up is plausible, treat Supports as one piece of evidence, not proof.",
  ],
  [
    "The two sides were written far apart in time",
    "More than 18 months apart, real matches found fell from 73 to 51 in 100 in a test on technical email. It did not cause more wrong matches.",
    "Note the dates of both sides.",
  ],
  [
    "Both sides are about the same topic",
    "Wrong Supports on forum posts clustered in pairs about the same subject. Ryuzaki shows a warning when the sides share a lot of vocabulary.",
    "Read a topic warning as a reason for extra caution.",
  ],
];

export default function AboutPage() {
  return (
    <main id="main" className={`${g.page} ${g.narrow}`}>
      <Crumbs trail={[{ label: "Settings", href: "/settings" }, { label: "About" }]} />
      <ViewHeader
        title="Ryuzaki compares writing style. It never names who wrote something."
        description="A case review workstation on this computer: exhibits, evidence review, timeline, connections and findings. Its specialist analysis compares the writing style of a known writer with writing whose author is in question, and gives one of three answers."
      />

      <Panel title="The three answers of a comparison" titleId="about-answers-h" flush>
        <dl className={a.answers}>
          <dt>Supports</dt>
          <dd>The questioned writing is consistent with the known writer, more than with other people tested.</dd>
          <dt>Inconsistent</dt>
          <dd>The styles differ more than one writer’s usually do. Weaker evidence than Supports.</dd>
          <dt>Inconclusive</dt>
          <dd>Too little text, mismatched kinds of writing, possible AI text, or a grey-zone result. Not evidence either way.</dd>
        </dl>
      </Panel>

      <Panel title="How to use it" titleId="about-use-h">
        <ol className={a.steps}>
          <li>
            <b>Open or create a case</b> on <Link href="/">Cases</Link> and add exhibits: WhatsApp, Discord, Telegram or Slack exports, email, plain chat logs, images, logs and other files. They are read
            on this computer and never uploaded.
          </li>
          <li>
            <b>Review the evidence</b> in the case: Evidence, Timeline and Connections, with every reference traceable to its original.
          </li>
          <li>
            <b>Compare when needed</b> under Analysis, Authorship, Compare: pick the questioned account and the known writer. If you know the same person used other accounts, add them too: that is your
            assumption, and the report records it.
          </li>
          <li>
            <b>Read the answer</b> with its strength, how tests at this amount of writing turned out, and the writing habits behind it. The full report is printable and records every input.
          </li>
        </ol>
        <p className={a.note}>
          One comparison without saving a case: <Link href="/compare">Compare outside a case</Link>. Retention and deletion: <Link href="/settings/storage">Storage and retention</Link>.
        </p>
      </Panel>

      <Panel title="How reliable it is" titleId="about-rel-h">
        <p className={a.note}>
          Measured once, after every setting was locked, on people the tool had never seen. “Found” is out of 100 pairs where the same person wrote both sides; “wrongly matched” is out of 100 pairs of
          different people.
        </p>
        <div className={a.tables}>
          <ResultTable caption="With plenty of writing" rows={BEST} />
          <ResultTable caption="With only the minimum" rows={MINIMUM} />
        </div>
        <p className={a.note}>
          Text messages and business email stay cautious even with plenty of writing: the tool was tuned on only 25 and 23 people for those, so most real matches come back Inconclusive rather than wrong. In
          those two, no pair of different people got a wrong Supports in testing.
        </p>
        <p className={a.source}>
          Source: <code>artifacts/analyses/w4a_apply-*</code> (the locked final tests). Every validation run is in <Link href="/research">Methods and validation</Link>.
        </p>
      </Panel>

      <Panel title="When to be careful" titleId="about-care-h" flush>
        <table className={a.table}>
          <caption className={a.srOnly}>Conditions that weaken a result, what testing showed, and what to do</caption>
          <thead>
            <tr>
              <th scope="col" style={{ width: "24%" }}>
                Condition
              </th>
              <th scope="col">What testing showed</th>
              <th scope="col" style={{ width: "30%" }}>
                What to do
              </th>
            </tr>
          </thead>
          <tbody>
            {CAREFUL.map(([title, body, todo]) => (
              <tr key={title}>
                <th scope="row">{title}</th>
                <td>{body}</td>
                <td>{todo}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <div className={a.two}>
        <Panel title="What it never does" titleId="about-never-h">
          <ul className={a.list}>
            <li>Name who wrote something, or pick one suspect from several.</li>
            <li>Search other people’s accounts for a match.</li>
            <li>Send your files anywhere: everything stays on this computer.</li>
            <li>Decide for you: its assistant only proposes, and is off by default.</li>
          </ul>
        </Panel>
        <Panel title="How it works" titleId="about-how-h">
          <p className={a.note}>
            A published style model (LUAR) turns each side’s messages into a style fingerprint. The similarity of the two fingerprints is converted into a likelihood ratio using reference writers of the
            same kind of writing, so the answer says how much more likely the writing is if one person wrote both sides.
          </p>
          <p className={a.note}>
            Installed profiles and their calibration populations: <Link href="/settings/models">Models and tools</Link>.
          </p>
        </Panel>
      </div>

      <Panel title="Words used here" titleId="about-words-h">
        <dl className={a.glossary}>
          <dt>Questioned writing</dt>
          <dd>The writing whose author is in doubt.</dd>
          <dt>Known writing</dt>
          <dd>Writing you know the person produced.</dd>
          <dt>Likelihood ratio</dt>
          <dd>How many times more likely the writing is if one person wrote both sides than if someone else did.</dd>
          <dt>Calibration</dt>
          <dd>Checking scores against many real writers, so the numbers mean what they say.</dd>
        </dl>
      </Panel>
      <p className={a.source}>The Ryuzaki wordmark uses the “Death Note” font by MedRida, via FontGet.com.</p>
    </main>
  );
}

function ResultTable({ caption, rows }: { caption: string; rows: string[][] }) {
  return (
    <table className={a.table}>
      <caption className={a.caption}>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">Kind of writing</th>
          <th scope="col">Messages</th>
          <th scope="col" className={a.num}>
            Found
          </th>
          <th scope="col" className={a.num}>
            Wrongly matched
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([kind, msgs, found, wrong]) => (
          <tr key={kind}>
            <th scope="row">{kind}</th>
            <td>{msgs}</td>
            <td className={a.num}>{found}</td>
            <td className={a.num}>{wrong}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
