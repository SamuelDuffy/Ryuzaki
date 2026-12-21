// XCASE: cross-case correlation against the REAL API (scripts/e2e_live_api.py). Three synthetic
// cases hold the Harbour Dispatch Discord export (E1). Case B also holds a second synthetic
// Discord export in which the first author's id posts again, and another account with the SAME
// display name but a different id. Case C holds the same file but is in another pool.
// The examiner: is refused before the case joins a pool; joins one in Overview; then "Seen in
// other cases" lists the identical file and account id in case B as matches, the same-name
// account as "not a match", never case C, and no message text. Both cases record the search.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, addExhibit, makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

type Msg = { id: string; timestamp: string; content: string; author: { id: string; name: string; isBot: boolean } };
const E1 = JSON.parse(readFileSync(join(FIX, "harbour_dispatch", "E1-dispatch-discord.json"), "utf8")) as { messages: Msg[] };
const FIRST = E1.messages[0]!;

/** A second synthetic Discord export: the first author again, and a same-named stranger. */
function secondExport(): Buffer {
  const author = FIRST.author;
  const rows = [
    { ...author },
    { ...author },
    { id: "user-someone-else", name: author.name, isBot: false },
  ];
  const messages = rows.map((a, k) => ({
    id: String(5000 + k),
    type: "Default",
    timestamp: `2026-03-02T08:0${k}:00+00:00`,
    content: `synthetic second channel line ${k}`,
    author: a,
  }));
  return Buffer.from(JSON.stringify({ guild: { id: "g2" }, channel: { id: "c2", type: "GuildTextChat" }, messages }));
}

async function joinPool(request: APIRequestContext, caseId: string, pool: string) {
  const r = await request.put(`${LIVE_API}/v1/cases/${caseId}/correlation-pool`, { data: { pool } });
  expect(r.status(), await r.text()).toBe(200);
}

async function history(request: APIRequestContext, caseId: string) {
  const r = await request.get(`${LIVE_API}/v1/cases/${caseId}/history`);
  return ((await r.json()).events as { event: string; peer_case_id?: string; query_id?: string }[]).filter((e) => e.event.startsWith("correlation_"));
}

test("a pool member sees identical identifiers in other pool cases, same-name accounts as not a match", async ({ page, request }) => {
  const pool = `harbour-ring-${Date.now()}`;
  const a = await makeCase(request, ["E1"], "Harbour north (synthetic)");
  const b = await makeCase(request, ["E1"], "Harbour south (synthetic)");
  const added = await request.post(`${LIVE_API}/v1/cases/${b}/files`, {
    multipart: { file: { name: "second-channel.json", mimeType: "application/json", buffer: secondExport() } },
  });
  expect(added.status(), await added.text()).toBe(201);
  const c = await makeCase(request, ["E1"], "Unrelated ferry case (synthetic)");
  await addExhibit(request, c, "other");
  await joinPool(request, b, pool);
  await joinPool(request, c, `${pool}-other`);

  // Before the case joins a pool nothing is searched.
  await page.goto(`/case/${a}`);
  await tab(page, "Evidence").click();
  await page.locator('[data-ref="E1:0"]').click();
  const detail = page.getByTestId("evidence-detail");
  await detail.getByRole("button", { name: "Look up in other cases" }).click();
  await expect(detail.getByTestId("seen-in-other-cases")).toContainText("not in a correlation pool");
  expect(await history(request, b)).toHaveLength(1); // B's own join only

  // Join the pool in Overview: the other member is listed, the case in another pool is not.
  await tab(page, "Other cases").click();
  const panel = page.getByTestId("correlation-pool");
  await panel.getByLabel("Pool name").fill(pool);
  await panel.getByRole("button", { name: "Join pool" }).click();
  const members = page.getByRole("table", { name: "Other cases in this pool" });
  await expect(members).toContainText("Harbour south (synthetic)");
  await expect(members).not.toContainText("Unrelated ferry case");
  await shot(page, "xcase-pool", panel);

  // "Seen in other cases" on the first message.
  await tab(page, "Evidence").click();
  await page.locator('[data-ref="E1:0"]').click();
  await detail.getByRole("button", { name: "Look up in other cases" }).click();
  const seen = detail.getByRole("table", { name: "Seen in other cases" });
  await expect(seen).toBeVisible();
  await expect(detail.getByTestId("xcase-summary")).toContainText("1 other case searched");
  const rows = seen.locator("tbody tr");
  // File match (E1 in B), account id matches (E1 and E2 in B), one same-name collision (E2).
  await expect(rows).toHaveCount(4);
  await expect(seen.locator('tr[data-relation="match"]')).toHaveCount(3);
  const collision = seen.locator('tr[data-relation="collision"]');
  await expect(collision).toHaveCount(1);
  await expect(collision).toContainText("Not a match: same display name, different account id");
  await expect(collision).toContainText("account id user-someone-else");
  await expect(seen).toContainText("Harbour south (synthetic)");
  await expect(seen).not.toContainText("Unrelated ferry case");
  await expect(seen.locator('tr[data-relation="match"]').filter({ hasText: "File SHA-256" })).toHaveCount(1);
  await expect(seen.locator('tr[data-relation="match"]').filter({ hasText: FIRST.author.id })).toHaveCount(2);
  await expect(detail.getByTestId("seen-in-other-cases")).toContainText("Not compared: phone numbers (no reader parses them from this item) and device ids");
  // Identifiers and refs only: no message text from either case.
  const text = await detail.getByTestId("seen-in-other-cases").innerText();
  for (const m of E1.messages) expect(text).not.toContain(m.content);
  expect(text).not.toContain("synthetic second channel line");
  await shot(page, "xcase-seen", detail.getByTestId("seen-in-other-cases"));

  // Audited in both cases, paired by one query id; the case in the other pool saw nothing.
  const asked = (await history(request, a)).filter((e) => e.event === "correlation_queried");
  const searched = (await history(request, b)).filter((e) => e.event === "correlation_searched");
  expect(asked).toHaveLength(1);
  expect(searched).toHaveLength(1);
  expect(searched[0]!.peer_case_id).toBe(a);
  expect(searched[0]!.query_id).toBe(asked[0]!.query_id);
  expect((await history(request, c)).filter((e) => e.event === "correlation_searched")).toHaveLength(0);

  // A hit opens the other case on its exhibit.
  await seen.locator('tr[data-relation="collision"] a').click();
  await expect(page).toHaveURL(new RegExp(`/case/${b}#evidence`));
  await expect(page.locator('[data-ref="E2:2"]')).toHaveAttribute("aria-selected", "true");
});
