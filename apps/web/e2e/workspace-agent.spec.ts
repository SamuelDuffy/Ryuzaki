import { expect, test, type Page } from "@playwright/test";

// Agent panel (synthetic demo case, /v1/plan mocked): the assistant only proposes, the examiner
// approves, edits or rejects, and nothing is compared without a click on Compare.

type Seen = { path: string; body: string };

async function mockApi(page: Page, plan: { status: number; body: unknown }): Promise<Seen[]> {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    seen.push({ path, body: req.postData() ?? "" });
    if (path === "/v1/plan")
      return route.fulfill({ status: plan.status, contentType: "application/json", body: JSON.stringify(plan.body) });
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

const compareProposal = {
  status: 200,
  body: {
    proposed_tool: "compare_accounts",
    proposed_args: { files: ["harbor-crew.json"], account_a: "wrenfield", account_b: "k_osei" },
    requires_approval: true,
    note: "Review the plan, then submit it as a comparison.",
  },
};

async function ask(page: Page, text: string) {
  await page.goto("/mock/workspace");
  const box = page.getByLabel("Describe the question in your own words");
  await box.fill(text);
  await box.press("Enter"); // keyboard submit
}

test("agent panel: proposal shows sides and checks; keyboard Approve fills the question only", async ({ page }) => {
  const seen = await mockApi(page, compareProposal);
  await ask(page, "is k_osei the same writer as wrenfield? we know wrenfield");

  const result = page.getByTestId("agent-result");
  const heading = result.getByRole("heading", { name: "Proposed plan: check it before approving" });
  await expect(heading).toBeFocused();
  await expect(result).toContainText("Questioned writing");
  await expect(result).toContainText("k_osei");
  await expect(result).toContainText("in E1, harbor-crew.json, 412 messages");
  await expect(result).toContainText("Files the plan reads: harbor-crew.json.");
  await expect(result.getByText(/enough for the large-sample calibration/)).toBeVisible();

  // Only structure is sent: the request and file -> account names.
  const sent = JSON.parse(seen.find((r) => r.path === "/v1/plan")!.body);
  expect(Object.keys(sent).sort()).toEqual(["files", "request"]);
  expect(sent.files["harbor-crew.json"]).toContain("wrenfield");
  expect(sent.files["harbor-crew.json"]).toContain("ferrous");
  expect(sent.files["osei-sent.mbox"]).toEqual(["kofi.osei@example.org"]);
  expect(Object.keys(sent.files)).not.toContain("statement-draft.docx");

  // Keyboard: from the result heading, Tab through Reject, Edit to Approve.
  await page.keyboard.press("Tab");
  await expect(result.getByRole("button", { name: "Reject" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(result.getByRole("button", { name: "Edit" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(result.getByRole("button", { name: "Approve", exact: true })).toBeFocused();
  await page.keyboard.press("Enter");

  await expect(result.getByRole("heading", { name: "Plan approved" })).toBeFocused();
  const sentence = page.locator("section[aria-labelledby='q-title']");
  await expect(sentence).toContainText("k_osei");
  await expect(sentence).toContainText("wrenfield");
  await expect(page.getByText("Plan approved: k_osei questioned, wrenfield known. Press Compare when ready.")).toBeVisible();
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeEnabled();
  expect(seen.some((r) => r.path === "/v1/comparisons")).toBe(false);
});

test("agent panel: Edit adjusts the plan before applying, Reject clears it", async ({ page }) => {
  await mockApi(page, compareProposal);
  await ask(page, "compare k_osei and wrenfield");
  const result = page.getByTestId("agent-result");
  await result.getByRole("button", { name: "Edit" }).click();
  const q = page.getByLabel("Questioned writing", { exact: true });
  await expect(q).toBeFocused();
  await q.selectOption({ label: "kofi.osei@example.org, in E2 osei-sent.mbox (37 messages)" });
  // The gate check reruns on the edited plan.
  await expect(result.getByText(/Different kinds of writing/)).toBeVisible();
  await q.selectOption({ label: "pip, in E1 harbor-crew.json (8 messages)" });
  await expect(result.getByText("Questioned side: 8 messages; all 8 are used.")).toBeVisible();
  await result.getByRole("button", { name: "Approve edited plan" }).click();
  await expect(page.getByText("Plan approved: pip questioned, wrenfield known. Press Compare when ready.")).toBeVisible();

  await ask(page, "compare k_osei and wrenfield");
  await page.getByTestId("agent-result").getByRole("button", { name: "Reject" }).click();
  await expect(page.getByTestId("agent-result")).toHaveCount(0);
  await expect(page.getByLabel("Describe the question in your own words")).toBeFocused();
  await expect(page.getByLabel("Describe the question in your own words")).toHaveValue("");
  await expect(page.getByText("Choose both sides to compare.")).toBeVisible();
});

test("agent panel: scope-guard refusal is shown plainly with no Approve", async ({ page }) => {
  await mockApi(page, {
    status: 200,
    body: { proposed_tool: "refuse", proposed_args: { reason: "population_search" }, requires_approval: true, note: "This request is outside what the tool does." },
  });
  await ask(page, "who wrote this?");
  const result = page.getByTestId("agent-result");
  await expect(result.getByRole("heading", { name: "Request refused" })).toBeFocused();
  await expect(result).toContainText("doesn’t search a case for who wrote something");
  await expect(result.getByRole("button", { name: /Approve/ })).toHaveCount(0);
});

test("agent panel: local assistant off (503 agent_unavailable)", async ({ page }) => {
  await mockApi(page, {
    status: 503,
    body: { code: "agent_unavailable", message: "No local agent is configured (TEXTSTYLE_AGENT_URL).", request_id: "r-1" },
  });
  await ask(page, "is k_osei the same writer as wrenfield?");
  const result = page.getByTestId("agent-result");
  await expect(result.getByRole("heading", { name: "The local assistant is off" })).toBeFocused();
  await expect(result).toContainText("Choose the accounts yourself below");
  await expect(page.getByText("Choose both sides to compare.")).toBeVisible();
});
