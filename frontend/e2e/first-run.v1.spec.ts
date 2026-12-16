import { unlinkSync, writeFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { choose, expect, revealLibrary, SESSION } from "./fixtures";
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

async function untilRunning(app: Page): Promise<void> {
  const paused = app.getByTestId("fsetup-queue-paused");
  const moving = app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])');
  await expect(paused.or(moving)).toBeVisible();
  if (await paused.isVisible()) await app.getByTestId("fsetup-queue-resume").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "running", { timeout: 20_000 });
}

test("FRS-03 (#103 P2-1) a failed recovery read is shown with Check again; it then restores the running setup and its step targets", async ({ app, backend }) => {
  writeFileSync(`${backend.root}/setup/hold-download`, "x");
  await firstRunShell(app);
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  await untilRunning(app);
  // The restart reads the operation list; it fails once (GET only is blocked).
  const list = (url: URL) => url.pathname === "/api/v1/setup-operations";
  let blocked = 0;
  await app.route(list, async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    blocked += 1;
    await route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "service_unavailable" } }) });
  });
  const posts: string[] = [];
  app.on("request", (r) => {
    if (r.method() === "POST" && new URL(r.url()).pathname.startsWith("/api/v1/setup")) posts.push(new URL(r.url()).pathname);
  });
  await app.reload();
  await expect(app.locator('[data-first-run="wizard"]')).toBeVisible();
  await expect(app.getByTestId("fsetup-recovery-error")).toBeVisible();
  await expect(app.getByTestId("fsetup-recovery-alert")).toBeVisible();
  // No new setup is offered as if nothing ran; leaving stays possible.
  await expect(app.getByTestId("fsetup-mode-standard")).toHaveCount(0);
  await expect(app.getByTestId("fsetup-next")).toHaveCount(0);
  await expect(app.getByTestId("wizard-close")).toBeVisible();
  expect(blocked).toBeGreaterThan(0);
  await app.unroute(list);
  await app.getByTestId("fsetup-recovery-retry").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "running");
  await expect(app.getByTestId("fsetup-recovery-error")).toHaveCount(0);
  // UX-022 after the reload: the step names still carry their targets (the operation's plan, display only).
  await expect(app.getByTestId("fsetup-op-steps")).toContainText("large-v3-turbo の準備");
  expect(posts).toEqual([]);
  // Clean up: cooperative cancel at the next step boundary.
  await app.getByTestId("fsetup-cancel").click();
  unlinkSync(`${backend.root}/setup/hold-download`);
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "cancelled", { timeout: 20_000 });
});

test("FRS-04 (#103 P2-2) a verification plan that fails (error, then unknown) stays in the wizard with Retry; nothing starts by itself", async ({ app, request }) => {
  // A finished first setup creates the defaults.
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await app.getByTestId("fsetup-next").click();
  await app.getByTestId("fsetup-plan").click();
  await app.getByTestId("fsetup-start").click();
  const paused = app.getByTestId("fsetup-queue-paused");
  await expect(paused.or(app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])'))).toBeVisible();
  if (await paused.isVisible()) await app.getByTestId("fsetup-queue-resume").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "done", { timeout: 20_000 });
  await app.getByTestId("wizard-done").click();
  // A Preset with only another language has no evidence yet: readiness offers "Quick test…".
  const presets = (await (await request.get("/api/v1/presets", { headers: AUTH })).json()) as { items: { id: string; settings: Record<string, unknown> }[] };
  const settings = JSON.parse(JSON.stringify(presets.items[0]!.settings)) as { asr: { language: string } };
  settings.asr.language = "en";
  const created = await request.post("/api/v1/presets", {
    headers: { ...AUTH, Origin: new URL(app.url()).origin, "Idempotency-Key": "frs04-verify-preset" },
    data: { schema_version: 1, name: "FRS-04 English", settings },
  });
  expect(created.status(), await created.text()).toBe(201);
  await app.reload();
  await revealLibrary(app); // #100 UX-034: opened on request only
  await choose(app, "v1-preset-select", /FRS-04 English/);
  await app.getByTestId("nav-setup").click();
  await app.getByTestId("fsetup-ready-check").click();
  await expect(app.getByTestId("fsetup-verify")).toBeVisible();
  // 1) The plan POST fails with a known server error: the wizard stays open with the error and Retry.
  const plans = (url: URL) => url.pathname === "/api/v1/setup-plans";
  await app.route(plans, (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "internal_error" } }) })
    : route.continue());
  await app.getByTestId("fsetup-verify").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-entry", "verify");
  await expect(app.getByTestId("fsetup-plan-error")).toBeVisible();
  await expect(app.getByTestId("fsetup-plan-retry")).toBeVisible();
  await expect(app.getByTestId("fsetup-start")).toBeDisabled();
  // 2) The retry is lost on the way (outcome unknown): still in the wizard, still nothing started.
  await app.unroute(plans);
  await app.route(plans, (route) => (route.request().method() === "POST" ? route.abort("connectionreset") : route.continue()));
  await app.getByTestId("fsetup-plan-retry").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-entry", "verify");
  await expect(app.getByTestId("fsetup-plan-error")).toBeVisible();
  // 3) The next retry reaches the server: the review is shown and waits for the explicit Start.
  await app.unroute(plans);
  await app.getByTestId("fsetup-plan-retry").click();
  await expect(app.getByTestId("fsetup-review")).toBeVisible();
  await expect(app.getByTestId("fsetup-verify-review")).toBeVisible();
  const ops = (await (await request.get("/api/v1/setup-operations", { headers: AUTH })).json()) as { items: { status: string }[] };
  expect(ops.items.filter((o) => o.status !== "succeeded")).toEqual([]);
  // Back discards the plan and returns to the overview.
  await app.getByTestId("fsetup-discard").click();
  await expect(app.getByTestId("setup-page")).toBeVisible();

  // #103 re-review P2-2: while a verification plan is being created, Back/Close are unavailable and
  // the late answer is shown in this same review (never discarded underneath or shown elsewhere).
  let releasePlan: () => void = () => undefined;
  const planHeld = new Promise<void>((resolve) => { releasePlan = resolve; });
  await app.route(plans, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await planHeld;
    await route.continue();
  });
  await app.getByTestId("fsetup-verify").click();
  await expect(app.getByTestId("fsetup-plan-pending")).toBeVisible();
  await expect(app.getByTestId("fsetup-discard")).toBeDisabled();
  await expect(app.getByTestId("wizard-close")).toBeDisabled();
  releasePlan();
  await expect(app.getByTestId("fsetup-review")).toBeVisible();
  await expect(app.getByTestId("fsetup-discard")).toBeEnabled();
  await app.unroute(plans);
  await app.getByTestId("fsetup-discard").click();
  await expect(app.getByTestId("setup-page")).toBeVisible();

  // #103 re-review P2-1: while the operation list is being (re)read on opening the page, no new setup
  // and no quick test are offered; a failed read keeps them unavailable until Check again succeeds.
  const list = (url: URL) => url.pathname === "/api/v1/setup-operations";
  let releaseList: () => void = () => undefined;
  const listHeld = new Promise<void>((resolve) => { releaseList = resolve; });
  let failList = false;
  await app.route(list, async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    await listHeld;
    if (failList) return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "service_unavailable" } }) });
    await route.continue();
  });
  await app.getByTestId("nav-transcribe").click();
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("env-setup")).toBeDisabled();
  await app.getByTestId("fsetup-ready-check").click();
  await expect(app.getByTestId("fsetup-verify")).toBeDisabled();
  failList = true;
  releaseList();
  await expect(app.getByTestId("fsetup-recovery-error")).toBeVisible();
  await expect(app.getByTestId("env-setup")).toBeDisabled();
  await expect(app.getByTestId("fsetup-verify")).toBeDisabled();
  failList = false;
  await app.getByTestId("fsetup-recovery-retry").click();
  await expect(app.getByTestId("fsetup-recovery-error")).toHaveCount(0);
  await expect(app.getByTestId("env-setup")).toBeEnabled();
  await expect(app.getByTestId("fsetup-verify")).toBeEnabled();
  await app.unroute(list);
});
