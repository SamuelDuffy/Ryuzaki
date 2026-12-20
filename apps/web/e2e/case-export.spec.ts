// Phase 01 step 5: "Export selected" in the Case View's Evidence tab, against the REAL API
// (scripts/e2e_live_api.py) on the synthetic Harbour Dispatch exhibit E1. Nothing is exported
// until ticked; the file is the API's canonical JSON byte for byte, holds no message text or
// labels, and the export is in the case history with the same document hash.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { LIVE_API } from "./liveApi";

const FIX = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only", "harbour_dispatch");
const E1 = "E1-dispatch-discord.json";

test.describe.configure({ timeout: 120_000 });

test("case export: tick results, download canonical JSON without text, recorded in history", async ({
  page,
  context,
}) => {
  const made = await context.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour Dispatch (synthetic)" } });
  const caseId: string = (await made.json()).case_id;
  const added = await context.request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
    multipart: { file: { name: E1, mimeType: "application/json", buffer: readFileSync(join(FIX, E1)) } },
  });
  expect(added.status()).toBe(201);

  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator("[data-ref]")).toHaveCount(5, { timeout: 30_000 });
  await page.locator('[data-ref="E1:1"]').click();

  const toggle = page.getByRole("button", { name: "Export selected" });
  const box = page.getByRole("group", { name: "Export" });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await box.getByLabel("Coverage of this selection").focus();
  await page.keyboard.press("Escape"); // closes, focus back on the toggle
  await expect(box).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await toggle.click();
  const download = box.getByRole("button", { name: "Download" });
  await expect(download).toBeDisabled(); // nothing is exported until it is ticked
  await box.getByLabel("Coverage of this selection").check();
  await box.getByLabel("The open message, E1 row 1").check();

  const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
  const text = readFileSync((await file.path())!, "utf8");
  const out = JSON.parse(text) as {
    document_sha256: string;
    document: { contains_message_text: boolean; items: { kind: string; status: string }[] };
  };
  expect(file.suggestedFilename()).toBe(`ryuzaki-export-${caseId.slice(0, 8)}-${out.document_sha256.slice(0, 12)}.json`);
  expect(text).not.toContain("\n"); // canonical: compact, as the API wrote it
  expect(out.document.contains_message_text).toBe(false);
  expect(out.document.items.map((i) => [i.kind, i.status])).toEqual([
    ["coverage", "available"],
    ["message", "available"],
  ]);
  const e1 = JSON.parse(readFileSync(join(FIX, E1), "utf8")) as { messages: { content: string; author: { name: string } }[] };
  for (const m of e1.messages) {
    if (m.content.length > 20) expect(text).not.toContain(m.content);
    expect(text).not.toContain(`"${m.author.name}"`);
  }

  await expect(page.getByRole("status").filter({ hasText: "Exported" })).toContainText(`document ${out.document_sha256.slice(0, 12)}`);
  await expect(box).toHaveCount(0);
  const history = await (await context.request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const exports = (history.events as Record<string, unknown>[]).filter((x) => x.event === "case_exported");
  expect(exports).toEqual([expect.objectContaining({ export_sha256: out.document_sha256, n_items: 2 })]);
});
