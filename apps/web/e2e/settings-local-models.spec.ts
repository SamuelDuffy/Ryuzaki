// AI-RT: Settings > Models and tools > Local language models, against the REAL API
// (scripts/e2e_live_api.py, offline, no model runtime configured), then with the status route
// answered as the API does when a pinned runtime is ready or answers with other weights.
// No model runs anywhere: the API's own tests drive the deterministic fake runtime.
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";

const SHOTS = process.env.AI_RT_SHOTS_DIR;

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/AI-RT-${name}.png`, fullPage: true });
}

test("the registered model shows its pin, hashes, evaluation status and how to turn it on", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/settings/models");
  const panel = page.getByTestId("local-models");
  await expect(panel.getByRole("heading", { name: "Local language models" })).toBeVisible();
  await expect(page.getByTestId("local-runtime")).toContainText("No runtime configured.", { timeout: 30_000 });
  await expect(page.getByTestId("local-runtime")).toContainText("Deployment: workstation");
  const table = panel.getByRole("table", { name: "Registered local language models" });
  const row = table.locator("tbody tr", { hasText: "ggml-org/Qwen3.5-4B-GGUF" });
  await expect(row).toContainText("8d43d974efc4");
  await expect(row).toContainText("Unevaluated");
  await expect(row).toContainText("Not installed");
  await expect(row).toContainText("Not selected");
  await panel.getByText("ggml-org/Qwen3.5-4B-GGUF: pin, files and how to turn it on").click();
  await expect(panel).toContainText("8d43d974efc48399cb58957ad49c8b26bf5a109c");
  await expect(panel).toContainText("217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14");
  await expect(panel).toContainText("scripts/models.py fetch ggml-org/Qwen3.5-4B-GGUF");
  await expect(panel).toContainText("RYUZAKI_MODEL_REVISION=8d43d974efc48399cb58957ad49c8b26bf5a109c");
  await expect(panel).toContainText("never prompt or response text");
  // No horizontal scroll at 1280px.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await shot(page, "unconfigured");
});

test("a ready pinned runtime is available; other weights are refused", async ({ page }) => {
  const live = await (await fetch(`${LIVE_API}/v1/settings/models`)).json();
  const model = live.models[0];
  const ready = {
    ...live,
    runtime: { ...live.runtime, configured: true, endpoint_loopback: true, kind: "llama_cpp", version: "b9999", healthy: true, deployment: "agency_server", prompt_cache_shared: false },
    models: [{ ...model, install_state: "installed", selected: true, availability: "available", availability_detail: "The runtime serves exactly the pinned weights." }],
  };
  let body = ready;
  await page.route(`${LIVE_API}/v1/settings/models`, (route) => route.fulfill({ json: body }));
  await page.goto("/settings/models");
  const runtime = page.getByTestId("local-runtime");
  await expect(runtime).toContainText("llama.cpp b9999, ready.", { timeout: 30_000 });
  await expect(runtime).toContainText("agency server (shared; no prompt cache is reused");
  const row = page.getByRole("table", { name: "Registered local language models" }).locator("tbody tr").first();
  await expect(row).toContainText("Installed, hash-verified");
  await expect(row).toContainText("Available");
  await shot(page, "available");

  body = { ...ready, models: [{ ...ready.models[0], availability: "pin_mismatch", availability_detail: "llama.cpp has not loaded the installed weights of the pin." }] };
  await page.reload();
  await expect(row).toContainText("Refused: pin mismatch", { timeout: 30_000 });
  await expect(row).toContainText("has not loaded the installed weights");
});
