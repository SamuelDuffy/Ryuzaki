import { expect, test } from "@playwright/test";

// Case page map: one grid per pair of files (questioned file down the side, compared file across
// the top), one square per pair of accounts. Synthetic names only.
const CASE_ID = "fedcba9876543210fedcba9876543210";
const verdict = { kind: "irc", score: 0.9, status: "ok" };
const sp = (speaker: string) => ({ speaker, n_messages: 40, n_tokens: 400, register_check: verdict });
const file = (file_id: string, format: string, names: string[]) => ({
  file_id, filename: `${file_id.toLowerCase()}-export.json`, added_at: "2026-12-01T00:00:00Z", tags: [],
  preview: { format, parser_version: "t", sha256: "ab".repeat(32), n_bytes: 900, n_messages: 120, n_unparsed_lines: 0,
    excluded_reason_counts: {}, speakers: names.map(sp), register_check: verdict, warnings: [] },
});
const A = (file_id: string, account: string) => ({ file_id, account });
let n = 0;
const cmp = (q: ReturnType<typeof A>, known: ReturnType<typeof A>[], decision: string, llr: number) => ({
  job_id: `job-${n++}`, time: "2026-12-01T00:00:00Z", questioned: q, known, decision, log10_likelihood_ratio: llr,
});
const CASE = {
  case_id: CASE_ID, name: "Synthetic map", description: "", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  retention_days: 30, delete_after: "2026-12-31T00:00:00Z", n_files: 3, n_comparisons: 4, n_links: 0,
  choices: { known: null, questioned: null }, notes: "", notes_revision: 0, links: [],
  files: [file("E1", "discord", ["Cand A", "Cand B", "Spare"]), file("E2", "whatsapp", ["cand_a"]), file("E3", "telegram", ["Anon Q"])],
  comparisons: [
    cmp(A("E1", "Cand B"), [A("E1", "Cand A")], "INCONCLUSIVE", 0.2),
    cmp(A("E3", "Anon Q"), [A("E1", "Cand A"), A("E2", "cand_a")], "SUPPORTS", 2.6),
    cmp(A("E3", "Anon Q"), [A("E1", "Cand B")], "INCONSISTENT", -1.5),
    cmp(A("E3", "Anon Q"), [A("E1", "Cand B")], "INCONSISTENT", -1.5),
  ],
};

test("case map: a stack of grids, one per pair of files, Supports pairs open first", async ({ page }) => {
  await page.route("**/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = { [`/v1/cases/${CASE_ID}`]: CASE, "/v1/cases": { cases: [] } }[path] ?? {};
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.goto(`/case/${CASE_ID}#authorship`);
  const map = page.locator("section", { has: page.getByRole("heading", { name: "Comparison map", exact: true }) });
  const blocks = map.locator("details");
  const heads = blocks.locator("summary");
  // Pairs holding a Supports come first, and start open; the rest start closed with a tally.
  await expect(heads).toHaveCount(3);
  await expect(heads.nth(0)).toContainText(/E3 Telegram compared with E1 Discord/);
  await expect(heads.nth(0)).toContainText("1 Supports");
  await expect(heads.nth(0)).toContainText("1 Inconsistent");
  await expect(heads.nth(0)).toContainText("1 not compared");
  await expect(heads.nth(1)).toContainText(/E3 Telegram compared with E2 WhatsApp/);
  await expect(heads.nth(2)).toContainText(/E1 Discord compared with E1 Discord \(same file\)/);
  await expect(heads.nth(2)).toContainText("1 Inconclusive");
  await expect(heads.nth(2)).toContainText("1 not compared");
  await expect(blocks.nth(0)).toHaveAttribute("open", "");
  await expect(blocks.nth(1)).toHaveAttribute("open", "");
  await expect(blocks.nth(2)).not.toHaveAttribute("open", "");
  await expect(blocks.nth(2).getByRole("table")).toBeHidden();

  const tgDiscord = blocks.nth(0).getByRole("table");
  await expect(tgDiscord.getByRole("columnheader")).toHaveText(["Cand A", "Cand B", "Spare"]);
  const row = tgDiscord.locator("tbody tr").first();
  await expect(row.getByRole("cell").nth(0)).toContainText("Supports");
  await expect(row.getByRole("cell").nth(0)).toContainText("pooled with cand_a (E2)");
  await expect(row.getByRole("cell").nth(1)).toContainText("run 2×");
  await expect(row.getByRole("cell").nth(2)).toHaveText("–");
  await expect(blocks.nth(1).locator("tbody tr").first().getByRole("cell").first()).toContainText("pooled with Cand A (E1)");

  // Opening a closed grid, then closing everything, then opening everything.
  await heads.nth(2).click();
  const same = blocks.nth(2).locator("tbody tr").first();
  await expect(same.getByRole("cell").nth(0)).toContainText("Inconclusive");
  await expect(same.getByRole("cell").nth(1)).toHaveAttribute("aria-label", "same account");
  await map.getByRole("button", { name: "Close all" }).click();
  for (const i of [0, 1, 2]) await expect(blocks.nth(i)).not.toHaveAttribute("open", "");
  await map.getByRole("button", { name: "Open all" }).click();
  for (const i of [0, 1, 2]) await expect(blocks.nth(i)).toHaveAttribute("open", "");
});
