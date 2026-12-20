// Case workspace specs: make a saved case on the REAL API (scripts/e2e_live_api.py) holding the
// synthetic Harbour Dispatch exhibits (tests/fixtures/synthetic_only/): E1 (Discord), E2 (CSV
// with its approved field mapping) and, for Style change, E3 (the Harbour stream).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";

export const FIX = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only");
export const DISPATCH = JSON.parse(readFileSync(join(FIX, "harbour_dispatch", "expected.json"), "utf8")) as {
  order: [string, number][];
  rows: Record<string, { row_index: number; account_label: string }[]>;
  cases: { harbour_dispatch: { exhibits: { E2: { mapping: Record<string, string> } } } };
};
export const STREAM = JSON.parse(readFileSync(join(FIX, "harbour_stream", "expected.json"), "utf8")) as {
  start: string;
  reference_end: string;
  end: string;
  n_account_messages: number;
};

const FILES: Record<string, { path: string; mime: string; mapping?: Record<string, string> }> = {
  E1: { path: join(FIX, "harbour_dispatch", "E1-dispatch-discord.json"), mime: "application/json" },
  E2: {
    path: join(FIX, "harbour_dispatch", "E2-dispatch-log.csv"),
    mime: "text/csv",
    mapping: DISPATCH.cases.harbour_dispatch.exhibits.E2.mapping,
  },
  E3: { path: join(FIX, "harbour_stream", "E3-harbour-desk-stream.json"), mime: "application/json" },
  mail: { path: join(FIX, "email_recipients", "E1-recipients.mbox"), mime: "application/mbox" },
};

/** A new case with the named exhibits, added in order (so they get the ids E1, E2, ...). */
export async function makeCase(request: APIRequestContext, exhibits: ("E1" | "E2" | "E3" | "mail")[], name = "Harbour Dispatch (synthetic)") {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const x of exhibits) await addExhibit(request, caseId, x);
  return caseId;
}

export async function addExhibit(request: APIRequestContext, caseId: string, x: "E1" | "E2" | "E3" | "mail" | "other") {
  const f =
    x === "other"
      ? { path: join(FIX, "harbour_dispatch", "other-case-telegram.json"), mime: "application/json", mapping: undefined }
      : FILES[x]!;
  const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
    file: { name: f.path.split("/").at(-1)!, mimeType: f.mime, buffer: readFileSync(f.path) },
  };
  if (f.mapping) {
    multipart.mapping = JSON.stringify(f.mapping);
    multipart.mapping_source = "examiner";
  }
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart });
  expect(r.status()).toBe(201);
}

/** The case's account refs by "<exhibit>:<label>" (from the evidence events, metadata only). */
export async function accountRefs(request: APIRequestContext, caseId: string): Promise<Record<string, string>> {
  const r = await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?limit=200`);
  const out: Record<string, string> = {};
  for (const ev of (await r.json()).events as { ref: { file_id: string }; account_label: string; account: { account_ref: string } }[])
    out[`${ev.ref.file_id}:${ev.account_label}`] = ev.account.account_ref;
  return out;
}

/** A case section or module in the section navigation (it was a tab before the redesign). */
export const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Case sections" }).getByRole("link", { name, exact: true });

export const SHOTS = process.env.CASE_SHOTS;
/** A 1440x900 screenshot for the review gallery, when CASE_SHOTS names a folder. `at`: scroll
 *  that element to the top of the view first (the drilldown being shown). */
export async function shot(page: Page, name: string, at?: Locator) {
  if (!SHOTS) return;
  if (at)
    await at.evaluate((el) => {
      el.scrollIntoView({ block: "start" });
      window.scrollBy(0, -16);
    });
  else await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(150);
  await page.screenshot({ path: join(SHOTS, `${name}.png`), fullPage: false });
}

/** Evidence > a facet menu above the list (Review, Mentions, File checks, Search, Fields), open. */
export async function facet(page: Page, id: string) {
  const btn = page.locator(`[data-facet="${id}"]`);
  if ((await btn.getAttribute("aria-expanded")) !== "true") await btn.click();
  return page.locator(`#facet-${id}`);
}
