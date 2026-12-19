import { mkdirSync, writeFileSync } from "node:fs";
import type { Locator, Page } from "@playwright/test";
import { expect, revealLibrary } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * #126: representative before/after screenshots of the real bundle for the multi-GPU choice
 * (Setup environment step, review, the default Policy in the library). Only runs with
 * `ISSUE126_SHOTS=<folder>`; otherwise skipped. Synthetic setup world with two synthetic GPUs of
 * the same name (tools/ui2/synthetic_setup.py `two-gpus`; a base without that trigger shows its
 * single-GPU screens). Headless Chromium, NOT a WebView2 or real-GPU acceptance. Images go to
 * frontend/issue126-shots/<folder>/ (git-ignored) and are published on a separate review branch.
 */
const folder = process.env.ISSUE126_SHOTS ?? "";
test.skip(folder === "", "ISSUE126_SHOTS is not set");
test.use({ setupE2e: true });
const dir = `issue126-shots/${folder}`;
const trigger = (root: string, name: string) => writeFileSync(`${root}/setup/${name}`, "x");

const masks = (page: Page): Locator[] =>
  [page.getByText(/\b(pre|pol)_[0-9a-f]{8,}/)].map((l) => l.filter({ visible: true }));

async function capture(page: Page, name: string, fullPage = true): Promise<void> {
  mkdirSync(dir, { recursive: true });
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/${name}.png`, animations: "disabled", fullPage, mask: masks(page) });
}

test("Setup with two CUDA GPUs: choice, review, default Policy", async ({ app, backend }) => {
  trigger(backend.root, "profile-cuda");
  trigger(backend.root, "two-gpus");
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-page").or(app.getByTestId("fsetup"))).toBeVisible();
  if (await app.getByTestId("setup-page").isVisible()) await app.getByTestId("env-setup").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
  await capture(app, "01-environment-detected");
  const picker = app.getByTestId("fsetup-cuda-device-1");
  if ((await picker.count()) > 0) {
    await picker.getByRole("radio").check();
    await capture(app, "02-environment-gpu-chosen");
  }
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await expect(app.getByTestId("fsetup-review")).toBeVisible();
  await capture(app, "03-review");
  await app.getByTestId("fsetup-start").click();
  const paused = app.getByTestId("fsetup-queue-paused");
  const moving = app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])');
  await expect(paused.or(moving)).toBeVisible();
  if (await paused.isVisible()) await app.getByTestId("fsetup-queue-resume").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "succeeded", { timeout: 20_000 });
  await app.getByTestId("nav-transcribe").click();
  await revealLibrary(app);
  await expect(app.getByTestId("v1-settings")).toHaveAttribute("data-lists", "done/done");
  // The library scrolls inside the shell: bring the Policy (and its GPU, if any) into view.
  const gpu = app.getByTestId("v1-policy-gpu");
  await ((await gpu.count()) > 0 ? gpu : app.getByTestId("v1-policy-select")).scrollIntoViewIfNeeded();
  await capture(app, "04-library-policy", false);
});

test("#127: a stopped verification leads to a new GPU choice; an existing Policy gets a new GPU Policy on request", async ({ app, backend }) => {
  test.setTimeout(90_000);
  trigger(backend.root, "two-gpus");
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-page").or(app.getByTestId("fsetup"))).toBeVisible();
  if (await app.getByTestId("setup-page").isVisible()) await app.getByTestId("env-setup").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  const paused = app.getByTestId("fsetup-queue-paused");
  const moving = app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])');
  await expect(paused.or(moving)).toBeVisible();
  if (await paused.isVisible()) await app.getByTestId("fsetup-queue-resume").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "failed", { timeout: 20_000 });
  await capture(app, "05-gpu-selection-stopped");
  await app.getByTestId("fsetup-gpu-reselect").click();
  await expect(app.getByTestId("fsetup-cuda-device")).toBeVisible();
  await capture(app, "06-reselect-environment");
  await app.getByTestId("fsetup-cuda-device-1").getByRole("radio").check();
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "succeeded", { timeout: 20_000 });
  await app.getByTestId("wizard-done").click();
  // A second Setup on the other GPU: the existing Policy is kept; a new one is offered.
  await app.getByTestId("nav-setup").click();
  if (await app.getByTestId("setup-page").isVisible()) await app.getByTestId("env-setup").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
  if (await app.getByTestId("fsetup-detect").isVisible()) await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
  await app.getByTestId("fsetup-cuda-device-0").getByRole("radio").check();
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "succeeded", { timeout: 20_000 });
  await expect(app.getByTestId("fsetup-gpu-policy-create")).toBeVisible();
  await capture(app, "07-done-offer-gpu-policy");
  await app.getByTestId("fsetup-gpu-policy-create").click();
  await expect(app.getByTestId("fsetup-gpu-policy-created")).toBeVisible();
  await capture(app, "08-done-gpu-policy-created");
});
