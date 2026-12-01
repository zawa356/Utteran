import type { Page } from "@playwright/test";
import { expect, SESSION } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * #96 UX-013: the first-run setup shell against the real FastAPI app (`--next-ui-v1` with
 * `--setup-e2e`): a fresh data root (no Preset, no Policy) opens the setup wizard as the whole
 * window. Real B5/B8 store, planner, executor and readiness; synthetic children and probes
 * (tools/ui2/synthetic_setup.py). Headless Chromium — NOT a WebView2 or real-hardware acceptance.
 */
test.use({ keepFirstRun: true, setupE2e: true });

const AUTH = { Cookie: `utteran_gui_session=${SESSION}` };

async function firstRunShell(app: Page): Promise<void> {
  const shell = app.locator('[data-first-run="wizard"]');
  await expect(shell).toBeVisible();
  await expect(shell.getByTestId("fsetup")).toHaveAttribute("data-entry", "first_run");
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "welcome");
  // No page navigation, no Normal/Expert switch, menu = Tools and Help only.
  await expect(app.getByTestId("top-nav")).toHaveCount(0);
  await expect(app.getByTestId("sidebar")).toHaveCount(0);
  await expect(app.getByTestId("mode-toggle")).toHaveCount(0);
  await expect(app.getByTestId("menu-tools")).toBeVisible();
  await expect(app.getByTestId("menu-help")).toBeVisible();
  await expect(app.getByTestId("menu-file")).toHaveCount(0);
  await expect(app.getByTestId("menu-view")).toHaveCount(0);
}

test("FRS-01 a fresh data root opens the setup as the whole window; Later leads to the normal shell", async ({ app }) => {
  await firstRunShell(app);
  // UX-001/003: the method is a radio group with one short line per option.
  await expect(app.getByTestId("fsetup-mode-standard").locator("input")).toBeChecked();
  await expect(app.getByTestId("fsetup-choice")).toContainText("このPCに合う構成を使います。");
  await app.getByRole("radio", { name: /^カスタム/ }).check();
  await expect(app.getByTestId("fsetup-mode-custom").locator("input")).toBeChecked();
  // "Later" works on every step before the run.
  await app.getByTestId("fsetup-next").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
  await app.getByTestId("wizard-close").click();
  await expect(app.locator('[data-first-run="normal"]')).toBeVisible();
  await expect(app.getByTestId("content")).toHaveAttribute("data-section", "transcribe");
  await expect(app.getByTestId("mode-toggle")).toBeVisible();
  // The Setup page shows the overview (not set up yet) and opens the wizard on request.
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-config-none")).toBeVisible();
  await app.getByTestId("env-setup").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-entry", "add");
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
  await app.getByTestId("wizard-close").click();
  await expect(app.getByTestId("setup-page")).toBeVisible();
});

test("FRS-02 plan → review → explicit Start → run → Done → transcription; a restart opens the normal shell", async ({ app, request }) => {
  await firstRunShell(app);
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await app.getByTestId("fsetup-next").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "features");
  // UX-009: the speaker count is a processing setting, not part of the setup.
  await app.getByTestId("fsetup-diarization").locator("input").check();
  await expect(app.getByTestId("gsetup-speaker-count")).toHaveCount(0);
  // UX-012: skipping the token turns diarization off for this setup; the ASR setup continues.
  await expect(app.getByTestId("fsetup-token-state")).toContainText("未登録");
  await expect(app.getByTestId("fsetup-agreement")).toBeVisible();
  await app.getByTestId("fsetup-token-skip").click();
  await expect(app.getByTestId("fsetup-diarization").locator("input")).not.toBeChecked();
  await app.getByTestId("fsetup-plan").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "review");
  await expect(app.getByTestId("wizard-close")).toBeVisible();
  // Nothing ran before the explicit start.
  const before = await request.get("/api/v1/setup-operations", { headers: AUTH });
  expect(((await before.json()) as { items: unknown[] }).items).toEqual([]);
  await expect(app.getByTestId("fsetup-start")).toHaveText("開始");
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", /run|done/);
  // UX-020: a paused shared queue is explained in setup terms; the resume stays explicit.
  const paused = app.getByTestId("fsetup-queue-paused");
  const moving = app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])');
  await expect(paused.or(moving)).toBeVisible();
  if (await paused.isVisible()) {
    await expect(paused).not.toContainText("キュー");
    await expect(app.getByTestId("wizard-close")).toHaveCount(0); // no "Later" while it runs
    await app.getByTestId("fsetup-queue-resume").click();
  }
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "succeeded", { timeout: 20_000 });
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "done");
  await expect(app.getByTestId("fsetup-succeeded")).toHaveText("セットアップが完了しました");
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  await expect(app.getByTestId("fsetup-ready-yes")).toBeVisible();
  // One success heading only (no second banner); Done is the primary at the bottom right.
  await expect(app.getByText("セットアップが完了しました")).toHaveCount(1);
  const done = app.getByTestId("wizard-done");
  await expect(done).toHaveText("完了");
  await done.click();
  await expect(app.locator('[data-first-run="normal"]')).toBeVisible();
  await expect(app.getByTestId("content")).toHaveAttribute("data-section", "transcribe");
  await expect(app.getByTestId("mode-toggle")).toBeVisible();
  // A store with a Preset and a Policy starts in the normal shell.
  await app.reload();
  await expect(app.getByTestId("app-ready")).toBeVisible();
  await expect(app.locator('[data-first-run="normal"]')).toBeVisible();
  await expect(app.getByTestId("fsetup")).toHaveCount(0);
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-config-model")).toBeVisible();
  // Opening the page writes nothing; the read-only readiness check runs on request.
  await expect(app.getByTestId("fsetup-ready-unknown")).toBeVisible();
  await app.getByTestId("fsetup-ready-check").click();
  await expect(app.getByTestId("fsetup-ready-yes")).toBeVisible();
});
