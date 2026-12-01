import { existsSync, readFileSync, writeFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { choose, expect } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * #101: the Setup failure details against the real FastAPI app (`--next-ui-v1` shape with
 * `--setup-e2e`): real B8 executor, step journal, private diagnostics log under
 * `<data root>/logs/setup`, report route and redaction. Synthetic only
 * (tools/ui2/synthetic_setup.py): the failing children (one *real* Python child for the venv
 * failure) and the B4 smoke child's private trace. Headless Chromium — NOT a WebView2, Intel
 * GPU, real-model or real-Windows acceptance, and not a diagnosis of the #101 Intel failure.
 */
test.use({ setupE2e: true });

const trigger = (root: string, name: string) => writeFileSync(`${root}/setup/${name}`, "x");

/** #96: the Setup page's "Set up…" opens the wizard on the environment step. */
async function openSetup(app: Page): Promise<void> {
  await app.getByTestId("nav-setup").click();
  await app.getByTestId("env-setup").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
}

async function planAndStart(app: Page): Promise<void> {
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup-operation")).toBeVisible();
  const paused = app.getByTestId("fsetup-queue-paused");
  const moving = app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])');
  await expect(paused.or(moving)).toBeVisible();
  if (await paused.isVisible()) await app.getByTestId("fsetup-queue-resume").click();
}

async function ended(app: Page, status: string): Promise<void> {
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", status, { timeout: 20_000 });
}

function track(app: Page): string[] {
  const seen: string[] = [];
  app.on("request", (r) => {
    const { pathname } = new URL(r.url());
    if (pathname.startsWith("/api/v1/setup")) seen.push(`${r.method()} ${pathname}`);
  });
  return seen;
}

test("D-01 failed verification: short failed step, details on request, copy, local log, retry", async ({ app, backend, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const seen = track(app);
  trigger(backend.root, "fail-verify");
  await openSetup(app);
  await planAndStart(app);
  await ended(app, "failed");
  // Short: the failed step and the concise message; nothing internal until asked.
  // UX-024: the heading names the failed step; the failure details do not repeat it.
  await expect(app.getByTestId("fsetup-op-status")).toHaveText("簡易試験に失敗しました");
  await expect(app.getByTestId("fsetup-op-error")).toContainText("GPU ドライバー");
  await expect(app.getByTestId("fsetup-failure-summary")).toHaveCount(0);
  await expect(app.getByTestId("fsetup-failure-body")).toBeHidden();
  expect(seen.some((s) => s.endsWith("/report"))).toBe(false);

  await app.getByTestId("fsetup-failure-open").click();
  await expect(app.getByTestId("fsetup-failure-cause")).toContainText("推論エンジンを利用できませんでした");
  await expect(app.getByTestId("fsetup-failure-stage")).toContainText("whisper.cpp の推論");
  await expect(app.getByTestId("fsetup-failure-hint")).toContainText("GPU ドライバー");
  await expect(app.getByTestId("fsetup-failure-outcome")).toHaveText("backend_unavailable");
  await expect(app.getByTestId("fsetup-failure-detail")).toContainText("native inference failed (exit=3, markers=2)");
  await expect(app.getByTestId("fsetup-failure-detail")).not.toContainText(backend.root);
  await expect(app.getByTestId("fsetup-failure-execution")).toContainText("variant=vulkan");
  await expect(app.getByTestId("fsetup-failure-attempt")).toContainText("1 回目");
  // Only GETs: opening the details never retried, resumed or probed anything.
  const reads = seen.filter((s) => s.endsWith("/report"));
  expect(reads.length).toBe(1);
  expect(reads[0]).toMatch(/^GET /);

  // Copy: the redacted report text only.
  await app.getByTestId("fsetup-failure-copy").click();
  await expect(app.getByTestId("fsetup-failure-copied")).toBeVisible();
  const copied = await app.evaluate(() => navigator.clipboard.readText());
  const opId = /operation_id: (setup_[0-9a-f]{32})/.exec(copied)?.[1];
  expect(opId).toBeTruthy();
  expect(copied).toContain("child_outcome: backend_unavailable");
  expect(copied).toContain("stage: native_inference");
  expect(copied).not.toContain(backend.root);

  // The local log the details name exists, is redacted and is correlated by IDs.
  await expect(app.getByTestId("fsetup-failure-log")).toContainText(`logs/setup/${opId}.jsonl`);
  const file = `${backend.root}/logs/setup/${opId}.jsonl`;
  expect(existsSync(file)).toBe(true);
  const log = readFileSync(file, "utf8");
  expect(log).toContain('"event":"smoke_result"');
  expect(log).not.toContain(backend.root);

  // Retry: a new operation; the details of the old one are not shown for it.
  await app.getByTestId("fsetup-retry").click();
  await ended(app, "succeeded");
  await expect(app.getByTestId("fsetup-failure")).toHaveCount(0);
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
});

test("D-02 a real failing venv child: exit code and the redacted error line, in English", async ({ app, backend }) => {
  trigger(backend.root, "fail-venv");
  await app.getByTestId("nav-settings").click();
  await choose(app, "settings-language", "English");
  await app.getByTestId("settings-save").click();
  await expect(app.getByTestId("settings-status")).toHaveText("Saved.");
  await openSetup(app);
  await planAndStart(app);
  await ended(app, "failed");
  await expect(app.getByTestId("fsetup-op-status")).toHaveText("Prepare the runtime failed");
  await app.getByTestId("fsetup-failure-open").click();
  await expect(app.getByTestId("fsetup-failure-cause")).toContainText("A process ended with an error.");
  await expect(app.getByTestId("fsetup-failure-exit")).toHaveText("2");
  const output = app.getByTestId("fsetup-failure-output");
  await expect(output).toContainText(/ERROR: synthetic venv build failed at <(path|private)>/);
  await expect(output).toContainText("token=<redacted>");
  await expect(output).not.toContainText("Synthetic0");
  await expect(output).not.toContainText(backend.root);
});

test("D-03 a successful setup shows no failure details and reads no report", async ({ app }) => {
  const seen = track(app);
  await openSetup(app);
  await planAndStart(app);
  await ended(app, "succeeded");
  await expect(app.getByTestId("fsetup-failure")).toHaveCount(0);
  expect(seen.some((s) => s.endsWith("/report"))).toBe(false);
});

test("D-04 V1Verify: a failed verification of changed settings shows its own details", async ({ app, backend }) => {
  // First setup succeeds (defaults); then a changed language needs a verification that fails.
  await openSetup(app);
  await planAndStart(app);
  await ended(app, "succeeded");
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  await app.getByTestId("nav-transcribe").click();
  await app.getByTestId("tx-input-path").locator("input").fill(`${backend.root}/in/other.wav`);
  await app.getByTestId("tx-input-add-typed").click();
  await app.getByTestId("row-output-custom").click();
  await app.getByTestId("row-output-path").locator("input").fill(`${backend.root}/out`);
  await choose(app, "field-asr.language", /^(English|英語)$/);
  await app.getByTestId("v1-start").click();
  await expect(app.getByTestId("v1-verify-needed")).toBeVisible();
  await app.getByTestId("v1-verify-plan").click();
  trigger(backend.root, "fail-verify");
  await app.getByTestId("v1-verify-start").click();
  await expect(app.getByTestId("v1-verify-operation")).toBeVisible();
  const resume = app.getByTestId("v1-verify-queue-resume");
  if (await resume.isVisible()) await resume.click();
  await expect(app.getByTestId("v1-verify-operation")).toHaveAttribute("data-status", "failed", { timeout: 20_000 });
  await expect(app.getByTestId("v1-verify-failure-summary")).toContainText("簡易試験");
  await app.getByTestId("v1-verify-failure-open").click();
  await expect(app.getByTestId("v1-verify-failure-outcome")).toHaveText("backend_unavailable");
  await expect(app.getByTestId("v1-verify-failure-detail")).not.toContainText(backend.root);
  // Retry from the same panel; the new operation shows no stale failure details.
  await app.getByTestId("v1-verify-retry").click();
  await expect(app.getByTestId("v1-verify-ready")).toBeVisible({ timeout: 20_000 });
  await expect(app.getByTestId("v1-verify-failure")).toHaveCount(0);
});
