import { describe, expect, it } from "vitest";
import { parseDiagnostics } from "./setup";
import { parsePolicy } from "./v1Resources";

const REF = "gpu-" + "c".repeat(24);

function policy(extra: Record<string, unknown> = {}) {
  return {
    schema_version: 1, id: "pol_" + "1".repeat(32), revision: 1, name: "p", mode: "auto", fixed_candidate_id: null,
    allowed_profile_ids: ["cuda"], objective: "balanced", max_memory_bytes: null, fallback: "none",
    execution_deadline_seconds: null, ...extra,
  };
}

function diagnostics(devices: unknown) {
  return {
    schema_version: 1, generation: 1, phase: "completed", started_at: null, finished_at: null,
    os: { platform: "windows", venv_build_supported: true }, gpu: null, memory: null, disk: null, vcredist: null,
    runtime_phase: "completed", rerun_pending: false,
    runtime: {
      first_attempt: null, profile: "cuda", reason_code: null, ctranslate2_cuda: true, torch_cuda: true,
      torch_xpu: null, vulkan: null, openvino_gpu: null, cuda_device_count: 2, cuda_devices: devices, attempts: 1, probes: [],
    },
    recommendation: null,
  };
}

describe("#126 GPU choice wire shapes", () => {
  it("reads a Policy with and without its chosen GPU", () => {
    expect(parsePolicy(policy()).cudaDevice).toBeNull();
    expect(parsePolicy(policy({ cuda_device: { ref: REF, name: "NVIDIA Synthetic", memory_bytes: null } })).cudaDevice).toEqual({ ref: REF, name: "NVIDIA Synthetic", memoryBytes: null });
    expect(() => parsePolicy(policy({ cuda_device: { ref: "0123456789abcdef", name: "x", memory_bytes: null } }))).toThrow();
  });

  it("offers only attested GPUs; a reference without selectability is a shape error", () => {
    const parsed = parseDiagnostics(diagnostics([
      { index: 0, ref: REF, name: "NVIDIA Synthetic", memory_bytes: 1024, selectable: true },
      { index: 1, ref: null, name: null, memory_bytes: null, selectable: false },
    ]));
    expect(parsed.runtime?.cudaDevices?.map((d) => d.selectable)).toEqual([true, false]);
    expect(() => parseDiagnostics(diagnostics([{ index: 0, ref: REF, name: "x", memory_bytes: null, selectable: false }]))).toThrow();
  });
});
