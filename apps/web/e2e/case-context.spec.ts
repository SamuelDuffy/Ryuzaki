// RP06: context views against the REAL API (scripts/e2e_live_api.py). The case holds the
// synthetic context_mixed fixture: E1 an mbox with explicit parent/child and attachment links, a
// duplicate Message-ID and an incomplete thread; E2 a Telegram export with replies, a missing
// parent, calls, an attachment that was not exported and the same name under two user ids (and
// in E1). Expectations come from the fixture's hand-written expected.json, never from the app.
// With RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

const DIR = join(FIX, "context_mixed");
type Thread = {
  focus: [string, number];
  basis: string;
  order: number[];
  missing_parents?: Record<string, string>;
  ambiguous_parents?: Record<string, number>;
  duplicate_native_id?: Record<string, number[]>;
  linked_attachments?: Record<string, string[]>;
  unlinked_attachments?: Record<string, string>;
  children?: Record<string, number[]>;
};
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  exhibits: Record<string, { filename: string }>;
  threads: Thread[];
  contacts: Record<string, Record<string, { ambiguity: string[]; same_label_elsewhere: string[]; n_sent: number }>>;
  calls: { caller_label: string; native_id: string }[];
};
const GALLERY = process.env.RP_GALLERY;
const MIME: Record<string, string> = { E1: "application/mbox", E2: "application/json" };

async function shot(page: Page, name: string, at?: string) {
  if (!GALLERY) return;
  if (at) await page.getByTestId(at).evaluate((x) => x.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Context mixed (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
      multipart: { file_id: fileId, file: { name: ex.filename, mimeType: MIME[fileId]!, buffer: readFileSync(join(DIR, ex.filename)) } },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

const viewed = async (request: APIRequestContext, caseId: string) =>
  ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[]).filter(
    (x) => x.event === "content_viewed",
  );

const thread = (page: Page) => page.getByTestId("thread");
const threadRows = (page: Page) => thread(page).locator('[data-testid="thread-message"]');
const spec = (fileId: string, row: number) => EXP.threads.find((t) => t.focus[0] === fileId && t.focus[1] === row)!;

async function select(page: Page, fileId: string, row: number) {
  await page.locator(`[data-ref="${fileId}:${row}"]`).click();
  await expect(thread(page).locator('[data-testid="thread-meta"]')).toBeVisible({ timeout: 30_000 });
  await expect(thread(page).locator(`[data-testid="thread-message"][aria-current="true"]`)).toHaveAttribute("data-row", String(row));
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("thread: order, parent and child links, missing parents, attachments, source pivots", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator('[data-ref="E1:0"]')).toBeVisible({ timeout: 30_000 });

  // The email thread of the root message: the References root joins its replies.
  const root = spec("E1", 0);
  await select(page, "E1", 0);
  await expect(thread(page).getByTestId("thread-meta")).toContainText(`Email thread · ${root.order.length} messages · E1 only · 1 missing parent`);
  expect(await threadRows(page).evaluateAll((els) => els.map((x) => Number(x.getAttribute("data-row"))))).toEqual(root.order);
  for (const [r, native] of Object.entries(root.missing_parents!)) {
    const marker = threadRows(page).and(page.locator(`[data-row="${r}"]`)).locator('[data-state="missing-parent"]');
    await expect(marker).toContainText("Parent missing");
    await expect(marker).toContainText(native);
  }
  const atts = thread(page).getByTestId("thread-attachment");
  for (const names of Object.values(root.linked_attachments!))
    for (const n of names) await expect(atts.filter({ hasText: n })).toHaveAttribute("data-link", "linked");
  for (const [n, link] of Object.entries(root.unlinked_attachments!)) await expect(atts.filter({ hasText: n })).toHaveAttribute("data-link", link);
  await expect(page.getByTestId("thread-recipients").first()).toContainText("Cc: Sam Ortiz <sam.ortiz@harbour-context.example>");
  await shot(page, "RP06-thread-email", "thread");

  // Child link, then parent link: the selection moves; the shared URL names the message.
  await thread(page).locator('[data-child-row="1"]').click();
  await expect(page).toHaveURL(/m=E1\.[0-9a-f]{32}\.1/);
  await expect(threadRows(page).and(page.locator('[aria-current="true"]'))).toHaveAttribute("data-row", "1");
  await thread(page).locator('[data-parent-row="0"]').click();
  await expect(page).toHaveURL(/m=E1\.[0-9a-f]{32}\.0/);
  await expect(page.locator('[data-ref="E1:0"]')).toHaveAttribute("aria-selected", "true");

  // Source pivot from a message row: narrows to its exhibit and selects it.
  await thread(page).getByRole("button", { name: "Show row 2 in source" }).click();
  await expect(page).toHaveURL(/f=E1/);
  await expect(page).toHaveURL(/m=E1\.[0-9a-f]{32}\.2/);
  await expect(page.locator('[data-ref="E1:2"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await expect(page.locator('[data-ref^="E2:"]')).toHaveCount(0);

  // Source pivot from a linked attachment: its parent message.
  await thread(page).getByRole("button", { name: "Show the parent of gate-log.csv in source" }).click();
  await expect(page).toHaveURL(/m=E1\.[0-9a-f]{32}\.0/);
  await expect(page.locator('[data-ref="E1:0"]')).toHaveAttribute("aria-selected", "true");

  // A duplicate native id: both holders listed and marked, the reply and the attachment unlinked.
  const dup = spec("E1", 6);
  await select(page, "E1", 6);
  expect(await threadRows(page).evaluateAll((els) => els.map((x) => Number(x.getAttribute("data-row"))))).toEqual(dup.order);
  for (const rows of Object.values(dup.duplicate_native_id!))
    for (const r of rows) await expect(threadRows(page).and(page.locator(`[data-row="${r}"]`)).locator('[data-state="duplicate-id"]')).toBeVisible();
  for (const [r, n] of Object.entries(dup.ambiguous_parents!))
    await expect(threadRows(page).and(page.locator(`[data-row="${r}"]`)).locator('[data-state="ambiguous-parent"]')).toContainText(`${n} messages hold`);
  for (const [n, link] of Object.entries(dup.unlinked_attachments!)) await expect(atts.filter({ hasText: n })).toHaveAttribute("data-link", link);
  await expect(thread(page).getByTestId("thread-meta")).toContainText("1 ambiguous parent");

  // Telegram: a reply chain, then an incomplete thread (a reply to an id the export lacks).
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator('[data-ref="E2:0"]')).toBeVisible({ timeout: 30_000 });
  const chain = spec("E2", 0);
  await select(page, "E2", 0);
  await expect(thread(page).getByTestId("thread-meta")).toContainText("Reply chain");
  expect(await threadRows(page).evaluateAll((els) => els.map((x) => Number(x.getAttribute("data-row"))))).toEqual(chain.order);
  await expect(atts.filter({ hasText: "roster.pdf" })).toContainText("not included in the export");
  await expect(thread(page)).toContainText("Not read here: forwarded_from (1)");
  await shot(page, "RP06-thread-chat", "thread");
  const lone = spec("E2", 3);
  await select(page, "E2", 3);
  await expect(thread(page).getByTestId("thread-meta")).toContainText("No linked replies · 1 message");
  await expect(thread(page).locator('[data-state="missing-parent"]')).toContainText(lone.missing_parents!["3"]!);

  // Metadata only: no message text was opened, nothing names a file in the URL.
  expect(await viewed(request, caseId)).toHaveLength(0);
  expect(decodeURIComponent(page.url())).not.toMatch(/gate-log|roster|Dana|harbour-context/);
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("contacts: exhibit-scoped records, ambiguity marked, nothing merged, calls listed", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#communications`);
  const box = page.getByTestId("contacts");
  await expect(box.getByRole("table", { name: "Contacts" })).toBeVisible({ timeout: 30_000 });
  const rows = box.getByTestId("contact");
  const n = Object.values(EXP.contacts).reduce((s, c) => s + Object.keys(c).length, 0);
  await expect(rows).toHaveCount(n);
  for (const [fileId, contacts] of Object.entries(EXP.contacts))
    for (const [label, facts] of Object.entries(contacts)) {
      const row = rows.and(page.locator(`[data-file="${fileId}"]`)).filter({ hasText: label });
      await expect(row).toHaveCount(1);
      await expect(row.locator('[data-state="ambiguous-contact"]')).toHaveCount(facts.ambiguity.length);
      if (facts.same_label_elsewhere.length)
        await expect(row.locator('[data-state="same-name-elsewhere"]')).toContainText(`Same name in ${facts.same_label_elsewhere.join(", ")} · separate record, not merged`);
    }
  const calls = box.getByTestId("call");
  await expect(calls).toHaveCount(EXP.calls.length);
  for (const c of EXP.calls) await expect(calls.filter({ hasText: `id ${c.native_id}` })).toContainText(c.caller_label);
  await box.evaluate((x) => x.scrollIntoView({ block: "start" }));
  await shot(page, "RP06-contacts");

  // No implicit merge: the same name in E1 and E2 keeps two account refs everywhere.
  const body = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/context/contacts`)).json();
  const refs = (body.result.payload.contacts as { account: { account_ref: string } }[]).map((c) => c.account.account_ref);
  expect(new Set(refs).size).toBe(refs.length);

  // Source pivot: the E2 "Dana Reyes (id …7)" record (one of two same-name accounts) opens
  // its own exhibit's messages of that account only.
  const dana = EXP.contacts.E2!["Dana Reyes (id …7)"]!;
  await rows.and(page.locator('[data-file="E2"]')).filter({ hasText: "Dana Reyes (id …7)" }).getByRole("button", { name: "Show in source" }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/f=E2/);
  await expect(page.locator('[data-ref^="E2:"]')).toHaveCount(dana.n_sent, { timeout: 30_000 });
  await expect(page.locator('[data-ref^="E1:"]')).toHaveCount(0);
});
