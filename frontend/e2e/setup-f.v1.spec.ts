import { readFileSync, writeFileSync } from "node:fs";
import type { APIRequestContext, Page } from "@playwright/test";
import { expect, normalShell, SESSION } from "./fixtures";
import { test } from "./isolatedV1";

/**
 * 束F against the real FastAPI app in the `--next-ui-v1` shape with `--setup-e2e`: real B8 store,
 * planner, executor (journal, heavy slot shared with B7, cancel/retry/resume), setup routes,
 * diagnostics service (single-flight, one retry after a timeout) and readiness check, real B5/B7.
 * Synthetic only (tools/ui2/synthetic_setup.py): the profile CLI, the step children, the OS/runtime
 * probes and the B4 evidence of the verification step. Headless Chromium — NOT a WebView2,
 * GPU, real-model or real-VC++ acceptance.
 */
test.use({ setupE2e: true });

const AUTH = { Cookie: `utteran_gui_session=${SESSION}` };
const trigger = (root: string, name: string) => writeFileSync(`${root}/setup/${name}`, "x");

/** #96: the Setup page (overview) and its wizard ("Set up…"), which opens on the environment step. */
async function openSetup(app: Page): Promise<void> {
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-page").or(app.getByTestId("fsetup"))).toBeVisible();
  if (await app.getByTestId("setup-page").isVisible()) await app.getByTestId("env-setup").click();
  await expect(app.getByTestId("fsetup")).toBeVisible();
}

/** #96: the prototype's footer moves one step at a time (no step navigation bar). */
async function toFeatures(app: Page): Promise<void> {
  const wizard = app.getByTestId("fsetup");
  if ((await wizard.getAttribute("data-step")) === "environment") await app.getByTestId("fsetup-next").click();
  await expect(wizard).toHaveAttribute("data-step", "features");
}

/** The plan is created from the features step ("Review"). */
async function plan(app: Page): Promise<void> {
  await toFeatures(app);
  await app.getByTestId("fsetup-plan").click();
}

async function detect(app: Page): Promise<void> {
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
  await app.getByTestId("fsetup-detect").click();
  await expect(app.getByTestId("fsetup-recommendation")).toBeVisible();
  await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
}

/** v1 starts with dispatch paused (never resumed automatically): the person resumes it. */
async function startPlan(app: Page): Promise<void> {
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup-operation")).toBeVisible();
  const paused = app.getByTestId("fsetup-queue-paused");
  const moving = app.locator('[data-testid="fsetup-operation"]:not([data-status="queued"])');
  await expect(paused.or(moving)).toBeVisible();
  if (await paused.isVisible()) await app.getByTestId("fsetup-queue-resume").click();
}

async function runToEnd(app: Page, status = "succeeded"): Promise<void> {
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", status, { timeout: 20_000 });
}

async function post(request: APIRequestContext, url: string, path: string, data: object, key: string) {
  return request.post(path, { headers: { ...AUTH, Origin: url, "Idempotency-Key": key }, data });
}

test("F-01 standard GPU setup on a clean root: plan → confirm → progress → defaults → ready → B7 admission", async ({ app, backend, request }) => {
  const writes: string[] = [];
  app.on("request", (r) => {
    const { pathname } = new URL(r.url());
    if (pathname.startsWith("/api/v1/setup") || pathname.startsWith("/api/v1/readiness")) writes.push(`${r.method()} ${pathname}`);
  });
  await openSetup(app);
  // Opening the page only reads (GET); nothing is probed until the person asks.
  expect(writes.every((w) => w.startsWith("GET "))).toBe(true);
  await detect(app);
  await expect(app.getByTestId("fsetup-adapter-0")).toContainText("NVIDIA Synthetic GPU");
  await expect(app.getByTestId("fsetup-vcredist")).toContainText("導入済み");
  await expect(app.getByTestId("fsetup-standard-summary")).toContainText("NVIDIA CUDA");
  await expect(app.getByTestId("fsetup-standard-summary")).toContainText("large-v3-turbo");
  await expect(app.getByTestId("fsetup-runtime-reason")).toContainText("実行環境の作成後に確認");
  await plan(app);
  await expect(app.getByTestId("fsetup-review")).toBeVisible();
  await expect(app.getByTestId("fsetup-changes")).toContainText("NVIDIA CUDA の実行環境");
  await expect(app.getByTestId("fsetup-changes")).toContainText("新規作成");
  // UX-014/015: no tautology; the plan cannot size a new runtime, so the total is "not calculated".
  await expect(app.getByTestId("fsetup-estimate")).toHaveText("未算出（実行環境の準備を含むため）");
  // UX-017: the internal steps are in the folded details (in the DOM, not repeated in the table).
  await expect(app.getByTestId("fsetup-steps")).toContainText("簡易試験");
  await expect(app.getByTestId("fsetup-steps")).toContainText("capability_smoke");
  await expect(app.getByTestId("fsetup-start")).toHaveText("開始");
  // Nothing ran yet: no operation exists before the explicit start.
  const before = await request.get("/api/v1/setup-operations", { headers: AUTH });
  expect(((await before.json()) as { items: unknown[] }).items).toEqual([]);
  await expect(app.getByTestId("fsetup-start")).toBeEnabled();
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup-queue-paused")).toBeVisible();
  await app.getByTestId("fsetup-queue-resume").click();
  await runToEnd(app);
  // Done: the per-step results are in the folded details.
  await expect(app.getByTestId("fsetup-op-details-steps").locator('[data-step="capability_smoke"]')).toHaveAttribute("data-status", "succeeded");
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  await expect(app.getByTestId("fsetup-ready-yes")).toContainText("文字起こしを実行できます");
  await expect(app.getByTestId("fsetup-ready-details")).toContainText("fw-cuda");
  // The defaults are a real B5 Preset/Policy; a job with them is admitted by the real B7 path.
  const presets = (await (await request.get("/api/v1/presets", { headers: AUTH })).json()) as { items: { id: string; revision: number }[] };
  const policies = (await (await request.get("/api/v1/execution-policies", { headers: AUTH })).json()) as { items: { id: string; revision: number }[] };
  expect(presets.items).toHaveLength(1);
  expect(policies.items).toHaveLength(1);
  const editing = {
    schema_version: 1,
    preset_ref: { id: presets.items[0]!.id, revision: presets.items[0]!.revision },
    policy_ref: { id: policies.items[0]!.id, revision: policies.items[0]!.revision },
    common_overrides: [],
    files: [{ client_file_id: "f-fsetup0000000000000000000", input_path: `${backend.root}/in/meeting.wav`, output_dir: `${backend.root}/out`, overrides: [] }],
  };
  const resolution = await post(request, backend.url, "/api/v1/execution-resolutions", editing, "fsetup-e2e-resolve-0001");
  expect(resolution.status()).toBe(201);
  const token = ((await resolution.json()) as { token: string }).token;
  const job = await post(request, backend.url, "/api/v1/jobs", { schema_version: 1, editing_session: editing, resolution_token: token, resume_mode: "resume" }, "fsetup-e2e-job-00000001");
  expect(job.status()).toBe(202);
});

test("F-02 detection: the first runtime probe times out, the retry answers; VC++ missing is shown with the official source", async ({ app, backend }) => {
  // CUDA is judged from the cuda profile only (a CPU venv never answers for the GPU).
  trigger(backend.root, "profile-cuda");
  trigger(backend.root, "runtime-timeout");
  trigger(backend.root, "vcredist-missing");
  await openSetup(app);
  await detect(app);
  await expect(app.getByTestId("fsetup-runtime")).toContainText("利用可");
  await expect(app.getByTestId("fsetup-runtime-retried")).toBeVisible();
  await expect(app.getByTestId("fsetup-vcredist-missing")).toContainText("aka.ms/vs/17/release/vc_redist.x64.exe");
  await app.getByTestId("fsetup-redetect").click();
  await expect(app.getByTestId("fsetup-runtime-retried")).toHaveCount(0);
});

test("F-03 custom CPU: failed verification → retry succeeds; an additional setup keeps the existing defaults", async ({ app, backend }) => {
  trigger(backend.root, "fail-verify");
  await openSetup(app);
  await detect(app);
  await app.getByTestId("fsetup-mode-switch-custom").click();
  await app.getByTestId("fsetup-profile").click();
  await app.getByRole("option", { name: /Intel/ }).click();
  await expect(app.getByTestId("gsetup-variant")).toContainText("Vulkan");
  await expect(app.getByTestId("fsetup-model-base").locator("input")).toBeChecked();
  // UX-007: every multilingual whisper.cpp quantization, with its quantization and size; no English-only model.
  await expect(app.getByTestId("fsetup-models").locator('[data-testid^="fsetup-model-detail-"]')).toHaveCount(17);
  await expect(app.getByTestId("fsetup-model-detail-medium-q5_0")).toContainText(/q5_0 · \d+/);
  await expect(app.getByTestId("fsetup-model-detail-large-v3-turbo")).toContainText(/f16 · \d/);
  await expect(app.getByTestId("fsetup-model-medium.en")).toHaveCount(0);
  // The plan limit (B8 MAX_MODEL_REFS, with room for VAD and diarization): 6 native models at once.
  for (const m of ["tiny", "small", "medium", "large-v3", "large-v3-turbo"]) await app.getByTestId(`fsetup-model-${m}`).locator("input").check();
  await expect(app.getByTestId("fsetup-models-limit")).toContainText("6");
  await expect(app.getByTestId("fsetup-model-small-q8_0").locator("input")).toBeDisabled();
  await app.getByTestId("fsetup-profile").click();
  await app.getByRole("option", { name: /^CPU/ }).click();
  await app.getByTestId("fsetup-model-small").locator("input").check();
  await plan(app);
  await expect(app.getByTestId("fsetup-changes")).toContainText("small");
  await startPlan(app);
  await runToEnd(app, "failed");
  await expect(app.getByTestId("fsetup-op-steps").locator('[data-step="capability_smoke"]')).toHaveAttribute("data-status", "failed");
  // UX-024: a specific heading (the failed step), the known cause and the next action.
  await expect(app.getByTestId("fsetup-op-status")).toHaveText("簡易試験に失敗しました");
  await expect(app.getByTestId("fsetup-op-error")).toContainText("ドライバー");
  await app.getByTestId("fsetup-retry").click();
  await runToEnd(app);
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  await expect(app.getByTestId("fsetup-ready-details")).toContainText("fw-cpu");
  // A second, additional setup never rewrites the defaults. Done (UX-028) goes to the transcription home.
  await app.getByTestId("wizard-done").click();
  await expect(app.getByTestId("content")).toHaveAttribute("data-section", "transcribe");
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-page")).toBeVisible();
  await expect(app.getByTestId("fsetup-ready-yes")).toBeVisible();
  await app.getByTestId("env-setup").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
  await app.getByTestId("fsetup-mode-switch-custom").click();
  await app.getByTestId("fsetup-model-large-v3").locator("input").check();
  await plan(app);
  await startPlan(app);
  await runToEnd(app);
  await expect(app.getByTestId("fsetup-defaults-kept")).toBeVisible();
});

test.describe("first-run window kept", () => {
  // The reload below lands in the first-run window, which this test inspects itself.
  test.use({ keepFirstRun: true });
test("F-04 reload during a running setup recovers its progress; cooperative cancel ends it", async ({ app, backend }) => {
  await app.locator('[data-first-run="wizard"]').getByTestId("wizard-close").click();
  await normalShell(app);
  trigger(backend.root, "hold-download");
  await openSetup(app);
  await detect(app);
  await plan(app);
  await startPlan(app);
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "running", { timeout: 20_000 });
  await app.reload();
  await expect(app.getByTestId("app-ready")).toBeVisible();
  // The data root has no defaults yet, so the reload opens the first-run window. It never shows the
  // welcome or "Later" before the running operation was recovered; then it shows its progress.
  const firstRun = app.locator('[data-first-run="wizard"]');
  await expect(firstRun.getByTestId("fsetup-operation")).toHaveAttribute("data-status", /running|cancelling/);
  await expect(firstRun.getByTestId("fsetup-welcome")).toHaveCount(0);
  await expect(firstRun.getByTestId("wizard-close")).toHaveCount(0);
  await app.getByTestId("fsetup-cancel").click();
  await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "cancelling");
  // The running child is never killed: it stops at the next step boundary.
  const { unlinkSync } = await import("node:fs");
  unlinkSync(`${backend.root}/setup/hold-download`);
  await runToEnd(app, "cancelled");
  await expect(app.getByTestId("fsetup-retry")).toBeVisible();
  // Finished: "Later" is offered again (it keeps the result; nothing is dismissed).
  await expect(firstRun.getByTestId("wizard-close")).toBeVisible();
});
});

test("F-05 diarization needs a token and the agreement; without them nothing can start", async ({ app }) => {
  await openSetup(app);
  await detect(app);
  await toFeatures(app);
  await app.getByTestId("fsetup-diarization").locator("input").check();
  await expect(app.getByTestId("fsetup-token-state")).toContainText("未登録");
  await plan(app);
  await expect(app.getByTestId("fsetup-credential-missing")).toBeVisible();
  await expect(app.getByTestId("fsetup-agreement-missing")).toBeVisible();
  await expect(app.getByTestId("fsetup-start")).toBeDisabled();
});

test.describe("first-run recovery after Setup succeeds", () => {
  // The fixture's automatic Later handler can dismiss the recovered Done screen
  // during a visibility assertion. Drive both first-run exits explicitly.
  test.use({ keepFirstRun: true });

  test("F-06 a first setup that succeeded while the setup page was closed still gets its defaults (server, once)", async ({ app, backend, request }) => {
    const firstRun = app.locator('[data-first-run="wizard"]');
    await firstRun.getByTestId("wizard-close").click();
    await normalShell(app);
    trigger(backend.root, "hold-download");
    await openSetup(app);
    await detect(app);
    await plan(app);
    await startPlan(app);
    await expect(app.getByTestId("fsetup-operation")).toHaveAttribute("data-status", "running", { timeout: 20_000 });
    // Unload the app while the child is still held. Section navigation keeps the
    // AppCore polling, so it cannot simulate completing with the GUI closed.
    const appUrl = app.url();
    await app.goto("about:blank");
    const { unlinkSync } = await import("node:fs");
    unlinkSync(`${backend.root}/setup/hold-download`);
    const read = async <T>(path: string): Promise<T> => {
      const response = await request.get(`/api/v1/${path}`, { headers: AUTH });
      expect(response.status()).toBe(200);
      return await response.json() as T;
    };
    type Operation = { id: string; status: string };
    type Defaults = { items: { id: string; revision: number }[] };
    const listOperations = () => read<{ items: Operation[] }>("setup-operations");
    await expect.poll(async () => (await listOperations()).items[0]?.status, { timeout: 20_000 }).toBe("succeeded");
    const { items: completed } = await listOperations();
    expect(completed).toHaveLength(1);
    const defaultsPath = `setup-operations/${completed[0]!.id}/defaults`;
    expect(await read(defaultsPath)).toMatchObject({ state: "pending", preset: null, policy: null });
    expect((await read<Defaults>("presets")).items).toEqual([]);
    expect((await read<Defaults>("execution-policies")).items).toEqual([]);

    const setupWrites: string[] = [];
    app.on("request", (r) => {
      const { pathname } = new URL(r.url());
      if (r.method() !== "GET" && pathname.startsWith("/api/v1/setup")) setupWrites.push(pathname);
    });
    await app.goto(appUrl);
    await expect(app.getByTestId("app-ready")).toBeVisible();
    await expect(firstRun.getByTestId("fsetup-defaults-created")).toBeVisible();
    await expect(firstRun.getByTestId("fsetup-ready-yes")).toBeVisible();
    const presets = (await read<Defaults>("presets")).items;
    const policies = (await read<Defaults>("execution-policies")).items;
    expect(presets).toHaveLength(1);
    expect(policies).toHaveLength(1);
    expect(await read(defaultsPath)).toMatchObject({ state: "created", preset: { id: presets[0]!.id, revision: presets[0]!.revision }, policy: { id: policies[0]!.id, revision: policies[0]!.revision } });

    await firstRun.getByTestId("wizard-done").click();
    await normalShell(app);
    await app.reload();
    await expect(app.getByTestId("app-ready")).toBeVisible();
    await normalShell(app);
    await app.getByTestId("nav-setup").click();
    await expect(app.getByTestId("setup-page")).toBeVisible();
    await expect(app.getByTestId("fsetup-defaults-created")).toHaveCount(0);
    expect((await read<Defaults>("presets")).items).toEqual(presets);
    expect((await read<Defaults>("execution-policies")).items).toEqual(policies);
    // Recovery may apply the approved defaults. It may not plan, approve or start again.
    expect(setupWrites).toEqual([`/api/v1/${defaultsPath}`]);
  });
});

test("F-07 (#95 review P2) plan A finished → plan B is approved and started with its own plan, approval and keys", async ({ app }) => {
  const sent: { path: string; key: string | null; body: Record<string, unknown> }[] = [];
  app.on("request", (r) => {
    const { pathname } = new URL(r.url());
    if (r.method() === "POST" && /\/api\/v1\/setup-(plans\/[^/]+\/approve|operations)$/.test(pathname)) {
      sent.push({ path: pathname, key: r.headers()["idempotency-key"] ?? null, body: JSON.parse(r.postData() ?? "{}") });
    }
  });
  await openSetup(app);
  await detect(app);
  await plan(app);
  await startPlan(app);
  await runToEnd(app);
  await app.getByTestId("wizard-done").click();
  await expect(app.getByTestId("content")).toHaveAttribute("data-section", "transcribe");
  await app.getByTestId("nav-setup").click();
  await expect(app.getByTestId("setup-page")).toBeVisible();
  // Same choice, a new plan B: reviewed and started from the beginning.
  await app.getByTestId("env-setup").click();
  await plan(app);
  await expect(app.getByTestId("fsetup-review")).toBeVisible();
  await app.getByTestId("fsetup-start").click();
  await expect(app.getByTestId("fsetup-operation")).toBeVisible();
  const approvals = sent.filter((s) => s.path.endsWith("/approve"));
  const starts = sent.filter((s) => s.path.endsWith("/setup-operations"));
  expect(approvals).toHaveLength(2);
  expect(starts).toHaveLength(2);
  expect(approvals[1]!.path).not.toBe(approvals[0]!.path);
  expect(approvals[1]!.key).not.toBe(approvals[0]!.key);
  expect(starts[1]!.key).not.toBe(starts[0]!.key);
  expect((starts[1]!.body.plan_ref as { id: string }).id).not.toBe((starts[0]!.body.plan_ref as { id: string }).id);
  expect(starts[1]!.body.approval_id).not.toBe(starts[0]!.body.approval_id);
});

test("F-126 two CUDA GPUs: the GPU is chosen explicitly and carried to the plan and the default Policy", async ({ app, backend, request }) => {
  trigger(backend.root, "profile-cuda");
  trigger(backend.root, "two-gpus");
  await openSetup(app);
  await detect(app);
  // Same name on both: told apart by memory and position, never automatically chosen.
  await expect(app.getByTestId("fsetup-cuda-device")).toBeVisible();
  await expect(app.getByTestId("fsetup-cuda-device-0")).toContainText("NVIDIA Synthetic GPU");
  await expect(app.getByTestId("fsetup-cuda-device-1")).toContainText("16.0");
  await expect(app.getByTestId("fsetup-cuda-device-required")).toBeVisible();
  await expect(app.getByTestId("fsetup-next")).toBeDisabled();
  await app.getByTestId("fsetup-cuda-device-1").getByRole("radio").check();
  await expect(app.getByTestId("fsetup-cuda-device-required")).toHaveCount(0);
  await plan(app);
  await expect(app.getByTestId("fsetup-review-gpu")).toContainText("NVIDIA Synthetic GPU");
  await startPlan(app);
  await runToEnd(app);
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  const policies = (await (await request.get("/api/v1/execution-policies", { headers: AUTH })).json()) as {
    items: { cuda_device?: { ref: string; name: string; memory_bytes: number | null } }[];
  };
  expect(policies.items).toHaveLength(1);
  const chosen = policies.items[0]!.cuda_device!;
  expect(chosen.ref).toMatch(/^gpu-[0-9a-f]{24}$/);
  expect(chosen.memory_bytes).toBe(16 * 2 ** 30);
  // The opaque reference is not the identity digest the probe reported.
  expect(JSON.stringify(policies)).not.toContain("b2".repeat(8));
});

test("F-127a several GPUs found only after the runtime exists: the stopped verification leads to a new choice and plan", async ({ app, backend, request }) => {
  trigger(backend.root, "two-gpus");
  await openSetup(app);
  await detect(app);
  // No CUDA runtime yet: the GPUs cannot be identified, so nothing is offered or required.
  await expect(app.getByTestId("fsetup-cuda-device")).toHaveCount(0);
  await plan(app);
  await startPlan(app);
  await runToEnd(app, "failed");
  await expect(app.getByTestId("fsetup-op-status")).toContainText("簡易試験");
  // A retry would run the same plan without a GPU: the way forward is a new choice instead.
  await expect(app.getByTestId("fsetup-retry")).toHaveCount(0);
  await app.getByTestId("fsetup-gpu-reselect").click();
  await expect(app.getByTestId("fsetup")).toHaveAttribute("data-step", "environment");
  await expect(app.getByTestId("fsetup-detecting")).toHaveCount(0);
  await expect(app.getByTestId("fsetup-cuda-device-required")).toBeVisible();
  await app.getByTestId("fsetup-cuda-device-0").getByRole("radio").check();
  await plan(app);
  await expect(app.getByTestId("fsetup-review-gpu")).toContainText("NVIDIA Synthetic GPU");
  await startPlan(app);
  await runToEnd(app);
  await expect(app.getByTestId("fsetup-defaults-created")).toBeVisible();
  const policies = (await (await request.get("/api/v1/execution-policies", { headers: AUTH })).json()) as {
    items: { cuda_device?: { memory_bytes: number | null } }[];
  };
  expect(policies.items.map((p) => p.cuda_device?.memory_bytes)).toEqual([8 * 2 ** 30]);
});

test("F-127b an existing Policy is kept; the verified GPU gets a new CUDA Policy only on request", async ({ app, backend, request }) => {
  // Existing processing settings (e.g. from an earlier version): never changed by a new Setup.
  const auth = { ...AUTH, Origin: backend.url };
  const settings = JSON.parse(readFileSync(new URL("../src/domain/v1/presetTemplate.json", import.meta.url), "utf8"));
  expect((await request.post("/api/v1/presets", { headers: { ...auth, "Idempotency-Key": "f127b-preset-0001" }, data: { schema_version: 1, name: "Existing", settings } })).status()).toBe(201);
  const old = { schema_version: 1, name: "Existing CUDA", mode: "auto", fixed_candidate_id: null, allowed_profile_ids: ["cuda"], objective: "balanced", max_memory_bytes: null, fallback: "none", execution_deadline_seconds: null };
  expect((await request.post("/api/v1/execution-policies", { headers: { ...auth, "Idempotency-Key": "f127b-policy-0001" }, data: old })).status()).toBe(201);
  trigger(backend.root, "profile-cuda");
  trigger(backend.root, "two-gpus");
  await app.reload();
  await openSetup(app);
  await detect(app);
  await app.getByTestId("fsetup-cuda-device-1").getByRole("radio").check();
  await plan(app);
  await startPlan(app);
  await runToEnd(app);
  await expect(app.getByTestId("fsetup-defaults-kept")).toBeVisible();
  await app.getByTestId("fsetup-gpu-policy-create").click();
  await expect(app.getByTestId("fsetup-gpu-policy-created")).toContainText("NVIDIA Synthetic GPU");
  type Item = { name: string; revision: number; cuda_device?: { memory_bytes: number | null } };
  const policies = (await (await request.get("/api/v1/execution-policies", { headers: AUTH })).json()) as { items: Item[] };
  expect(policies.items).toHaveLength(2);
  const kept = policies.items.find((p) => p.name === "Existing CUDA")!;
  expect(kept.revision).toBe(1);
  expect(kept.cuda_device).toBeUndefined();
  const created = policies.items.find((p) => p.name !== "Existing CUDA")!;
  expect(created.cuda_device?.memory_bytes).toBe(16 * 2 ** 30);
  await expect(app.getByTestId("fsetup-gpu-policy-create")).toHaveCount(0);
});
