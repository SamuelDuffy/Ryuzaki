// AI-GATE: Settings > Methods and validation > Investigator release gate, against the live API,
// which serves the committed artifacts/ tree. Every number on the page is checked against the
// committed report.json by the JSON path in its data-source; without a gate run the page says
// "Unavailable" and shows no number.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { LIVE_API } from "./liveApi";

const RUNS = join(__dirname, "..", "..", "..", "artifacts", "runs");
const CORS = { "Access-Control-Allow-Origin": `http://127.0.0.1:${process.env.E2E_PORT ?? 3107}` };

function committedRun(): { id: string; report: Record<string, unknown> } {
  const ids = readdirSync(RUNS)
    .filter((d) => d.startsWith("investigator_gate-all-") || d.startsWith("investigator_gate-test-"))
    .sort((a, b) => a.split("-").slice(2).join("-").localeCompare(b.split("-").slice(2).join("-")));
  const id = ids.at(-1);
  if (!id) throw new Error("no committed investigator gate run");
  return { id, report: JSON.parse(readFileSync(join(RUNS, id, "report.json"), "utf-8")) as Record<string, unknown> };
}

function at(obj: unknown, path: string): unknown {
  return path.split(".").reduce<unknown>((o, k) => (o as Record<string, unknown> | undefined)?.[k], obj);
}

test("the gate page shows the committed run, and every number traces to report.json", async ({ page }) => {
  const { id, report } = committedRun();
  await page.goto("/settings");
  await page.getByRole("link", { name: "Methods and validation" }).first().click();
  await page.getByRole("link", { name: "Investigator release gate" }).first().click();
  await expect(page).toHaveURL(/\/research\/investigator-gate$/);
  await expect(page.getByRole("heading", { name: /Investigator release gate/ })).toBeVisible();
  await expect(page.getByText("EXPERIMENTAL", { exact: true })).toBeVisible();
  await expect(page.getByTestId("gate-run")).toContainText(id);

  const decision = String(at(report, "release_gate.0.decision"));
  const label = { pass: "Met", fail: "Not met", insufficient: "Not met: insufficient evidence" }[decision];
  await expect(page.getByTestId("gate-decision-0")).toHaveText(label ?? decision);
  await expect(page.getByTestId("mode-screen")).toContainText("Not run");
  await expect(page.getByTestId("mode-typed_api")).toContainText("Run");

  const cells = page.locator(`[data-source^="artifacts/runs/${id}/report.json#"]`);
  const n = await cells.count();
  expect(n).toBeGreaterThan(50);
  for (let i = 0; i < n; i++) {
    const cell = cells.nth(i);
    const source = (await cell.getAttribute("data-source")) ?? "";
    const path = source.split("#")[1] ?? "";
    const want = at(report, path);
    const text = (await cell.innerText()).trim();
    if (path.endsWith(".decision")) continue; // checked above as a label
    if (want === null || want === undefined) {
      expect(text, path).toBe("unavailable");
    } else {
      expect(typeof want, path).toBe("number");
      expect(Math.abs(Number(text) - (want as number)), `${path}: ${text} vs ${String(want)}`).toBeLessThanOrEqual(0.0005);
    }
  }
  await expect(page.locator("#main")).toContainText(`artifacts/runs/${id}/report.json`);
});

test("without a committed gate run the page says unavailable and shows no number", async ({ page }) => {
  await page.route(`${LIVE_API}/v1/research/runs`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", headers: CORS, body: JSON.stringify({ root: "artifacts/runs", runs: [] }) }),
  );
  await page.goto("/research/investigator-gate");
  await expect(page.getByTestId("gate-unavailable")).toContainText("Unavailable");
  await expect(page.locator("[data-source]")).toHaveCount(0);
});

test("a gate run whose report cannot be read is unavailable", async ({ page }) => {
  const { id } = committedRun();
  await page.route(`${LIVE_API}/v1/research/runs/${id}/report.json`, (route) =>
    route.fulfill({ status: 404, contentType: "application/json", headers: CORS, body: "{}" }),
  );
  await page.goto("/research/investigator-gate");
  await expect(page.getByTestId("gate-unavailable")).toContainText("Unavailable");
  await expect(page.locator("[data-source]")).toHaveCount(0);
});
