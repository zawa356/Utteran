import type { Request } from "@playwright/test";
import { expect, SESSION } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * 0.2.0 (#105 sprint 2): the default start (`utteran-gui` without arguments) serves the
 * v1-connected new UI. Against the real FastAPI app with the product flag (`--v1 --product
 * --setup-e2e`): the page says `v1`, there is no development notice, a fresh data root opens
 * the first-run setup, the legacy UI never takes over and legacy starts stay closed.
 * Headless Chromium with synthetic services — NOT a WebView2, installer or real-hardware run.
 */
test.use({ keepFirstRun: true, setupE2e: true, product: true });

const AUTH = { Cookie: `utteran_gui_session=${SESSION}` };

test("PRD-01 default start: v1 shape without the development notice, first-run setup, no legacy fallback", async ({ app, request }) => {
  const legacyStarts: string[] = [];
  app.on("request", (r: Request) => {
    const path = new URL(r.url()).pathname;
    if (r.method() === "POST" && (path === "/api/jobs" || path.startsWith("/api/wizard"))) legacyStarts.push(path);
  });
  expect(await app.locator('meta[name="utteran-api-mode"]').getAttribute("content")).toBe("v1");
  expect(new URL(app.url()).pathname).toBe("/next/");
  await expect(app.getByTestId("preview-notice")).toHaveCount(0);
  const shell = app.locator('[data-first-run="wizard"]');
  await expect(shell).toBeVisible();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-entry", "first_run");
  // Later -> the normal v1 shell; the Setup page is the B8 one (not the legacy hand-over).
  await app.getByTestId("wizard-close").click();
  await expect(app.locator('[data-first-run="normal"]')).toBeVisible();
  await expect(app.getByTestId("preview-notice")).toHaveCount(0);
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-config-none")).toBeVisible();
  await expect(app.getByTestId("setup-open-legacy")).toHaveCount(0);
  expect(new URL(app.url()).pathname).toBe("/next/");
  // The same v1 checks as the development shape: session, Host, legacy work closed.
  expect((await request.get("/api/v1/queue")).status()).toBe(401);
  expect((await request.get("/api/v1/queue", { headers: AUTH })).status()).toBe(200);
  // A well-formed synthetic legacy start (an empty body would stop at validation, 422).
  const legacyJob = {
    input_path: "synthetic-input.wav",
    output_dir: "synthetic-output",
    profile: "cpu",
    asr_backend: "faster-whisper",
    asr_model: "tiny",
    asr_device: "cpu",
    diarization_enabled: false,
    formats: ["txt"],
  };
  const legacy = await request.post("/api/jobs", { headers: { ...AUTH, Origin: new URL(app.url()).origin }, data: legacyJob });
  expect(legacy.status()).toBe(409);
  // A reload stays on the product shape (restart-like navigation never lands on the legacy page).
  await app.goto("/launch?session=" + SESSION);
  await expect(app.getByTestId("app-ready")).toBeVisible();
  expect(new URL(app.url()).pathname).toBe("/next/");
  expect(await app.locator('meta[name="utteran-api-mode"]').getAttribute("content")).toBe("v1");
  expect(legacyStarts).toEqual([]);
});
