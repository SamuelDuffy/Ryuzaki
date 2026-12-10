import "@fontsource-variable/schibsted-grotesk";
import Link from "next/link";
import { SiteNav } from "@/components/site/SiteNav";
import s from "@/components/workspace/workspace.module.css";
import a from "./about.module.css";

export const metadata = {
  title: "About · Ryuzaki",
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
    <div className={s.root}>
      <SiteNav />
      <main className={a.main}>
        <section className={a.hero}>
          <h1>Ryuzaki compares writing style. It never names who wrote something.</h1>
          <p className={a.lede}>
            You give it writing you know a person produced, and writing whose author is in question. It measures how alike the
            two styles are, compares that with how alike different people’s writing usually is, and gives one of three answers.
          </p>
          <div className={a.answers}>
            <div>
              <b className={a.sup}>Supports</b>
              <p>The questioned writing is consistent with the known writer, more than with other people tested.</p>
            </div>
            <div>
              <b className={a.inc}>Inconsistent</b>
              <p>The styles differ more than one writer’s usually do. Weaker evidence than Supports.</p>
            </div>
            <div>
              <b className={a.unk}>Inconclusive</b>
              <p>Too little text, mismatched kinds of writing, possible AI text, or a grey-zone result. Not evidence either way.</p>
            </div>
          </div>
        </section>

        <section className={a.panel}>
          <h2>How to use it</h2>
          <ol className={a.steps}>
            <li>
              <b>Add your files</b> to the evidence pool on the <Link href="/">Compare</Link> page: WhatsApp, Discord, Telegram or
              Slack exports, email, or plain chat logs. They are read on this computer and never uploaded.
            </li>
            <li>
              <b>Pick the questioned writing</b> on the left: one account in one file, found by searching its name or ID.
            </li>
            <li>
              <b>Pick the known writer</b> on the right. If you know the same person used other accounts, add them too: that
              is your assumption, and the report records it.
            </li>
            <li>
              <b>Press Compare.</b> The answer appears underneath with its strength, how tests at this amount of writing turned
              out, and the writing habits behind it. The full report is printable and records every input.
            </li>
          </ol>
          <p className={a.note}>
            Cases can be saved, with retention and deletion controls, on the <Link href="/case">Cases</Link> page.
          </p>
        </section>

        <section className={a.panel}>
          <h2>How reliable it is</h2>
          <p className={a.note}>
            Measured once, after every setting was locked, on people the tool had never seen. “Found” is out of 100 pairs where
            the same person wrote both sides; “wrongly matched” is out of 100 pairs of different people.
          </p>
          <div className={a.tables}>
            <div>
              <h3>With plenty of writing</h3>
              <ResultTable rows={BEST} />
            </div>
            <div>
              <h3>With only the minimum</h3>
              <ResultTable rows={MINIMUM} />
            </div>
          </div>
          <p className={a.note}>
            Text messages and business email stay cautious even with plenty of writing: the tool was tuned on only 25 and 23
            people for those, so most real matches come back Inconclusive rather than wrong. In those two, no pair of different
            people got a wrong Supports in testing.
          </p>
        </section>

        <section className={a.panel}>
          <h2>When to be careful</h2>
          <div className={a.cards}>
            {CAREFUL.map(([title, body, todo]) => (
              <div key={title} className={a.card}>
                <h3>{title}</h3>
                <p>{body}</p>
                <p className={a.todo}>{todo}</p>
              </div>
            ))}
          </div>
        </section>

        <section className={a.two}>
          <div className={a.panel}>
            <h2>What it never does</h2>
            <ul className={a.list}>
              <li>Name who wrote something, or pick one suspect from several.</li>
              <li>Search other people’s accounts for a match.</li>
              <li>Send your files anywhere: everything stays on this computer.</li>
              <li>Decide for you: its assistant only proposes, and is off by default.</li>
            </ul>
          </div>
          <div className={a.panel}>
            <h2>How it works</h2>
            <p>
              A published style model (LUAR) turns each side’s messages into a style fingerprint. The similarity of the two
              fingerprints is converted into a likelihood ratio using reference writers of the same kind of writing, so the
              answer says how much more likely the writing is if one person wrote both sides.
            </p>
            <p className={a.note}>
              Every test run, its data and its numbers are browsable on the <Link href="/research">Research</Link> page.
            </p>
          </div>
        </section>

        <section className={a.panel}>
          <h2>Words used here</h2>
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
        </section>
        <p className={a.note}>
          The Ryuzaki wordmark uses the “Death Note” font by MedRida, via FontGet.com.
        </p>
      </main>
    </div>
  );
}

function ResultTable({ rows }: { rows: string[][] }) {
  return (
    <div className={a.tableWrap}>
      <table className={a.table}>
        <thead>
          <tr>
            <th scope="col">Kind of writing</th>
            <th scope="col">Messages</th>
            <th scope="col">Found</th>
            <th scope="col">Wrongly matched</th>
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
    </div>
  );
}
