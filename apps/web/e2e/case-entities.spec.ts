// Optional 11: case-local entity mentions in the Evidence detail pane and the sidebar, against
// the REAL API (scripts/e2e_live_api.py). The case holds the synthetic development chats of
// tests/fixtures/synthetic_only/entities (E1 Discord shape, E2 Telegram shape); expected values
// and spans come from annotations-dev.json, never from the API. Covers: highlighting next to
// emoji and a combining mark, confirm, link to a new entity, undo, adjust a span from a text
// selection, mark a name, the sidebar filter, reopening, isolation across cases, deletion of a
// ref-dependent mention, and that no value reaches the URL or the case history. With
// RP_GALLERY=<dir> it writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, facet } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 1000 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Gold = { start: number; end: number; type: string; referent: string; quoted: boolean };
type Ann = { namespace: string; text: string; mentions: Gold[] };
const DIR = join(FIX, "entities");
const DEV = (JSON.parse(readFileSync(join(DIR, "annotations-dev.json"), "utf8")) as { messages: Ann[] }).messages;
const E1 = DEV.filter((m) => m.namespace === "discord");
const E2 = DEV.filter((m) => m.namespace === "telegram");
const GALLERY = process.env.RP_GALLERY;
const value = (m: Ann, g: Gold) => [...m.text].slice(g.start, g.end).join("");
const rowOf = (msgs: Ann[], needle: string) => msgs.findIndex((m) => m.text.includes(needle));

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Entity mentions (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, name] of [
    ["E1", "E1-dispatch-room-discord.json"],
    ["E2", "E2-pilot-dm-telegram.json"],
  ] as const) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
      multipart: { file_id: fileId, file: { name, mimeType: "application/json", buffer: readFileSync(join(DIR, name)) } },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

let caseId = "";
test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

async function openRow(page: Page, ref: string) {
  await page.locator(`[data-ref="${ref}"]`).click({ timeout: 30_000 });
  const detail = page.getByTestId("evidence-detail");
  await detail.getByRole("button", { name: "Open message" }).click();
  await expect(detail.getByTestId("evidence-text")).toBeVisible();
  return detail;
}

async function selectText(page: Page, needle: string) {
  await page.getByTestId("evidence-text").locator("p").evaluate((el, n) => {
    const full = el.textContent;
    const at = full.indexOf(n);
    // Walk the text nodes (marks split the text) to the needle's start and end.
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let pos = 0;
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const len = node.textContent?.length ?? 0;
      if (pos <= at && at < pos + len) range.setStart(node, at - pos);
      if (pos < at + n.length && at + n.length <= pos + len) range.setEnd(node, at + n.length - pos);
      pos += len;
    }
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(range);
  }, needle);
}

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.getByTestId("evidence-detail").screenshot({ path: join(GALLERY, `P11-${name}.png`) });
}

test("mentions are marked next to emoji and combining marks; confirm, link, undo", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  // An email after an astral emoji: the UTF-16 offsets mark exactly the address.
  const er = rowOf(E1, "\u{1F4E7}");
  let detail = await openRow(page, `E1:${er}`);
  const email = E1[er]!.mentions[0]!;
  await expect(detail.getByTestId("evidence-text").locator("mark")).toHaveText(value(E1[er]!, email));
  // A handle holding a combining mark: the mark is never split from its letter.
  const cr = rowOf(E1, "̈");
  detail = await openRow(page, `E1:${cr}`);
  const handle = value(E1[cr]!, E1[cr]!.mentions[0]!);
  await expect(detail.getByTestId("evidence-text").locator("mark")).toHaveText(handle);
  expect(handle).toContain("̈");

  // The @tide_crew message: confirm, then link to a new entity, then undo the link.
  const tr = rowOf(E1, "Ask @tide_crew");
  detail = await openRow(page, `E1:${tr}`);
  const table = detail.getByRole("table", { name: "Mentions in this message" });
  await expect(table).toContainText("@tide_crew");
  await expect(table).toContainText("Same string 2 times in the case");
  await table.getByRole("button", { name: "@tide_crew" }).click();
  const selected = detail.getByRole("group", { name: "Selected mention" });
  await selected.getByRole("button", { name: "Confirm" }).click();
  await expect(table.getByTestId("mention-review")).toContainText("Confirmed");
  await selected.getByLabel("New entity label").fill("Tide crew lead");
  await selected.getByRole("button", { name: "Make and link" }).click();
  await expect(table.getByTestId("mention-review")).toContainText("refers to Tide crew lead");
  await shot(page, "linked");
  await selected.getByRole("button", { name: "Undo last change" }).click();
  await expect(table.getByTestId("mention-review")).not.toContainText("refers to");
  await expect(table.getByTestId("mention-review")).toContainText("Confirmed");
  await selected.getByLabel("Link to entity").selectOption({ label: "Tide crew lead" });
  await selected.getByRole("button", { name: "Link", exact: true }).click();
  await expect(table.getByTestId("mention-review")).toContainText("refers to Tide crew lead");
  await expect(selected.getByRole("table", { name: "Review history" })).toContainText("Undone");

  // The other @tide_crew is not linked by the shared string: the sidebar shows it needs attention.
  const side = page.getByTestId("mention-facets");
  await facet(page, "mentions");
  await expect(side.getByRole("list", { name: "Strings that need attention" })).toContainText("1 not linked");
  // No value reaches the URL or the case history.
  expect(page.url()).not.toContain("tide");
  const hist = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).text();
  expect(hist).not.toContain("tide_crew");
  expect(hist).not.toContain("Tide crew lead");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("adjust a span and mark a name from a text selection; reopen keeps them", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  const pr = rowOf(E1, "@pilot_line");
  let detail = await openRow(page, `E1:${pr}`);
  const table = detail.getByRole("table", { name: "Mentions in this message" });
  await expect(table).toContainText("On a quoted line");
  await table.getByRole("button", { name: "@pilot_line" }).click();
  await selectText(page, "pilot_line");
  await detail.getByRole("group", { name: "Selected mention" }).getByRole("button", { name: "Adjust to selected text" }).click();
  await expect(detail.getByTestId("evidence-text").locator("mark")).toHaveText("pilot_line");

  const nr = rowOf(E1, "Mara said");
  detail = await openRow(page, `E1:${nr}`);
  await expect(detail.getByText("No mentions found in this message.")).toBeVisible();
  await selectText(page, "Mara");
  await detail.getByLabel("Mark selected text as").selectOption("name");
  await detail.getByRole("button", { name: "Mark selected text" }).click();
  await expect(detail.getByTestId("evidence-text").locator("mark")).toHaveText("Mara");
  await expect(detail.getByRole("table", { name: "Mentions in this message" })).toContainText("Marked by examiner");
  await shot(page, "marked-name");

  await page.reload();
  detail = await openRow(page, `E1:${pr}`);
  await expect(detail.getByTestId("evidence-text").locator("mark")).toHaveText("pilot_line");
});

test("the sidebar filters the table by type and entity; cases are isolated; deletion removes mentions", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  const side = page.getByTestId("mention-facets");
  await facet(page, "mentions");
  await side.getByRole("radio", { name: "Email address" }).check();
  await expect(page).toHaveURL(/mn=email/);
  const withEmail = DEV.filter((m) => m.mentions.some((g) => g.type === "email")).length;
  await expect(page.locator("tr[data-ref]")).toHaveCount(withEmail);
  await facet(page, "mentions");
  await side.getByRole("radio", { name: "Tide crew lead" }).check();
  await expect(page.locator("tr[data-ref]")).toHaveCount(1);
  await expect(page.locator(`[data-ref="E1:${rowOf(E1, "Ask @tide_crew")}"]`)).toBeVisible();
  if (GALLERY) await page.screenshot({ path: join(GALLERY, "P11-sidebar-filter.png") });
  await facet(page, "mentions");
  await side.getByRole("radio", { name: "Any or none" }).check();
  await expect(page.locator("tr[data-ref]")).toHaveCount(DEV.length);

  // Another case with the same bytes: nothing reviewed there.
  const other = await seed(request);
  const ov = await (await request.get(`${LIVE_API}/v1/cases/${other}/entities`)).json();
  expect(ov.entities).toEqual([]);
  expect(ov.mentions.every((m: { status: string }) => m.status === "candidate")).toBe(true);

  // Deleting E1 removes its mentions and the entity's link.
  expect((await request.delete(`${LIVE_API}/v1/cases/${caseId}/files/E1`)).status()).toBe(204);
  const after = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/entities`)).json();
  expect(after.mentions.every((m: { mention: { ref: { file_id: string } } }) => m.mention.ref.file_id === "E2")).toBe(true);
  expect(after.entities[0].links).toEqual([]);
  expect(E2.length).toBeGreaterThan(0);
});
