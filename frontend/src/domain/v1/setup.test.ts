import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/errors";
import type { MutationIntent } from "../../api/idempotency";
import type { Diagnostics, Readiness, SetupApi, SetupDefaults, SetupOperation, SetupPlan, SetupReport } from "../../api/setup";
import type { JsonObject, PolicyV1, PresetV1, V1ResourcesApi } from "../../api/v1Resources";
import { defaultModelFor } from "./settingFields";
import { DIARIZATION_REF, defaultSettings, goesHomeAfterDone, initialChoice, MAX_MODEL_REFS, maxChosenModels, NATIVE_MODELS, NATIVE_RECOMMENDED, nativeModel, planRequest, readinessKey, verificationCandidate, verificationRecipe, reportKey, scopeKey, SetupController, verifyRefusal, WORKER_MODELS } from "./setup";

const OP = "setup_" + "ab".repeat(16);
const PLAN = "plan_" + "cd".repeat(16);

function diagnostics(phase: Diagnostics["phase"] = "completed", profile: "cpu" | "cuda" = "cuda"): Diagnostics {
  return {
    generation: 1,
    phase,
    os: { platform: "windows", venvBuildSupported: true },
    gpu: { state: "detected", reasonCode: null, adapters: [{ name: "NVIDIA Synthetic", vendor: "nvidia", driverVersion: "1.0" }], driverDownloadUrl: "https://example.com" },
    memoryTotalBytes: 1,
    diskFreeBytes: 1,
    vcredist: { state: "present", version: "v14", downloadUrl: "https://example.com" },
    runtimePhase: "completed",
    runtime: null,
    recommendation: { profile, reasonCodes: ["nvidia_adapter_detected"], confident: false },
  };
}

function plan(extra: Partial<SetupPlan> = {}): SetupPlan {
  return {
    id: PLAN,
    revision: 1,
    state: "proposed",
    profileKind: "cuda",
    modelRefs: ["faster-whisper:large-v3-turbo"],
    diarizationEnabled: false,
    planHash: "e".repeat(64),
    expiresAt: "2026-11-26T00:00:00Z",
    estimate: { downloadBytes: null, diskBytes: null },
    changes: [],
    steps: [],
    preserved: [],
    requiredAgreements: [],
    missingCredentials: [],
    verification: null,
    ...extra,
  };
}

function operation(status: string, extra: Partial<SetupOperation> = {}): SetupOperation {
  return {
    id: OP,
    revision: 1,
    planId: PLAN,
    profileKind: "cuda",
    status,
    held: false,
    recoveryRequired: null,
    reasonCode: "submitted",
    waitingReason: null,
    attemptNumber: 1,
    attempts: [{ id: ATT, number: 1 }],
    steps: [],
    retryOf: null,
    error: null,
    createdAt: "2026-11-25T00:00:00Z",
    updatedAt: "2026-11-25T00:00:00Z",
    ...extra,
  };
}

const ATT = "att_" + "a".repeat(32);

/** #101: a synthetic failure report (no real path, token or output). */
function fakeReport(opId: string, attemptId: string | null, extra: Partial<SetupReport> = {}): SetupReport {
  return {
    operationId: opId,
    revision: 3,
    profileKind: "intel",
    status: "failed",
    attemptId,
    attemptNumber: attemptId === null ? null : 1,
    attempts: attemptId === null ? [] : [{ id: attemptId, number: 1 }],
    startedAt: "2026-11-30T00:00:00Z",
    endedAt: "2026-11-30T00:00:05Z",
    durationMs: 5000,
    failure: {
      stepId: "verify",
      stepKind: "capability_smoke",
      cause: "smoke_outcome",
      errorCode: "smoke_failed",
      reasonCode: "smoke_backend_unavailable",
      childOutcome: "backend_unavailable",
      evidence: "invalidated",
      stage: "native_inference",
      exitCode: 0,
      exitObserved: "exited",
      exceptionTypes: ["utteran.errors.BackendUnavailableError"],
      detail: "native inference failed (exit=3, markers=2)",
      issues: [],
      outputSummary: [],
    },
    steps: [],
    execution: { engine: "whisper-cpp", variant: "vulkan", device: "gpu" },
    stages: [{ name: "native_inference", status: "failed", durationMs: 120 }],
    log: { state: "available", file: `logs/setup/${opId}.jsonl`, debug: false, writeFailures: 0, invalidRecords: 0 },
    generatedAt: "2026-11-30T00:00:06Z",
    ...extra,
  };
}

class FakeSetup implements SetupApi {
  async openLogFolder(): Promise<string> { return ""; }
  reports: { id: string; attempt: string | null }[] = [];
  reportFails = 0;
  reportWait: Promise<void> | null = null;
  async getReport(id: string, attempt: string | null) {
    this.calls.push("getReport");
    this.reports.push({ id, attempt });
    if (this.reportWait) await this.reportWait;
    if (this.reportFails > 0) {
      this.reportFails -= 1;
      throw new ApiError({ kind: "unavailable", status: 503, code: "store_unavailable", retryable: true });
    }
    return fakeReport(id, attempt);
  }
  /** Synthetic server defaults: pending until applied; `existing` = the store already has settings. */
  defaultsState: SetupDefaults["state"] = "pending";
  existing = false;
  applyFails = 0;
  async getDefaults() {
    this.calls.push("getDefaults");
    return { state: this.defaultsState, preset: null, policy: null } as SetupDefaults;
  }
  async applyDefaults() {
    this.calls.push("applyDefaults");
    if (this.applyFails > 0) {
      this.applyFails -= 1;
      throw new ApiError({ kind: "unavailable", status: 503, code: "store_busy", retryable: true });
    }
    if (this.defaultsState === "pending") this.defaultsState = this.existing ? "kept" : "created";
    return this.defaultsState === "created"
      ? { state: "created" as const, preset: { id: "pre_1", revision: 1 }, policy: { id: "pol_1", revision: 1 } }
      : { state: this.defaultsState, preset: null, policy: null };
  }
  calls: string[] = [];
  intents: MutationIntent<JsonObject>[] = [];
  diag = diagnostics();
  planResult: SetupPlan | Error = plan();
  ops: SetupOperation[] = [];
  list: SetupOperation[] = [];
  readinessResult: Readiness = { state: "ready", reasonCodes: [], selected: null, candidates: [] };
  actResult: SetupOperation | Error = operation("queued");
  async getDiagnostics() {
    this.calls.push("getDiagnostics");
    return this.diag;
  }
  async refreshDiagnostics(runtime: boolean, force: boolean) {
    this.calls.push(`refresh:${runtime}:${force}`);
    return this.diag;
  }
  async createPlan(intent: MutationIntent<JsonObject>) {
    this.calls.push("createPlan");
    this.intents.push(intent);
    if (this.planResult instanceof Error) throw this.planResult;
    return this.planResult;
  }
  async getPlan() {
    return plan();
  }
  async discardPlan() {
    this.calls.push("discard");
  }
  approvals = 0;
  startFails: ApiError[] = [];
  async approve(p: SetupPlan, intent: MutationIntent<JsonObject>) {
    this.calls.push("approve");
    this.intents.push(intent);
    this.approvals += 1;
    return { id: "apr_" + String(this.approvals).repeat(32), planId: p.id, planRevision: p.revision + 1 };
  }
  async start(intent: MutationIntent<JsonObject>) {
    this.calls.push("start");
    this.intents.push(intent);
    const failure = this.startFails.shift();
    if (failure) throw failure;
    const ref = intent.body.plan_ref as { id: string };
    return operation("queued", { id: ref.id === PLAN ? OP : "sop_" + "b".repeat(32), planId: ref.id });
  }
  async getOperation() {
    this.calls.push("getOperation");
    return this.ops.shift() ?? operation("running");
  }
  async listOperations() {
    this.calls.push("list");
    return this.list;
  }
  async act(_op: SetupOperation, action: string, intent: MutationIntent<JsonObject>) {
    this.calls.push(`act:${action}`);
    this.intents.push(intent);
    if (this.actResult instanceof Error) throw this.actResult;
    return this.actResult;
  }
  async readiness(body: JsonObject) {
    this.calls.push("readiness");
    this.intents.push({ key: "readiness-body-000000", body } as MutationIntent<JsonObject>);
    return this.readinessResult;
  }
}

class FakeResources {
  dispatch: "running" | "paused" = "paused";
  dispatchWrites: { body: JsonObject; revision: number }[] = [];
  async getQueue() {
    return { revision: 4, dispatch: this.dispatch, activeItemId: null, items: [{ id: "itm_1", resourceId: "job_x", resourceKind: "job", position: 0, held: false, blockers: [] }, { id: "itm_2", resourceId: OP, resourceKind: "setup_operation", position: 1, held: false, blockers: [] }] };
  }
  async setDispatch(intent: MutationIntent<JsonObject>, revision: number) {
    this.dispatchWrites.push({ body: intent.body, revision });
    this.dispatch = "running";
    return { ...(await this.getQueue()), revision: 5 };
  }
  presets: PresetV1[] = [];
  policies: PolicyV1[] = [];
  created: { kind: string; key: string; body: JsonObject }[] = [];
  async listAll(kind: string) {
    return { revision: 1, items: kind === "presets" ? this.presets : this.policies, truncated: false };
  }
  async create(kind: string, intent: MutationIntent<JsonObject>) {
    this.created.push({ kind, key: intent.key, body: intent.body });
    return kind === "presets"
      ? { id: "pre_1", revision: 1, name: "x", settings: intent.body.settings as JsonObject }
      : { id: "pol_1", revision: 1, name: "x", mode: "auto", allowedProfileIds: ["cuda"], objective: "balanced", fallback: "none" };
  }
}

function make(selection: { preset: PresetV1 | null; policy: PolicyV1 | null } = { preset: null, policy: null }) {
  const api = new FakeSetup();
  const resources = new FakeResources();
  const chosen = { ...selection };
  const defaults: string[] = [];
  const controller = new SetupController(api, resources as unknown as V1ResourcesApi, {
    selection: () => chosen,
    onDefaults: (preset, policy) => {
      defaults.push(preset.id, policy.id);
      chosen.preset = { ...preset, name: "x", settings: defaultSettings("large-v3-turbo") };
      chosen.policy = { ...policy, name: "x", mode: "auto", allowedProfileIds: ["cuda"], objective: "balanced", fallback: "none" };
    },
    pollMs: 1e9,
  });
  return { api, resources, controller, defaults, chosen };
}

describe("SetupController", () => {
  it("plans a native model after cold detection recommends Intel, without starting setup", async () => {
    const { api, controller } = make();
    api.diag = { ...diagnostics(), recommendation: { profile: "intel", reasonCodes: ["intel_adapter_detected"], confident: false } };
    await controller.redetect(false);
    expect(controller.store.get().choice).toMatchObject({ profile: "intel", primary: "base", models: ["base"] });
    expect(await controller.createPlan()).toBe(true);
    const body = api.intents[0]!.body;
    expect(body.model_refs).toEqual(["whisper-cpp:base", "whisper-cpp-vad:silero-v6.2.0"]);
    expect((body.verification_settings as JsonObject).asr).toMatchObject({ backend: "whisper-cpp", model: "base", whisper_cpp: { variant: "vulkan" } });
    expect(api.calls).not.toContain("start");
    controller.dispose();
  });

  it("opening reads only; an explicit check starts a pass and follows the recommended verifiable profile", async () => {
    const { api, controller } = make();
    api.diag = { ...diagnostics(), phase: "idle", recommendation: null, gpu: null };
    await controller.loadDiagnostics();
    expect(api.calls).toEqual(["getDiagnostics"]);
    expect(controller.store.get().choice.profile).toBe("cpu");
    const refreshed = diagnostics("completed", "cuda");
    api.refreshDiagnostics = async (runtime, force) => {
      api.calls.push(`refresh:${runtime}:${force}`);
      return refreshed;
    };
    await controller.redetect(false);
    expect(api.calls.at(-1)).toBe("refresh:true:false");
    expect(controller.store.get().choice.profile).toBe("cuda");
    await controller.redetect();
    expect(api.calls.at(-1)).toBe("refresh:true:true");
    controller.dispose();
  });

  it("plans the standard setup with the template settings of the main model, never starting anything", async () => {
    const { api, controller } = make();
    controller.edit({ profile: "cpu" });
    expect(await controller.createPlan()).toBe(true);
    expect(api.calls).toEqual(["createPlan"]);
    const body = api.intents[0]!.body;
    expect(body.profile_kind).toBe("cpu");
    expect(body.model_refs).toEqual(["faster-whisper:large-v3-turbo"]);
    expect((body.verification_settings as JsonObject).asr).toMatchObject({ model: "large-v3-turbo", backend: "faster-whisper" });
    expect(((body.verification_settings as JsonObject).diarization as JsonObject).enabled).toBe(false);
  });

  it("UX-021: only the first-run Start asks the server to run it now; the flag is replayed, never a resume call", async () => {
    const { api, controller } = make();
    await controller.createPlan();
    expect(await controller.confirmAndStart()).toBe(true);
    let start = api.intents.filter((i) => "approval_id" in i.body).at(-1)!;
    expect("first_run_dispatch" in start.body).toBe(false);

    const first = make();
    first.api.startFails.push(new ApiError({ kind: "timeout", outcomeUnknown: true }));
    await first.controller.createPlan();
    expect(await first.controller.confirmAndStart({ firstRun: true })).toBe(false);
    expect(await first.controller.confirmAndStart({ firstRun: true })).toBe(true);
    const starts = first.api.intents.filter((i) => "approval_id" in i.body);
    expect(starts).toHaveLength(2);
    expect(starts[0]!.body.first_run_dispatch).toBe(true);
    expect(starts[1]!.key).toBe(starts[0]!.key); // same key: the server replays, no second change
    expect(first.api.calls).not.toContain("setDispatch");
    start = starts[1]!;
    expect(start.body.first_run_dispatch).toBe(true);
  });

  it("puts the main model first, adds diarization and needs the agreement before starting", async () => {
    const { api, controller } = make();
    controller.setMode("custom");
    controller.edit({ models: ["small", "large-v3"], primary: "large-v3", diarization: true });
    api.planResult = plan({ requiredAgreements: ["hf-gated:pyannote/speaker-diarization-community-1"], diarizationEnabled: true });
    await controller.createPlan();
    expect(api.intents[0]!.body.model_refs).toEqual(["faster-whisper:large-v3", "faster-whisper:small", DIARIZATION_REF]);
    expect(await controller.confirmAndStart()).toBe(false); // agreement not ticked
    controller.edit({ agreementAccepted: true });
    // edit() resets the plan: the reviewed plan must be created again for the new choice.
    expect(controller.store.get().plan.plan).toBeNull();
    await controller.createPlan();
    expect(await controller.confirmAndStart()).toBe(true);
    const approval = api.intents.find((i) => "plan_hash" in i.body)!;
    expect(approval.body.accepted_agreement_ids).toEqual(["hf-gated:pyannote/speaker-diarization-community-1"]);
    const start = api.intents.find((i) => "approval_id" in i.body)!;
    expect(start.body.plan_ref).toEqual({ id: PLAN, revision: 2 });
  });

  it("an accepted approval is reused when only the start failed (no second approval)", async () => {
    const { api, controller } = make();
    await controller.createPlan();
    const original = api.start.bind(api);
    let fail = true;
    api.start = async (intent) => {
      if (fail) {
        fail = false;
        api.calls.push("start");
        throw new ApiError({ kind: "conflict", status: 409, code: "slot_occupied" });
      }
      return original(intent);
    };
    expect(await controller.confirmAndStart()).toBe(false);
    expect(await controller.confirmAndStart()).toBe(true);
    expect(api.calls.filter((c) => c === "approve")).toHaveLength(1);
    expect(api.calls.filter((c) => c === "start")).toHaveLength(2);
    controller.dispose();
  });

  it("never starts with a missing credential", async () => {
    const { api, controller } = make();
    api.planResult = plan({ missingCredentials: ["hf_token"] });
    await controller.createPlan();
    expect(await controller.confirmAndStart()).toBe(false);
    expect(api.calls).not.toContain("approve");
  });

  it("the plan carries the defaults intent; after success the server creates them once and they are selected", async () => {
    const { api, controller, defaults } = make();
    await controller.createPlan();
    expect(api.intents[0]!.body.apply_defaults).toBe(true);
    await controller.confirmAndStart();
    api.ops = [operation("running"), operation("succeeded")];
    await controller.poll();
    await controller.poll();
    expect(controller.store.get().defaults.phase).toBe("created");
    expect(defaults).toEqual(["pre_1", "pol_1"]);
    expect(api.calls.filter((c) => c === "applyDefaults")).toHaveLength(1);
    const readinessBody = api.intents.at(-1)!.body;
    expect(readinessBody.policy_ref).toEqual({ id: "pol_1", revision: 1 });
    api.ops = [operation("succeeded")];
    await controller.poll();
    expect(api.calls.filter((c) => c === "applyDefaults")).toHaveLength(1);
  });

  it("a new plan after completion replaces the terminal result so its review is visible", async () => {
    const { api, controller } = make();
    await controller.createPlan();
    await controller.confirmAndStart();
    api.ops = [operation("succeeded")];
    await controller.poll();
    expect(controller.store.get().operation?.status).toBe("succeeded");
    expect(await controller.createPlan()).toBe(true);
    expect(controller.store.get().operation).toBeNull();
    expect(controller.store.get().plan.plan).not.toBeNull();
  });

  it("#95 review P2: plan B after a finished plan A is approved and started with B's own approval and keys", async () => {
    const { api, controller } = make();
    await controller.createPlan();
    await controller.confirmAndStart();
    api.ops = [operation("succeeded")];
    await controller.poll();
    const aApproval = api.intents.find((i) => i.body.plan_hash !== undefined)!;
    const aStart = api.intents.find((i) => i.body.approval_id !== undefined)!;
    // Without changing the choice, a new plan B (another id and hash) is reviewed and confirmed.
    const planB = "spl_" + "b".repeat(32);
    api.planResult = plan({ id: planB, planHash: "f".repeat(64) });
    expect(await controller.createPlan()).toBe(true);
    expect(await controller.confirmAndStart()).toBe(true);
    const approvals = api.intents.filter((i) => i.body.plan_hash !== undefined);
    const starts = api.intents.filter((i) => i.body.approval_id !== undefined);
    expect(approvals).toHaveLength(2);
    expect(approvals[1]!.body.plan_hash).toBe("f".repeat(64));
    expect(approvals[1]!.key).not.toBe(aApproval.key);
    expect(starts).toHaveLength(2);
    expect(starts[1]!.key).not.toBe(aStart.key);
    expect(starts[1]!.body.plan_ref).toEqual({ id: planB, revision: 2 });
    expect(starts[1]!.body.approval_id).toBe("apr_" + "2".repeat(32));
    expect(controller.store.get().operation?.planId).toBe(planB);
  });

  it("#95 review P2: an unknown start of plan B is re-checked with the same keys and is never replaced by a new plan or an edit", async () => {
    const { api, controller } = make();
    await controller.createPlan();
    api.startFails = [new ApiError({ kind: "timeout", outcomeUnknown: true })];
    expect(await controller.confirmAndStart()).toBe(false);
    expect(controller.store.get().start.unknown).toBe(true);
    const before = controller.store.get().choice;
    controller.edit({ diarization: !before.diarization });
    expect(controller.store.get().choice).toEqual(before);
    expect(await controller.createPlan()).toBe(false);
    await controller.discardPlan();
    expect(controller.store.get().plan.plan).not.toBeNull();
    expect(await controller.prepareVerification("cpu")).toBe(false);
    expect(controller.store.get().start.unknown).toBe(true);
    expect(api.calls.filter((c) => c === "createPlan")).toHaveLength(1);
    expect(await controller.confirmAndStart()).toBe(true);
    const starts = api.intents.filter((i) => i.body.approval_id !== undefined);
    expect(starts).toHaveLength(2);
    expect(starts[1]!.key).toBe(starts[0]!.key);
    expect(api.calls.filter((c) => c === "approve")).toHaveLength(1);
  });

  it("existing settings (from any screen) are kept: the server answers kept and nothing is selected", async () => {
    const { api, controller, defaults } = make();
    api.existing = true;
    await controller.createPlan();
    await controller.confirmAndStart();
    api.ops = [operation("succeeded")];
    await controller.poll();
    expect(controller.store.get().defaults.phase).toBe("kept");
    expect(defaults).toEqual([]);
  });

  it("a failed or lost defaults answer can be retried (the step is not marked finished)", async () => {
    const { api, controller, defaults } = make();
    api.applyFails = 1;
    await controller.createPlan();
    await controller.confirmAndStart();
    api.ops = [operation("succeeded")];
    await controller.poll();
    expect(controller.store.get().defaults.phase).toBe("error");
    await controller.retryDefaults();
    expect(controller.store.get().defaults.phase).toBe("created");
    expect(defaults).toEqual(["pre_1", "pol_1"]);
  });

  it("#96: `recovered` turns true after the first recover() answers, also when it fails or finds nothing", async () => {
    const empty = make();
    expect(empty.controller.store.get().recovered).toBe(false);
    await empty.controller.recover();
    expect(empty.controller.store.get().recovered).toBe(true);
    const running = make();
    running.api.list = [operation("running")];
    await running.controller.recover();
    expect(running.controller.store.get()).toMatchObject({ recovered: true, operation: { status: "running" } });
    running.controller.dispose();
    const failing = make();
    failing.api.listOperations = () => Promise.reject(new Error("offline"));
    await failing.controller.recover();
    expect(failing.controller.store.get().recovered).toBe(true);
    expect(failing.controller.store.get().operationError).not.toBeNull();
  });

  it("#103 P2-1: before the first recovery answers, the state is unknown", () => {
    const { controller } = make();
    expect(controller.store.get().recovery.phase).toBe("idle");
    expect(controller.recoveryUnknown()).toBe(true);
  });

  it("#103 P2-1: a failed recovery is 'unknown' (no new setup), and Check again recovers the running operation", async () => {
    const { api, controller } = make();
    const calls: string[] = [];
    api.listOperations = () => Promise.reject(new ApiError({ kind: "network", retryable: true }));
    await controller.recover();
    expect(controller.store.get().recovery.phase).toBe("error");
    expect(controller.recoveryUnknown()).toBe(true);
    // #103 re-review: a re-check in flight is still unknown (the guard is not released early).
    let release: (items: SetupOperation[]) => void = () => undefined;
    api.listOperations = () => new Promise((resolve) => { release = resolve; });
    const again = controller.recover();
    expect(controller.store.get().recovery.phase).toBe("pending");
    expect(controller.recoveryUnknown()).toBe(true);
    release([]);
    await again;
    expect(controller.recoveryUnknown()).toBe(false);
    api.listOperations = () => Promise.reject(new ApiError({ kind: "network", retryable: true }));
    await controller.recover();
    expect(controller.recoveryUnknown()).toBe(true);
    // The retry is a GET only: no plan and no start is sent.
    api.listOperations = async () => {
      calls.push("list");
      return [operation("running")];
    };
    await controller.recover();
    expect(calls).toEqual(["list"]);
    expect(api.calls.filter((c) => c === "createPlan" || c === "start" || c === "approve")).toEqual([]);
    expect(controller.store.get()).toMatchObject({ recovery: { phase: "done", error: null }, operation: { status: "running" } });
    expect(controller.recoveryUnknown()).toBe(false);
    controller.dispose();
  });

  it("#103 P2-1: a recovered operation reads its own plan for display only (step targets), never for approval", async () => {
    const { api, controller } = make();
    api.list = [operation("running")];
    await controller.recover();
    await vi.waitFor(() => expect(controller.store.get().operationPlan.phase).toBe("done"));
    const op = controller.store.get().operation!;
    expect(controller.planFor(op)?.id).toBe(op.planId);
    // The reviewed plan (approval/start) stays empty.
    expect(controller.store.get().plan.plan).toBeNull();
    controller.dispose();
    const failing = make();
    failing.api.list = [operation("running")];
    failing.api.getPlan = () => Promise.reject(new ApiError({ kind: "not_found", status: 404 }));
    await failing.controller.recover();
    await vi.waitFor(() => expect(failing.controller.store.get().operationPlan.phase).toBe("error"));
    expect(failing.controller.planFor(failing.controller.store.get().operation)).toBeNull();
    failing.controller.dispose();
  });

  it("a setup that succeeded while the screen was closed is found and its defaults are finished", async () => {
    const { api, controller, defaults } = make();
    api.list = [operation("succeeded", { updatedAt: "2026-11-25T05:00:00Z" })];
    await controller.recover();
    expect(controller.store.get().operation?.status).toBe("succeeded");
    expect(defaults).toEqual(["pre_1", "pol_1"]);
    // Already applied (or not requested): opening again only reads.
    const again = make();
    again.api.list = [operation("succeeded")];
    again.api.defaultsState = "created";
    await again.controller.recover();
    expect(again.api.calls).toEqual(["list", "getDefaults"]);
    expect(again.controller.store.get().operation).toBeNull();
  });

  it("a re-verification never asks for defaults", async () => {
    const preset: PresetV1 = { id: "pre_s", revision: 2, name: "s", settings: defaultSettings("large-v3") };
    const { api, controller } = make({ preset, policy: null });
    await controller.prepareVerification("cpu");
    expect("apply_defaults" in api.intents[0]!.body).toBe(false);
  });

  it("a readiness answer for an older selection or an older check is never shown", async () => {
    const preset: PresetV1 = { id: "pre_a", revision: 1, name: "a", settings: defaultSettings("large-v3") };
    const policy: PolicyV1 = { id: "pol_a", revision: 1, name: "p", mode: "auto", allowedProfileIds: ["cpu"], objective: "balanced", fallback: "none" };
    const { api, controller, chosen } = make({ preset, policy });
    let release!: () => void;
    api.readiness = async () => {
      await new Promise<void>((r) => (release = r));
      return { state: "ready", reasonCodes: [], selected: null, candidates: [] };
    };
    const pending = controller.checkReadiness();
    chosen.preset = { ...preset, revision: 2 };
    release();
    await pending;
    expect(controller.store.get().readiness.data).toBeNull();
    expect(readinessKey(chosen.preset, policy)).toBe("pre_a@2|pol_a@1");
  });

  it("a queued setup behind paused dispatch shows the queue; resuming is one explicit CAS write", async () => {
    const { resources, controller } = make();
    await controller.createPlan();
    await controller.confirmAndStart();
    expect(controller.store.get().queue).toMatchObject({ dispatch: "paused", revision: 4, ahead: 1 });
    await controller.resumeDispatch();
    expect(resources.dispatchWrites).toEqual([{ body: { schema_version: 1, dispatch: "running" }, revision: 4 }]);
    expect(controller.store.get().queue.dispatch).toBe("running");
    controller.dispose();
  });

  it("a detection that finishes after the person chose or planned never changes the profile", async () => {
    const { api, controller } = make();
    controller.edit({ profile: "cpu" });
    api.diag = diagnostics("completed", "cuda");
    await controller.loadDiagnostics();
    expect(controller.store.get().choice.profile).toBe("cpu");
    controller.setMode("standard");
    await controller.createPlan();
    api.diag = diagnostics("completed", "cpu");
    await controller.loadDiagnostics();
    expect(controller.store.get().plan.plan).not.toBeNull();
    // UX-033: the explicit profile survives the switch to the standard setup (it is not re-detected).
    expect(controller.store.get().choice.profile).toBe("cpu");
  });

  it("failure → retry sends one new intent; an unknown action outcome re-reads instead of resending", async () => {
    const { api, controller } = make();
    await controller.createPlan();
    await controller.confirmAndStart();
    api.ops = [operation("failed", { error: { code: "smoke_failed", stepId: "verify" } })];
    await controller.poll();
    api.actResult = operation("queued", { id: "setup_" + "cd".repeat(16), retryOf: OP });
    await controller.act("retry");
    expect(controller.store.get().operation?.retryOf).toBe(OP);
    api.actResult = new ApiError({ kind: "timeout", outcomeUnknown: true });
    api.list = [operation("running", { id: "setup_" + "cd".repeat(16), createdAt: "2026-11-25T01:00:00Z" })];
    await controller.act("cancel");
    expect(api.calls.filter((c) => c === "act:cancel")).toHaveLength(1);
    expect(api.calls).toContain("list");
    expect(controller.store.get().operation?.status).toBe("running");
  });

  it("recovers the newest unfinished operation after a reload", async () => {
    const { api, controller } = make();
    api.list = [
      operation("succeeded", { id: "setup_" + "11".repeat(16), createdAt: "2026-11-25T03:00:00Z" }),
      operation("waiting_user", { id: "setup_" + "22".repeat(16), createdAt: "2026-11-25T01:00:00Z", waitingReason: "credential_required" }),
      operation("interrupted", { id: "setup_" + "33".repeat(16), createdAt: "2026-11-25T02:00:00Z" }),
    ];
    await controller.recover();
    expect(controller.store.get().operation?.id).toBe("setup_" + "33".repeat(16));
    controller.dispose();
  });

  it("an unknown plan outcome is retried with the same intent; a changed choice gets a new one", async () => {
    const { api, controller } = make();
    api.planResult = new ApiError({ kind: "network", outcomeUnknown: true });
    await controller.createPlan();
    expect(controller.store.get().plan.unknown).toBe(true);
    api.planResult = plan();
    await controller.createPlan();
    expect(api.intents[0]!.key).toBe(api.intents[1]!.key);
    controller.edit({ profile: "cpu" });
    await controller.createPlan();
    expect(api.intents[2]!.key).not.toBe(api.intents[1]!.key);
  });

  it("verifies the selected Preset only when the new path can run it", async () => {
    const preset: PresetV1 = { id: "pre_s", revision: 2, name: "s", settings: defaultSettings("kotoba-whisper-v2.0") };
    const { api, controller } = make({ preset, policy: null });
    expect(await controller.prepareVerification("cpu")).toBe(true);
    const body = api.intents[0]!.body;
    expect(body.model_refs).toEqual(["faster-whisper:kotoba-whisper-v2.0"]);
    expect(body.verification_settings).toEqual(preset.settings);
    const withDiarization = defaultSettings("large-v3");
    (withDiarization.diarization as JsonObject).enabled = true;
    expect(verifyRefusal(withDiarization)).toBeNull();
    expect(verifyRefusal(defaultSettings("small"))).toBe("model_unsupported");
    expect(verifyRefusal(null)).toBe("no_preset");
  });

  it("#96 P1: checks and verifies the exact effective settings of a refused start, never the Preset", async () => {
    const preset: PresetV1 = { id: "pre_e", revision: 3, name: "e", settings: defaultSettings("large-v3-turbo") };
    const policy: PolicyV1 = { id: "pol_e", revision: 1, name: "p", mode: "auto", allowedProfileIds: ["cpu"], objective: "balanced", fallback: "none" };
    const { api, controller } = make({ preset, policy });
    const effective = defaultSettings("large-v3");
    (effective.diarization as JsonObject).enabled = true;
    (effective.output as JsonObject).formats = ["srt"];
    api.readinessResult = { state: "not_ready", reasonCodes: [], selected: null, candidates: [] };
    await controller.checkReadiness(effective);
    expect(api.intents.at(-1)!.body.settings).toEqual(effective);
    expect(controller.store.get().readiness.key).toBe(scopeKey(effective, policy));
    expect(scopeKey(effective, policy)).not.toBe(scopeKey(preset.settings, policy));
    expect(await controller.prepareVerification("cpu", effective)).toBe(true);
    const body = api.intents.at(-1)!.body;
    expect(body.verification_settings).toEqual(effective);
    expect(body.model_refs).toEqual(["faster-whisper:large-v3", DIARIZATION_REF]);
    expect(body.diarization_enabled).toBe(true);
    expect("apply_defaults" in body).toBe(false);
    expect(api.calls).not.toContain("start");
    // later edits of the caller's object never change what is being verified
    (effective.asr as JsonObject).model = "small";
    expect((controller.verificationTarget()!.asr as JsonObject).model).toBe("large-v3");
    // leaving verify mode forgets the target
    controller.setMode("standard");
    expect(controller.verificationTarget()).toBeNull();
  });

  it("#96 P1: an effective setting that cannot be verified is refused before any plan", async () => {
    const policy: PolicyV1 = { id: "pol_e", revision: 1, name: "p", mode: "auto", allowedProfileIds: ["cpu"], objective: "balanced", fallback: "none" };
    const { api, controller } = make({ preset: null, policy });
    const auto = defaultSettings("large-v3");
    (auto.asr as JsonObject).backend = "auto";
    expect(await controller.prepareVerification("cpu", auto)).toBe(false);
    expect(api.calls).not.toContain("createPlan");
  });

  it("#96 P1: after the verification succeeds the same effective settings are asked again (no submit)", async () => {
    const preset: PresetV1 = { id: "pre_e", revision: 3, name: "e", settings: defaultSettings("large-v3-turbo") };
    const policy: PolicyV1 = { id: "pol_e", revision: 1, name: "p", mode: "auto", allowedProfileIds: ["cpu"], objective: "balanced", fallback: "none" };
    const { api, controller } = make({ preset, policy });
    const effective = defaultSettings("large-v3");
    api.defaultsState = "not_applicable"; // a re-verification plan never creates defaults
    await controller.prepareVerification("cpu", effective);
    await controller.confirmAndStart();
    api.ops = [operation("succeeded")];
    await controller.poll();
    const asked = api.intents.filter((i) => i.key === "readiness-body-000000").at(-1)!.body;
    expect(asked.settings).toEqual(effective);
    expect(controller.store.get().readiness.key).toBe(scopeKey(effective, policy));
    controller.dispose();
  });

  it("#96 review: a verification of a start's settings ends with its discarded plan; Setup plans its own choice again", async () => {
    const policy: PolicyV1 = { id: "pol_e", revision: 1, name: "p", mode: "auto", allowedProfileIds: ["cpu"], objective: "balanced", fallback: "none" };
    const { api, controller } = make({ preset: null, policy });
    await controller.prepareVerification("cpu", defaultSettings("large-v3"));
    await controller.discardPlan();
    expect(controller.verificationTarget()).toBeNull();
    expect(controller.store.get().mode).toBe("standard");
    // a failed plan leaves it behind until Setup opens
    api.planResult = new ApiError({ kind: "network", outcomeUnknown: false });
    await controller.prepareVerification("cpu", defaultSettings("large-v3"));
    expect(controller.verificationTarget()).not.toBeNull();
    controller.leaveScopedVerification();
    expect(controller.verificationTarget()).toBeNull();
    expect(controller.store.get().mode).toBe("standard");
  });

  it("UX-033: explicit models, main model and diarization survive standard <-> custom round trips", async () => {
    const { api, controller } = make();
    controller.setMode("custom");
    controller.edit({ models: ["small", "large-v3"], primary: "large-v3", diarization: true });
    controller.setMode("standard");
    controller.setMode("custom");
    expect(controller.store.get().choice).toMatchObject({ models: ["small", "large-v3"], primary: "large-v3", diarization: true });
    controller.setMode("standard");
    expect(controller.store.get().choice).toMatchObject({ primary: "large-v3", diarization: true });
    expect(controller.store.get().plan.plan).toBeNull(); // a mode change still voids the plan
    expect(api.calls).not.toContain("start");
  });

  it("UX-033: without an explicit choice the standard setup still follows the recommendation", async () => {
    const { api, controller } = make();
    api.diag = diagnostics("completed", "cuda");
    await controller.loadDiagnostics();
    controller.setMode("custom");
    controller.setMode("standard");
    expect(controller.store.get().choice).toMatchObject({ profile: "cuda", models: ["large-v3-turbo"], primary: "large-v3-turbo" });
  });

  it("#96 review: a model chosen in the standard setup is never replaced by a later detection", async () => {
    const { api, controller } = make();
    controller.edit({ primary: "large-v3", models: ["large-v3"] });
    api.diag = diagnostics("completed", "cuda");
    await controller.loadDiagnostics();
    expect(controller.store.get().choice).toMatchObject({ primary: "large-v3", models: ["large-v3"] });
  });

  it("plans Intel Vulkan or OpenVINO and freezes speaker options in the verified preset", () => {
    const choice = {
      profile: "intel", models: ["base"], primary: "base", variant: "openvino_vulkan",
      diarization: true, diarizationDevice: "xpu", numSpeakers: 2, agreementAccepted: true,
    } as const;
    const selection = { ...choice, models: [...choice.models] };
    const settings = defaultSettings(selection.primary, selection);
    const body = planRequest(selection, settings, true);
    expect(body.model_refs).toEqual([
      "whisper-cpp:base", "whisper-cpp-vad:silero-v6.2.0", "pyannote:pyannote/speaker-diarization-community-1",
    ]);
    expect(settings.asr).toMatchObject({ backend: "whisper-cpp", whisper_cpp: { variant: "openvino_vulkan" } });
    expect(settings.diarization).toMatchObject({ enabled: true, device_preference: "xpu", num_speakers: 2 });
    expect(body.apply_defaults).toBe(true);
  });

  it("planRequest never carries a path or token", () => {
    const body = planRequest({ profile: "cpu", models: ["large-v3-turbo"], primary: "large-v3-turbo", diarization: false, agreementAccepted: false }, defaultSettings("large-v3-turbo"));
    expect(JSON.stringify(body)).not.toMatch(/hf_|[A-Za-z]:\\|\/home\//);
  });
});

describe("SetupController failure report (#101)", () => {
  const ATT2 = "att_" + "b".repeat(32);

  it("loads the report of the newest attempt only on request (GET only, no action)", async () => {
    const { api, controller } = make();
    controller.store.patch({ operation: operation("failed", { error: { code: "smoke_failed", stepId: "verify" }, attempts: [{ id: ATT, number: 1 }, { id: ATT2, number: 2 }] }) });
    expect(api.calls).not.toContain("getReport");
    await controller.loadReport();
    expect(api.reports).toEqual([{ id: OP, attempt: ATT2 }]);
    const report = controller.store.get().report;
    expect(report.phase).toBe("done");
    expect(report.key).toBe(`${OP}:${ATT2}`);
    expect(report.data?.failure?.childOutcome).toBe("backend_unavailable");
    expect(api.calls.filter((c) => !["getReport"].includes(c))).toEqual([]);
    controller.dispose();
  });

  it("drops a late answer for an attempt that is no longer shown", async () => {
    const { api, controller } = make();
    let release!: () => void;
    api.reportWait = new Promise((resolve) => (release = resolve));
    controller.store.patch({ operation: operation("failed", { attempts: [{ id: ATT, number: 1 }] }) });
    const pending = controller.loadReport();
    // A retry created the next attempt while the first answer was on the way.
    controller.store.patch({ operation: operation("running", { attempts: [{ id: ATT, number: 1 }, { id: ATT2, number: 2 }] }) });
    release();
    await pending;
    expect(controller.store.get().report.data).toBeNull();
    expect(reportKey(controller.store.get().operation)).toBe(`${OP}:${ATT2}`);
    controller.dispose();
  });

  it("keeps a load failure visible and can load again; dismiss clears it", async () => {
    const { api, controller } = make();
    api.reportFails = 1;
    controller.store.patch({ operation: operation("failed", {}) });
    await controller.loadReport();
    expect(controller.store.get().report.phase).toBe("error");
    expect(controller.store.get().report.error?.code).toBe("store_unavailable");
    await controller.loadReport();
    expect(controller.store.get().report.phase).toBe("done");
    controller.dismissResult();
    expect(controller.store.get().report).toEqual({ phase: "idle", data: null, error: null, key: null });
    controller.dispose();
  });
});

describe("goesHomeAfterDone (UX-028)", () => {
  it("only a succeeded, non-verification setup leads home", () => {
    expect(goesHomeAfterDone(operation("succeeded"), "standard")).toBe(true);
    expect(goesHomeAfterDone(operation("succeeded"), "custom")).toBe(true);
    expect(goesHomeAfterDone(operation("succeeded"), "verify")).toBe(false);
    for (const status of ["failed", "cancelled", "interrupted", "running", "queued", "waiting_user", "cancelling"]) {
      expect(goesHomeAfterDone(operation(status), "standard")).toBe(false);
    }
    expect(goesHomeAfterDone(null, "standard")).toBe(false);
  });
});

describe("UX-007 whisper.cpp model choices", () => {
  const native = (model: string, variant: "vulkan" | "openvino" = "vulkan") =>
    defaultSettings(model, { ...initialChoice("intel"), primary: model, models: [model], variant });

  it("offers every multilingual quantization, keeps the earlier two and the default", () => {
    for (const m of ["base", "large-v3-turbo-q5_0", "small-q8_0", "medium", "medium-q5_0", "large-v3", "large-v3-q5_0", "large-v3-turbo", "large-v3-turbo-q8_0"]) {
      expect(NATIVE_MODELS).toContain(m);
    }
    expect(NATIVE_MODELS.some((m) => m.includes(".en") || m.startsWith("large-v1") || m.startsWith("large-v2"))).toBe(false);
    expect(new Set(NATIVE_MODELS).size).toBe(NATIVE_MODELS.length);
    expect(NATIVE_RECOMMENDED).toEqual(["base", "medium-q5_0", "large-v3", "large-v3-q5_0", "large-v3-turbo", "large-v3-turbo-q5_0"]);
    expect(initialChoice("intel").primary).toBe("base");
    expect(initialChoice("vulkan").primary).toBe("base");
    expect(nativeModel("large-v3-turbo-q8_0")).toMatchObject({ family: "large-v3-turbo", quantization: "q8_0" });
    expect(nativeModel("medium.en")).toBeNull();
  });

  it("verifies a new native model but still refuses unknown, English-only or engine-mismatched ids", () => {
    expect(verifyRefusal(native("medium-q5_0"))).toBeNull();
    expect(verifyRefusal(native("large-v3-turbo", "openvino"))).toBeNull();
    expect(verifyRefusal(native("medium.en"))).toBe("model_unsupported");
    expect(verifyRefusal(native("large-v3-q8_0"))).toBe("model_unsupported");
    // A faster-whisper id is not a GGML id, and the worker list is unchanged.
    expect(verifyRefusal(native("kotoba-whisper-v2.0"))).toBe("model_unsupported");
    expect(WORKER_MODELS).toEqual(["large-v3-turbo", "large-v3", "kotoba-whisper-v2.0"]);
  });

  it("keeps a custom selection within the plan's ref limit and switches engines to the native default", () => {
    // The largest custom selection plus diarization (and the VAD of a native setup) still fits.
    const full = (profile: "intel" | "cpu", models: readonly string[]) => {
      const picked = models.slice(0, maxChosenModels(profile));
      const choice = { ...initialChoice(profile), models: [...picked], primary: picked[0]!, diarization: true };
      return planRequest(choice, defaultSettings(choice.primary, choice)).model_refs as string[];
    };
    expect(full("intel", NATIVE_MODELS)).toHaveLength(MAX_MODEL_REFS);
    expect(full("intel", NATIVE_MODELS)).toContain("whisper-cpp-vad:silero-v6.2.0");
    expect(full("cpu", ["large-v3-turbo", "large-v3", "kotoba-whisper-v2.0", "medium", "small", "base", "tiny"]).length).toBeLessThanOrEqual(MAX_MODEL_REFS);
    expect(defaultModelFor("whisper-cpp")).toBe("base");
    expect(defaultModelFor("faster-whisper")).toBe("large-v3-turbo");
  });

  it("plans exactly the chosen models with the primary first and its verification", async () => {
    const { api, controller } = make();
    api.diag = { ...diagnostics(), recommendation: { profile: "intel", reasonCodes: ["intel_adapter_detected"], confident: false } };
    await controller.redetect(false);
    controller.edit({ models: ["small-q8_0", "large-v3-turbo-q8_0"], primary: "large-v3-turbo-q8_0" });
    expect(await controller.createPlan()).toBe(true);
    const body = api.intents[0]!.body;
    expect(body.model_refs).toEqual(["whisper-cpp:large-v3-turbo-q8_0", "whisper-cpp:small-q8_0", "whisper-cpp-vad:silero-v6.2.0"]);
    expect((body.verification_settings as JsonObject).asr).toMatchObject({ backend: "whisper-cpp", model: "large-v3-turbo-q8_0" });
    expect(api.calls).not.toContain("start");
    controller.dispose();
  });
});

describe("#126 one chosen GPU on a host with several NVIDIA GPUs", () => {
  const REF_A = "gpu-" + "a".repeat(24);
  const REF_B = "gpu-" + "b".repeat(24);
  function twoGpus(): Diagnostics {
    return {
      ...diagnostics(),
      runtime: {
        profile: "cuda",
        reasonCode: null,
        ctranslate2Cuda: true,
        torchCuda: true,
        cudaDeviceCount: 3,
        cudaDevices: [
          { index: 0, ref: REF_B, name: "NVIDIA Synthetic B", memoryBytes: 2 * 1024 ** 3, selectable: true },
          { index: 1, ref: REF_A, name: "NVIDIA Synthetic A", memoryBytes: 8 * 1024 ** 3, selectable: true },
          { index: 2, ref: null, name: null, memoryBytes: null, selectable: false },
        ],
        attempts: 1,
      },
      recommendation: { profile: "cuda", reasonCodes: ["runtime_cuda_confirmed", "cuda_selection_required"], confident: true },
    };
  }

  it("never plans a CUDA setup until one attested GPU was chosen, then sends only its reference and label", async () => {
    const { api, controller } = make();
    api.diag = twoGpus();
    await controller.loadDiagnostics();
    controller.edit({ profile: "cuda" });
    expect(await controller.createPlan()).toBe(false);
    expect(api.calls).not.toContain("createPlan");
    controller.edit({ cudaDevice: { ref: REF_A, name: "NVIDIA Synthetic A", memoryBytes: 8 * 1024 ** 3 } });
    expect(await controller.createPlan()).toBe(true);
    expect(api.intents[0]!.body.cuda_device).toEqual({ ref: REF_A, name: "NVIDIA Synthetic A", memory_bytes: 8 * 1024 ** 3 });
    // a later detection that no longer offers the chosen GPU drops the choice
    await controller.discardPlan();
    api.diag = { ...twoGpus(), runtime: { ...twoGpus().runtime!, cudaDevices: twoGpus().runtime!.cudaDevices!.filter((c) => c.ref !== REF_A) } };
    await controller.loadDiagnostics();
    expect(controller.store.get().choice.cudaDevice).toBeNull();
  });

  it("a single GPU or the CPU keeps the earlier request (no GPU field)", async () => {
    const one = planRequest({ ...initialChoice("cuda"), cudaDevice: null }, defaultSettings("large-v3-turbo"));
    expect("cuda_device" in one).toBe(false);
    const cpu = planRequest({ ...initialChoice("cpu"), cudaDevice: { ref: REF_A, name: "A", memoryBytes: null } }, defaultSettings("large-v3-turbo"));
    expect("cuda_device" in cpu).toBe(false);
  });

  it("a re-verification is for the selected Policy's GPU", async () => {
    const preset: PresetV1 = { id: "pre_g", revision: 1, name: "g", settings: defaultSettings("large-v3-turbo") };
    const policy: PolicyV1 = {
      id: "pol_g", revision: 1, name: "p", mode: "auto", allowedProfileIds: ["cuda"], objective: "balanced", fallback: "none",
      cudaDevice: { ref: REF_B, name: "NVIDIA Synthetic B", memoryBytes: null },
    };
    const { api, controller } = make({ preset, policy });
    api.diag = twoGpus();
    await controller.loadDiagnostics();
    expect(await controller.prepareVerification("cuda")).toBe(true);
    expect(api.intents.at(-1)!.body.cuda_device).toEqual({ ref: REF_B, name: "NVIDIA Synthetic B", memory_bytes: null });
  });
});

describe("#146 S3-07 re-verification offers the selected profile's own route", () => {
  const cand = (profileId: string, recipeId: string, device: string, verifiable = true) => ({
    recipeId,
    profileId,
    modelId: "m",
    device,
    runnable: "blocked" as const,
    issues: [],
    workerIssues: [],
    verifiable,
  });
  const fw = (formats: string[]) => ({ ...defaultSettings("small"), output: { ...(defaultSettings("small").output as JsonObject), formats } }) as JsonObject;
  const native = (variant: "vulkan" | "openvino") => defaultSettings("base", { ...initialChoice("intel"), primary: "base", models: ["base"], variant });

  it("mirrors the planner's recipe choice", () => {
    expect(verificationRecipe("cuda", fw(["srt"]))).toBe("fw-cuda");
    expect(verificationRecipe("cpu", fw(["srt"]))).toBe("fw-cpu");
    expect(verificationRecipe("intel", fw(["srt"]))).toBeNull();
    expect(verificationRecipe("intel", native("vulkan"))).toBe("wc-vulkan");
    expect(verificationRecipe("intel", native("openvino"))).toBe("wc-ov");
    expect(verificationRecipe("vulkan", native("openvino"))).toBeNull();
  });

  it("never offers a CPU candidate listed before the CUDA one (VTT/TXT added)", () => {
    const settings = fw(["srt", "vtt", "txt"]);
    const cpuFirst = [cand("cuda", "fw-cpu", "cpu"), cand("cuda", "fw-cuda", "cuda")];
    expect(verificationCandidate(cpuFirst, settings)).toMatchObject({ recipeId: "fw-cuda", device: "cuda" });
    // The CUDA route cannot be verified: nothing is offered (Setup instead), not the CPU one.
    const cudaBlocked = [cand("cuda", "fw-cpu", "cpu"), cand("cuda", "fw-cuda", "cuda", false)];
    expect(verificationCandidate(cudaBlocked, settings)).toBeNull();
  });

  it("offers the Vulkan route on Intel, not a CPU candidate", () => {
    const list = [cand("intel", "fw-cpu", "cpu"), cand("intel", "wc-vulkan", "gpu")];
    expect(verificationCandidate(list, native("vulkan"))).toMatchObject({ recipeId: "wc-vulkan", device: "gpu" });
    expect(verificationCandidate(list, null)).toBeNull();
  });
});
