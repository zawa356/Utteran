import { mkdirSync, readFileSync } from "node:fs";
import type { APIRequestContext, Locator, Page } from "@playwright/test";
import { choose, expect, fillOutput, revealLibrary, SESSION, pathInput } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * #100 UX-034: representative before/after screenshots of the real product bundle for a visual
 * review (Normal simplification; Expert/Setup only as a check). Only runs with
 * `UX034_SHOTS=<folder>` (e.g. `before`, `after`); otherwise every test is skipped.
 * Synthetic store, inputs and runner only (tools/ui2/serve_next_ui.py --v1). Headless Chromium,
 * NOT a WebView2 acceptance. Images go to frontend/ux034-shots/<folder>/ (git-ignored); the
 * representative PNGs are published on a separate review branch, never in a product PR.
 * Server-made job ids are masked wherever they would be on screen.
 */
const folder = process.env.UX034_SHOTS ?? "";
test.skip(folder === "", "UX034_SHOTS is not set");
const dir = `ux034-shots/${folder}`;

/** Ids the server generates (job ids, revisions in titles) are masked, not shown. */
const masks = (page: Page): Locator[] => [
  page.locator("[data-testid='v1-recent-item'] .v-list-item-title:not(:has([data-testid='v1-recent-name']))"),
  page.getByTestId("v1-job-id"),
  page.getByTestId("v1-cancel-target"),
  // Settings › presets prints the Preset/Policy ids (pre_…/pol_…).
  page.getByTestId("preset-library").getByText(/\b(pre|pol)_[0-9a-f]{8,}/),
].map((locator) => locator.filter({ visible: true }));

async function capture(page: Page, name: string, full = false): Promise<void> {
  mkdirSync(dir, { recursive: true });
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/${name}.png`, animations: "disabled", mask: masks(page) });
  if (!full) return;
  // The v1 shell scrolls inside `.p-content`: expand it for a full-length image (CSSOM, not a <style>: CSP).
  await page.evaluate(() => {
    const content = document.querySelector<HTMLElement>(".p-content:not(.p-content--fill)");
    if (!content) return;
    content.style.overflow = "visible";
    (content.closest(".p-main") as HTMLElement | null)?.style.setProperty("height", "auto");
  });
  await page.screenshot({ path: `${dir}/${name}-full.png`, animations: "disabled", fullPage: true, mask: masks(page) });
  await page.evaluate(() => {
    document.querySelector<HTMLElement>(".p-content")?.style.removeProperty("overflow");
    document.querySelector<HTMLElement>(".p-main")?.style.removeProperty("height");
  });
}

async function seed(request: APIRequestContext, url: string): Promise<void> {
  const auth = { Cookie: `utteran_gui_session=${SESSION}`, Origin: url };
  const settings = JSON.parse(readFileSync(new URL("../src/domain/v1/presetTemplate.json", import.meta.url), "utf8"));
  const post = async (endpoint: string, data: object) => {
    const response = await request.post(`/api/v1/${endpoint}`, { headers: { ...auth, "Idempotency-Key": `ux034-capture-${endpoint}` }, data });
    expect(response.status()).toBe(201);
  };
  await post("presets", { schema_version: 1, name: "Synthetic review", settings });
  await post("execution-policies", {
    schema_version: 1, name: "Synthetic CPU", mode: "auto", fixed_candidate_id: null,
    allowed_profile_ids: ["cpu"], objective: "balanced", max_memory_bytes: null,
    fallback: "none", execution_deadline_seconds: null,
  });
}

/** Leaves the Preset/Policy area the way a person would after choosing (closed). */
async function closeLibrary(page: Page): Promise<void> {
  const close = page.getByTestId("normal-library-close");
  if (await close.isVisible()) await close.click();
  const details = page.getByTestId("normal-details-toggle");
  if ((await details.getAttribute("aria-expanded")) === "true") await details.click();
}

async function prepare(page: Page, root: string): Promise<void> {
  await revealLibrary(page);
  await expect(page.getByTestId("v1-settings")).toHaveAttribute("data-lists", "done/done");
  await choose(page, "v1-preset-select", /Synthetic review/);
  await choose(page, "v1-policy-select", /Synthetic CPU/);
  await fillOutput(page, `${root}/out`);
  await (await pathInput(page)).fill(`${root}/in/meeting.wav`);
  await page.getByTestId("tx-input-add-typed").click();
  await closeLibrary(page);
}

test("Normal: missing settings, ready, details, finished, recent, narrow", async ({ app, backend, request }) => {
  // No Preset/Policy saved yet: the concrete "cannot start" state and its way out.
  await expect(app.getByTestId("normal-settings")).toBeVisible();
  await capture(app, "normal-01-missing-settings", true);
  await seed(request, backend.url);
  await app.reload();
  await prepare(app, backend.root);
  await capture(app, "normal-02-ready", true);
  await app.getByTestId("normal-details-toggle").click();
  await capture(app, "normal-03-details", true);
  await app.getByTestId("normal-details-toggle").click();
  await app.getByTestId("v1-start").click();
  await expect(app.getByTestId("v1-status-card")).toBeVisible();
  await capture(app, "normal-04-accepted");
  const resume = app.getByTestId("v1-queue-resume");
  if (await resume.isVisible()) await resume.click();
  await expect(app.getByTestId("v1-job-artifacts").first()).toBeVisible({ timeout: 20_000 });
  await capture(app, "normal-05-finished", true);
  const records = app.getByTestId("v1-records-toggle");
  if ((await records.getAttribute("aria-expanded")) !== "true") await records.click();
  await app.getByTestId("v1-recent-reload").click();
  await expect(app.getByTestId("v1-recent-item").first()).toBeVisible();
  await capture(app, "normal-06-recent", true);
  await app.setViewportSize({ width: 640, height: 900 });
  await capture(app, "normal-07-narrow-640", true);
  await app.setViewportSize({ width: 1280, height: 820 });
  // The recent list in Normal names the file; only Expert/details show ids (masked above).
  // Where Preset/Policy management lives (Expert settings › presets).
  await app.getByTestId("mode-expert").click();
  await app.getByTestId("nav-settings").click();
  const presets = app.getByTestId("settings-cat-presets");
  if (await presets.count()) await presets.click();
  await capture(app, "expert-settings-presets");
});

test("Normal: English dark ready", async ({ app, backend, request }) => {
  await seed(request, backend.url);
  const patch = await request.patch("/api/settings", { headers: { "x-utteran-session": SESSION }, data: { language: "en", theme: "dark" } });
  expect(patch.status()).toBe(200);
  await app.reload();
  await prepare(app, backend.root);
  await capture(app, "normal-08-ready-en-dark");
});

test("Normal: path entry on request", async ({ app, backend, request }) => {
  await seed(request, backend.url);
  await app.reload();
  await prepare(app, backend.root);
  await app.getByTestId("tx-input-path-toggle").click();
  await app.getByTestId("tx-input-path").locator("input").fill("relative.wav");
  await capture(app, "normal-09-path-entry");
});

test("Expert: standard and narrow", async ({ app, backend, request }) => {
  await seed(request, backend.url);
  await app.reload();
  await prepare(app, backend.root);
  await app.getByTestId("mode-expert").click();
  for (const name of ["other.wav", "third.wav"]) {
    await (await pathInput(app)).fill(`${backend.root}/in/${name}`);
    await app.getByTestId("tx-input-add-typed").click();
  }
  await capture(app, "expert-01-1280");
  await app.setViewportSize({ width: 640, height: 760 });
  await capture(app, "expert-02-640");
});

test.describe("Setup", () => {
  test.use({ setupE2e: true, keepFirstRun: true });

  test("Setup: welcome, environment, features, review", async ({ app }) => {
    await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "welcome");
    await capture(app, "setup-01-welcome");
    await app.getByTestId("fsetup-next").click();
    await app.getByTestId("fsetup-detect").click();
    await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
    await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
    await capture(app, "setup-02-environment");
    await app.getByTestId("fsetup-next").click();
    await capture(app, "setup-03-features", true);
    await app.getByTestId("fsetup-plan").click();
    await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "review");
    await capture(app, "setup-04-review", true);
  });
});
