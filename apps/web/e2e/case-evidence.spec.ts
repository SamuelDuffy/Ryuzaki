// Phase 01 step 4: the Case View's Evidence tab against the REAL API (scripts/e2e_live_api.py).
// The synthetic Harbour Dispatch exhibits (tests/fixtures/synthetic_only/harbour_dispatch/) are
// added through the Case View, E2 with its field mapping; the list must follow expected.json's
// order with undated rows apart, a drill-down must be audited, and a changed case (stale
// snapshot) and an unreadable exhibit (partial) must be shown as such.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API, LIVE_API_DIR } from "./liveApi";

const FIX = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only", "harbour_dispatch");
const EXPECTED = JSON.parse(readFileSync(join(FIX, "expected.json"), "utf8")) as {
  order: [string, number][];
  scopes: { day_one: { events: [string, number][] }; undated_only: { events: [string, number][] } };
  cases: { harbour_dispatch: { exhibits: { E2: { mapping: Record<string, string> } } } };
};
const MAPPING = EXPECTED.cases.harbour_dispatch.exhibits.E2.mapping;
const E2_ROW1_TEXT = "Dispatch 17: crane 2 back in service, loading resumes on the north quay.";

const rows = (page: Page) => page.locator("[data-ref]");
const refs = (page: Page) => rows(page).evaluateAll((els) => els.map((x) => x.getAttribute("data-ref")));
const asRefs = (xs: [string, number][]) => xs.map(([f, i]) => `${f}:${i}`);

test.describe.configure({ mode: "serial", timeout: 180_000 });

test("case evidence: add the Harbour Dispatch exhibits, list, drill down (audited), stale and partial", async ({
  page,
  context,
}) => {
  const made = await context.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour Dispatch (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;

  // One case entry point: the saved Case View, Evidence tab.
  await page.goto(`/case/${caseId}`);
  await page.getByRole("tab", { name: "Evidence" }).click();
  await expect(page.getByRole("tab", { name: "Evidence" })).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/#evidence$/);
  await expect(page.locator('[data-state="empty"]')).toHaveText("No exhibits yet. Add one to list its messages.");

  // E1: a recognised Discord export. E2: a CSV read with the approved field mapping.
  const add = page.getByLabel("Add an exhibit");
  await add.setInputFiles(join(FIX, "E1-dispatch-discord.json"));
  await expect(rows(page)).toHaveCount(5, { timeout: 30_000 });
  await add.setInputFiles(join(FIX, "E2-dispatch-log.csv"));
  const mapping = page.getByTestId("field-mapping");
  await mapping.getByLabel("Author (who wrote each message)", { exact: true }).selectOption(MAPPING.speaker!);
  await mapping.getByLabel("Message text").selectOption(MAPPING.text!);
  await mapping.getByLabel("Time (optional)").selectOption(MAPPING.timestamp!);
  await mapping.getByLabel("Conversation (optional)").selectOption(MAPPING.conversation_id!);
  await mapping.getByRole("button", { name: "Preview" }).click();
  await mapping.getByRole("button", { name: "Use this mapping" }).click();
  // The add now goes through the intake queue (upload, probe, commit): allow CI's slower runs.
  await expect(mapping).toHaveCount(0, { timeout: 30_000 });

  // Dated rows in expected order, then the undated ones in their own group.
  await expect(rows(page)).toHaveCount(EXPECTED.order.length, { timeout: 30_000 });
  expect(await refs(page)).toEqual(asRefs(EXPECTED.order));
  const undated = page.getByRole("table", { name: "Undated messages" });
  await expect(undated.locator("[data-ref]")).toHaveCount(EXPECTED.scopes.undated_only.events.length);
  const tiles = page.getByRole("list", { name: "Coverage of this selection" });
  await expect(tiles).toContainText(`${EXPECTED.order.length - 2}Dated`);
  await expect(tiles).toContainText("2Undated");
  // No message text anywhere in the list.
  await expect(page.getByText(E2_ROW1_TEXT)).toHaveCount(0);

  // Select E2 row 1, then open it: text only after the explicit, audited request.
  await page.locator('[data-ref="E2:1"]').click();
  await expect(page.locator('[data-ref="E2:1"]')).toHaveAttribute("aria-selected", "true");
  const detail = page.getByTestId("evidence-detail");
  await expect(detail).toContainText("harbour-desk");
  await expect(detail).toContainText("explicit in the source");
  await expect(page.getByTestId("evidence-text")).toHaveCount(0);
  await detail.getByRole("button", { name: "Open message" }).click();
  await expect(page.getByTestId("evidence-text")).toContainText(E2_ROW1_TEXT);

  // The view is in the case history (metadata only) and shown in plain words.
  const history = await (await context.request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const views = (history.events as Record<string, unknown>[]).filter(
    (x) => x.event === "content_viewed" && x.kind === "evidence_message",
  );
  expect(views).toHaveLength(1);
  expect(views[0]).toMatchObject({ file_id: "E2", row_index: 1, n_shown: 1 });
  expect(JSON.stringify(history)).not.toContain("crane 2");

  // Refs only in the URL; nothing in browser storage.
  const url = page.url();
  expect(url).toMatch(/#evidence\?m=E2\.[0-9a-f]{32}\.1$/);
  expect(decodeURIComponent(url)).not.toContain("Dispatch");
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  expect(stored).not.toContain("crane");

  // Reload: the same row is selected, its text is not fetched again until asked.
  await page.reload();
  await expect(page.locator('[data-ref="E2:1"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await expect(page.getByTestId("evidence-text")).toHaveCount(0);
  await expect(page.getByTestId("evidence-detail")).toContainText("harbour-desk");

  // Keyboard: arrows move the selection, Enter opens the message.
  await page.locator('[data-ref="E2:1"]').focus();
  await page.keyboard.press("ArrowDown");
  await expect(page.locator('[data-ref="E2:2"]')).toBeFocused();
  await expect(page.locator('[data-ref="E2:2"]')).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("evidence-text")).toContainText("Gate C barrier");
  await expect(page).toHaveURL(/m=E2\.[0-9a-f]{32}\.2$/);

  // Dates (UTC days) and exhibits stay visible; undated rows stay apart from the dated range.
  await page.getByLabel("From", { exact: true }).fill("2026-03-01");
  await page.getByLabel("To", { exact: true }).fill("2026-03-01");
  await expect(page.getByRole("table", { name: "Messages in time order" }).locator("[data-ref]")).toHaveCount(
    EXPECTED.scopes.day_one.events.length,
  );
  await expect(undated.locator("[data-ref]")).toHaveCount(2);
  await expect(page).toHaveURL(/from=2026-03-01&to=2026-03-01/);
  await page.getByRole("button", { name: "Clear dates" }).click();
  await page.getByRole("checkbox", { name: "All accounts" }).uncheck();
  await page.getByRole("group", { name: "Accounts" }).getByRole("checkbox", { name: "quay-watch in E2" }).check();
  await expect(rows(page)).toHaveCount(3);
  await page.getByRole("checkbox", { name: "All accounts" }).check();
  await expect(rows(page)).toHaveCount(EXPECTED.order.length);

  // Stale snapshot: another exhibit is added outside this page; the next read is refused (409).
  const other = await context.request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
    multipart: {
      file: {
        name: "other-case-telegram.json",
        mimeType: "application/json",
        buffer: readFileSync(join(FIX, "other-case-telegram.json")),
      },
    },
  });
  expect(other.status()).toBe(201);
  await page.getByRole("checkbox", { name: "All exhibits" }).uncheck();
  await page.getByRole("group", { name: "Exhibits" }).getByRole("checkbox", { name: /^E1 / }).check();
  const stale = page.locator('[data-state="stale"]');
  await expect(stale).toContainText("The exhibits changed since this list was read.");
  await expect(rows(page)).toHaveCount(0);
  await stale.getByRole("button", { name: "Read the current exhibits" }).click();
  await expect(page.getByRole("group", { name: "Exhibits" }).getByRole("checkbox", { name: /^E3 / })).toBeVisible();
  await page.getByRole("checkbox", { name: "All exhibits" }).check();
  await expect(rows(page).first()).toBeVisible();

  // Partial: E1's kept bytes no longer match the case; the rest is still listed.
  writeFileSync(join(LIVE_API_DIR, "cases", caseId, "files", "E1.bin"), "[]");
  await page.reload();
  const partial = page.locator('[data-state="partial"]');
  await expect(partial).toContainText("E1 changed on disk since it was added", { timeout: 30_000 });
  await expect(page.locator('[data-ref^="E1:"]')).toHaveCount(0);
  await expect(page.locator('[data-ref^="E2:"]')).toHaveCount(8);

  // The case history names the evidence views.
  await page.goto(`/workspace?case=${caseId}`);
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByRole("button", { name: "Case history" }).click();
  await expect(
    page.getByRole("region", { name: "Case history" }).getByText("Opened one message from the evidence list in E2, row 1"),
  ).toBeVisible();
});
