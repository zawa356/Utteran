import { mkdirSync } from "node:fs";
import type { Page } from "@playwright/test";
import { choose, expect, inspectorCategory, pathInput } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * #96 final review (comment 7265023681 / review 6105503402) against the real FastAPI app in the
 * `--next-ui-v1` shape with `--setup-e2e`: real B5 store, B7 resolution/admission, B8 planner and
 * executor, readiness check. Synthetic only (tools/ui2/synthetic_setup.py): the profile CLI, step
 * children, probes and the B4 evidence of the verification step — evidence is scoped to the exact
 * settings digest, exactly like B4. Headless Chromium: NOT a WebView2, GPU or real-model acceptance.
 */
test.use({ setupE2e: true });

/** Only with `UI3_RECOVERY_SHOTS=<folder>`: images of the changed screens (git-ignored). */
async function snap(app: Page, name: string): Promise<void> {
  const folder = process.env.UI3_RECOVERY_SHOTS;
  if (!folder) return;
  mkdirSync(`ui3-recovery/${folder}`, { recursive: true });
  await app.waitForTimeout(300);
  await app.screenshot({ path: `ui3-recovery/${folder}/product-final-${name}.png`, animations: "disabled", fullPage: true });
}

/** The standard first setup (synthetic CUDA), as F-01: plan → explicit start → resume → defaults. */
async function firstSetup(app: Page): Promise<void> {
  await app.getByTestId("nav-setup").click();
  await app.getByTestId("env-setup").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  await app.getByTestId("fsetup-queue-resume").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "succeeded", { timeout: 20_000 });
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  await app.getByTestId("wizard-done").click();
  await app.getByTestId("nav-transcribe").click();
}

async function addInput(app: Page, path: string): Promise<void> {
  await (await pathInput(app)).fill(path);
  await app.getByTestId("tx-input-add-typed").click();
}

async function rowOutput(app: Page, folder: string): Promise<void> {
  await app.getByTestId("row-output-custom").click();
  await app.getByTestId("row-output-path").locator("input").fill(folder);
}

async function resumeIfPaused(app: Page, testid: string): Promise<void> {
  const resume = app.getByTestId(testid);
  if (await resume.isVisible()) await resume.click();
}

test("FR-01 (P1) a changed language without evidence: one verification of exactly those settings, then the person starts again", async ({ app, backend }) => {
  const writes: string[] = [];
  app.on("request", (r) => {
    const { pathname } = new URL(r.url());
    if (r.method() === "POST" && pathname.startsWith("/api/v1/")) writes.push(pathname.replace(/\/[^/]*_[0-9a-f]{8,}.*$/, "/{id}"));
  });
  await firstSetup(app);
  const plansBefore = writes.filter((w) => w.startsWith("/api/v1/setup-plans")).length;
  const opsBefore = writes.filter((w) => w === "/api/v1/setup-operations").length;
  await addInput(app, `${backend.root}/in/meeting.wav`);
  await rowOutput(app, `${backend.root}/out`);
  // The verified defaults start in one click.
  await app.getByTestId("v1-start").click();
  await expect(app.getByTestId("v1-status-card")).toBeVisible();
  await expect(app.getByTestId("v1-verify")).toHaveCount(0);

  // A second file with another language: these exact settings have no evidence yet.
  await addInput(app, `${backend.root}/in/other.wav`);
  await choose(app, "field-asr.language", /^(English|英語)$/);
  const jobsBefore = writes.filter((w) => w === "/api/v1/jobs").length;
  await app.getByTestId("v1-start").click();
  await expect(app.getByTestId("v1-verify")).toBeVisible();
  await expect(app.getByTestId("v1-verify-needed")).toBeVisible();
  await snap(app, "normal-verify-needed");
  // Nothing was submitted, planned or started on its own.
  expect(writes.filter((w) => w === "/api/v1/jobs").length).toBe(jobsBefore);
  expect(writes.filter((w) => w.startsWith("/api/v1/setup-plans")).length).toBe(plansBefore);
  await app.getByTestId("v1-verify-plan").click();
  await expect(app.getByTestId("v1-verify-review")).toBeVisible();
  await snap(app, "normal-verify-review");
  expect(writes.filter((w) => w === "/api/v1/setup-operations").length).toBe(opsBefore);
  await app.getByTestId("v1-verify-start").click();
  await expect(app.getByTestId("v1-verify-operation")).toBeVisible();
  await resumeIfPaused(app, "v1-verify-queue-resume");
  await expect(app.getByTestId("v1-verify-ready")).toBeVisible({ timeout: 20_000 });
  await snap(app, "normal-verify-ready");
  // Never submitted automatically: the person starts again.
  expect(writes.filter((w) => w === "/api/v1/jobs").length).toBe(jobsBefore);
  await app.getByTestId("v1-start").click();
  await expect(app.getByTestId("v1-status-card")).toBeVisible();
  await expect(app.getByTestId("v1-tracked-input")).toContainText("other.wav");
  expect(writes.filter((w) => w === "/api/v1/jobs").length).toBe(jobsBefore + 1);
});

test("FR-02 (P2-2) Normal edits only the file on screen; the next new file takes those settings over", async ({ app, backend }) => {
  await firstSetup(app);
  await addInput(app, `${backend.root}/in/a.wav`);
  await rowOutput(app, `${backend.root}/out-a`);
  await choose(app, "field-asr.language", /^(English|英語)$/);
  await addInput(app, `${backend.root}/in/b.wav`);
  // b inherits a's language and output folder
  await expect(app.getByTestId("field-asr.language")).toContainText(/English|英語/);
  await expect(app.getByTestId("row-output-path").locator("input")).toHaveValue(`${backend.root}/out-a`);
  await snap(app, "normal-inherited");
  // Expert: the common default is unchanged; both rows carry their own value.
  await app.getByTestId("mode-expert").click();
  await inspectorCategory(app, "common", "asr");
  await expect(app.getByTestId("field-asr.language")).not.toContainText(/English|英語/);
});

test("FR-03 (P2-4) several files: format chips add/remove per file, mixed is shown, an empty set is refused", async ({ app, backend }) => {
  await firstSetup(app);
  await app.getByTestId("mode-expert").click();
  await addInput(app, `${backend.root}/in/a.wav`);
  await addInput(app, `${backend.root}/in/b.wav`);
  await app.getByTestId("tx-list-select-all").click();
  await inspectorCategory(app, "selection", "output");
  const txt = app.getByTestId("format-txt");
  const srt = app.getByTestId("format-srt");
  await expect(srt).toHaveAttribute("data-state", "all");
  // make the two files differ: only the first file gets TXT
  const rows = app.getByTestId("tx-list-check");
  await rows.nth(1).click();
  await expect(app.getByTestId("pane-inspector-heading-meta")).toHaveText("対象: 1件");
  await txt.click();
  await app.getByTestId("tx-list-select-all").click();
  await expect(txt).toHaveAttribute("data-state", "some");
  await snap(app, "expert-formats-mixed");
  // adding to both keeps every other format of each file
  await txt.click();
  await expect(txt).toHaveAttribute("data-state", "all");
  await expect(srt).toHaveAttribute("data-state", "all");
  // removing the last format of a file is refused with a short reason
  for (const f of ["txt", "json", "md"]) await app.getByTestId(`format-${f}`).click();
  await expect(app.getByTestId("format-empty")).toHaveCount(0);
  await srt.click();
  await expect(app.getByTestId("format-empty")).toBeVisible();
  await snap(app, "expert-formats-empty");
  await expect(srt).toHaveAttribute("data-state", "all");
});

test("FR-04 (P1/P2-1) several files with different settings: only the scope without evidence is verified, then one explicit batch start", async ({ app, backend }) => {
  await firstSetup(app);
  await app.getByTestId("mode-expert").click();
  await addInput(app, `${backend.root}/in/meeting.wav`);
  await addInput(app, `${backend.root}/in/other.wav`);
  await inspectorCategory(app, "common", "output");
  await app.getByTestId("v1-output-path").locator("input").fill(`${backend.root}/out`);
  // only other.wav gets English
  const checks = app.getByTestId("tx-list-check");
  await checks.nth(1).click();
  await inspectorCategory(app, "selection", "asr");
  await choose(app, "field-asr.language", /^(English|英語)$/);
  await app.getByTestId("tx-list-select-all").click();
  await app.getByTestId("v1-batch-start").click();
  await expect(app.getByTestId("v1-verify")).toBeVisible();
  await expect(app.getByTestId("v1-verify-count")).toHaveCount(0); // one scope only (meeting.wav is verified)
  await snap(app, "expert-batch-verify");
  await app.getByTestId("v1-verify-plan").click();
  await app.getByTestId("v1-verify-start").click();
  await resumeIfPaused(app, "v1-verify-queue-resume");
  await expect(app.getByTestId("v1-verify-ready")).toBeVisible({ timeout: 20_000 });
  await expect(app.getByTestId("v1-batch-accepted")).toHaveCount(0);
  await app.getByTestId("v1-batch-start").click();
  // The resolution shows what will run for every file before (or as) it is sent.
  await expect(app.getByTestId("v1-batch-accepted").or(app.getByTestId("v1-batch-review"))).toBeVisible();
  await snap(app, "expert-batch-after-verify");
  if (await app.getByTestId("v1-batch-review").isVisible()) {
    await expect(app.getByTestId("v1-batch-route")).toHaveCount(2);
    await app.getByTestId("v1-batch-submit").click();
  }
  await expect(app.getByTestId("v1-batch-accepted")).toBeVisible();
});

test("FR-06 (#146 S3-07) VTT/TXT added: the re-verification is for the selected CUDA route, then the job runs", async ({ app, backend }) => {
  await firstSetup(app);
  await app.getByTestId("mode-expert").click();
  await addInput(app, `${backend.root}/in/meeting.wav`);
  await inspectorCategory(app, "common", "output");
  await app.getByTestId("v1-output-path").locator("input").fill(`${backend.root}/out`);
  await app.getByTestId("tx-list-select-all").click();
  await inspectorCategory(app, "selection", "output");
  await app.getByTestId("format-vtt").click();
  await app.getByTestId("format-txt").click();
  await app.getByTestId("v1-batch-start").click();
  // The output formats are part of the verified settings: a new verification is needed,
  // offered for the CUDA profile of the selected policy, never a CPU smoke in its place.
  await expect(app.getByTestId("v1-verify-needed")).toBeVisible();
  await expect(app.getByTestId("v1-verify-needed")).toContainText("cuda");
  await expect(app.getByTestId("v1-verify-needed")).not.toContainText("cpu");
  await snap(app, "verify-after-formats");
  await app.getByTestId("v1-verify-plan").click();
  await app.getByTestId("v1-verify-start").click();
  await resumeIfPaused(app, "v1-verify-queue-resume");
  await expect(app.getByTestId("v1-verify-ready")).toBeVisible({ timeout: 20_000 });
  await app.getByTestId("v1-batch-start").click();
  await expect(app.getByTestId("v1-batch-accepted").or(app.getByTestId("v1-batch-review"))).toBeVisible();
  if (await app.getByTestId("v1-batch-review").isVisible()) await app.getByTestId("v1-batch-submit").click();
  await expect(app.getByTestId("v1-batch-accepted")).toBeVisible();
});

test("FR-05 (P2-3) an engine whose settings are inherited from the common layer is not offered per file", async ({ app, backend }) => {
  await firstSetup(app);
  await app.getByTestId("mode-expert").click();
  await addInput(app, `${backend.root}/in/a.wav`);
  await inspectorCategory(app, "common", "asr");
  await choose(app, "field-asr.backend", /whisper-cpp|whisper\.cpp/);
  await choose(app, "field-asr.whisper_cpp.variant", /^OpenVINO[（(]CPU[）)]$/);
  await app.getByTestId("tx-list-select-all").click();
  await inspectorCategory(app, "selection", "asr");
  await app.getByTestId("field-asr.backend").click();
  const fw = app.getByRole("option", { name: /faster-whisper/ });
  await expect(fw).toHaveClass(/v-list-item--disabled/);
  await expect(fw).toContainText(/共通設定|common defaults/);
  await snap(app, "expert-engine-conflict");
  await app.keyboard.press("Escape");
});

test("FR-06 the standard setup can change its model before the plan", async ({ app }) => {
  await app.getByTestId("nav-setup").click();
  await app.getByTestId("env-setup").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  // UX-006: the model is a visible select next to its label, changeable in the standard setup.
  await choose(app, "fsetup-standard-model", /^large-v3$/);
  await expect(app.getByTestId("fsetup-standard-model")).toContainText("large-v3");
  await expect(app.getByTestId("fsetup-standard-model")).not.toContainText("large-v3-turbo");
  await snap(app, "setup-standard-model");
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await expect(app.getByTestId("fsetup-changes")).toContainText("large-v3");
  await expect(app.getByTestId("fsetup-changes")).not.toContainText("large-v3-turbo");
});
