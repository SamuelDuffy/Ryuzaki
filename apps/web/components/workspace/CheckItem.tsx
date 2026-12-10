import { TONE_LABEL, type Check } from "@/lib/caseWorkspace";
import s from "./workspace.module.css";

/** One pre-comparison check: a tone dot, the tone for screen readers, then the text. */
export function CheckItem({ c }: { c: Check }) {
  return (
    <li className={c.tone === "todo" ? `${s.check} ${s.checkMuted}` : s.check}>
      <span className={s[`dot_${c.tone}`]} aria-hidden="true" />
      <span>
        <span className={s.srOnly}>{TONE_LABEL[c.tone]}</span>
        {c.text}
      </span>
    </li>
  );
}
