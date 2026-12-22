// M1: a representative export carried through intake, the import check and the manifest, against
// a REAL API this spec owns (startOwnApi, so it can be restarted over the same cases). The files are
// the synthetic whatsapp_import fixture: a six-week WhatsApp group export, a voice note no reader
// covers and a second export that is not UTF-8. Every expected count, line, byte range and digest
// comes from the fixture's expected.json (written by its generator, not by a parser).
//
// Import, reconcile, jump from a message to its original lines, reopen the case (API restarted,
// browser reloaded from the cases list) and repeat the same jump: same lines, bytes and digest.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { API_PORT, LIVE_API, startOwnApi } from "./liveApi";
import { FIX, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 240_000 });

const DIR = join(FIX, "whatsapp_import");
type Oracle = {
  files: Record<string, { sha256: string; size: number; outcome: string }>;
  chat: {
    n_source_lines: number;
    n_messages: number;
    system_notice_lines: number[];
    unrecognised_lines: number[];
    damaged_header_lines: number[];
    unreadable_timestamp: { row_index: number; line: number }[];
    jump_target: { row_index: number; line_start: number; line_end: number; byte_start: number; byte_end: number; sha256: string };
  };
};
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as Oracle;
const CHAT = "WhatsApp Chat with Harbour Night Shift.txt";
const VOICE = "PTT-20261121-WA0007.opus";
const LATIN = "WhatsApp Chat with Dock Office.txt";
const T = EXP.chat.jump_target;
const STORED = readFileSync(join(DIR, CHAT)).subarray(T.byte_start, T.byte_end).toString("utf8").split("\n");

async function expectJump(page: Page) {
  const src = page.getByTestId("import-source");
  await expect(src.getByTestId("source-lines")).toHaveText(`${T.line_start}–${T.line_end}`, { timeout: 30_000 });
  await expect(src.getByTestId("source-bytes")).toHaveText(`[${T.byte_start}, ${T.byte_end})`);
  await expect(src.getByTestId("source-sha")).toHaveText(T.sha256);
  const cited = src.locator('tr[data-in-span="true"] td');
  await expect(cited).toHaveText(STORED);
  await expect(src.locator('tr[data-in-span="false"]')).toHaveCount(4);
}

async function jumpFromEvidence(page: Page, caseId: string, rev: string) {
  await page.goto(`/case/${caseId}#evidence?m=E1.${rev}.${T.row_index}`);
  const go = page.getByTestId("inspector-identity").getByRole("link", { name: "Original lines" });
  await expect(go).toBeVisible({ timeout: 30_000 });
  await go.click();
  await expect(page).toHaveURL(/#imports\?/);
  await expectJump(page);
}

test("import check: import, reconcile, jump to the original, reopen, same jump", async ({ page, request }) => {
  const api = await startOwnApi(API_PORT + 45);
  try {
    await api.forward(page);
    const made = await request.post(`${api.url}/v1/cases`, { data: { name: "Night shift import (synthetic)" } });
    const caseId: string = (await made.json()).case_id;

    // 1. Import through the intake queue (RP02): the chat and the voice note become E1 and E2,
    //    the non-UTF-8 export stays in the queue with its reason.
    await page.goto(`/case/${caseId}#evidence`);
    await page.getByLabel("Add an exhibit").setInputFiles([CHAT, VOICE, LATIN].map((n) => join(DIR, n)));
    const queue = page.getByTestId("intake-queue");
    const state = (n: number) => queue.locator(`tr[data-item="I${n}"]`).locator("th, td").nth(3);
    await expect(state(1)).toHaveText("added as E1", { timeout: 60_000 });
    await expect(state(2)).toHaveText("added as E2", { timeout: 30_000 });
    await expect(state(3)).toHaveText("failed: not UTF-8", { timeout: 30_000 });

    // 2. Reconcile (Evidence > Import check).
    await page.goto(`/case/${caseId}#imports`);
    const table = page.getByTestId("import-exhibits");
    const e1 = table.locator('tr[data-exhibit="E1"]');
    await expect(e1).toHaveAttribute("data-status", "reconciled", { timeout: 60_000 });
    const cells = e1.locator("th, td");
    const num = (v: number) => v.toLocaleString("en-GB");
    await expect(cells.nth(3)).toHaveText(num(EXP.chat.n_source_lines));
    await expect(cells.nth(4)).toHaveText(num(EXP.chat.n_messages));
    await expect(cells.nth(5)).toHaveText(num(EXP.chat.system_notice_lines.length));
    await expect(cells.nth(6)).toHaveText(num(EXP.chat.unrecognised_lines.length));
    await expect(cells.nth(7)).toHaveText(num(EXP.chat.damaged_header_lines.length + EXP.chat.unreadable_timestamp.length));
    const checks = page.getByTestId("import-checks");
    await expect(checks.locator('tr[data-ok="true"]')).toHaveCount(3);
    // The manifest counts the same messages (the third check states both numbers).
    const manifest = await (await request.get(`${api.url}/v1/cases/${caseId}/manifest`)).json();
    const m1 = manifest.exhibits.find((x: { source: { file_id: string } }) => x.source.file_id === "E1");
    expect(m1.n_artifacts).toBe(EXP.chat.n_messages);
    expect(m1.source.file_sha256).toBe(EXP.files[CHAT]!.sha256);
    await expect(checks.locator("tr").nth(3)).toContainText(`The manifest counts ${num(EXP.chat.n_messages)} messages`);
    // Malformed and unknown lines stay listed with their reason.
    const issues = page.getByTestId("import-issues");
    await expect(issues.locator(`tr[data-line="${EXP.chat.unrecognised_lines[0]}"]`)).toContainText("before the first one");
    await expect(issues.locator(`tr[data-line="${EXP.chat.damaged_header_lines[0]}"]`)).toContainText("joined to the previous message");
    await expect(issues.locator(`tr[data-line="${EXP.chat.unreadable_timestamp[0]!.line}"]`)).toContainText("does not exist");
    // Unsupported and malformed files stay visible with their reason.
    await expect(table.locator('tr[data-exhibit="E2"]')).toHaveAttribute("data-status", "unsupported");
    await expect(page.getByTestId("import-intake").locator('tr[data-code="not_utf8"]')).toContainText(LATIN);
    await expect(page.getByTestId("import-intake").locator('tr[data-code="not_utf8"]')).toContainText("not UTF-8");
    await shot(page, "m1-import-check", page.locator("main"));
    await table.locator('tr[data-exhibit="E2"]').click();
    await expect(page.getByTestId("import-detail")).toContainText("No reader for this file type");
    // A listed line opens as stored.
    await table.locator('tr[data-exhibit="E1"]').click();
    await issues.locator(`tr[data-line="${EXP.chat.damaged_header_lines[0]}"]`).getByRole("button").click();
    await expect(page.getByTestId("import-source").locator('tr[data-in-span="true"]')).toHaveAttribute("data-kind", "continuation", { timeout: 30_000 });

    // 3. Jump from the message in Evidence to its original lines.
    const check = await (await request.get(`${api.url}/v1/cases/${caseId}/import-check`)).json();
    const rev: string = check.exhibits[0].parse_revision;
    await jumpFromEvidence(page, caseId, rev);
    const url = page.url();
    await shot(page, "m1-import-source", page.locator("main"));

    // 4. Reopen: restart the API over the same cases, open the case from the cases list, and
    //    repeat the same jump, then the saved address.
    await api.restart();
    await page.goto("/");
    await page.getByRole("link", { name: "Night shift import (synthetic)" }).first().click();
    await expect(page).toHaveURL(new RegExp(`/case/${caseId}`));
    await jumpFromEvidence(page, caseId, rev);
    expect(page.url()).toBe(url);
    await page.goto(url);
    await expectJump(page);

    // Every opening was recorded, and the history carries no file name or text.
    const history = JSON.stringify(await (await request.get(`${api.url}/v1/cases/${caseId}/history`)).json());
    expect(history).toContain("content_viewed");
    expect(history).not.toContain("Harbour Night Shift");
    expect(history).not.toContain("café");
    expect(decodeURIComponent(page.url())).not.toMatch(/Harbour|WhatsApp/);
  } finally {
    api.kill();
  }
});

void LIVE_API;
