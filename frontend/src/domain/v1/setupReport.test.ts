import { describe, expect, it } from "vitest";
import { parseReport, parseOperation } from "../../api/setup";
import { causeKeys, reportText } from "./setupReport";

const OP = "setup_" + "ab".repeat(16);
const ATT = "att_" + "c".repeat(32);

function wire(failure: Record<string, unknown> | null = {}): Record<string, unknown> {
  return {
    schema_version: 1,
    operation_id: OP,
    revision: 4,
    profile_kind: "intel",
    status: "failed",
    attempt_id: ATT,
    attempt_number: 1,
    attempts: [{ id: ATT, number: 1 }],
    started_at: "2026-11-30T00:00:00Z",
    ended_at: "2026-11-30T00:00:09Z",
    duration_ms: 9000,
    failure:
      failure === null
        ? null
        : {
            step_id: "verify",
            step_kind: "capability_smoke",
            cause: "smoke_outcome",
            error_code: "smoke_failed",
            reason_code: "smoke_failed",
            child_outcome: "inference_failed",
            evidence: "invalidated",
            stage: "diarization_inference",
            exit_code: -9,
            exit_observed: "exited",
            exception_types: ["RuntimeError"],
            detail: "failed on <path>",
            issues: [],
            output_summary: ["error: one", "error: two"],
            ...failure,
          },
    steps: [{ step_id: "verify", kind: "capability_smoke", target: "whisper-cpp:base", status: "failed", reason_code: "smoke_failed", exit_code: 0, started_at: null, ended_at: null, duration_ms: null }],
    execution: { engine: "whisper-cpp", variant: "vulkan", device_index: 0, vad: true, diarization_device: null },
    stages: [{ name: "diarization_inference", status: "failed", duration_ms: 50 }],
    log: { state: "available", file: `logs/setup/${OP}.jsonl`, debug: false, write_failures: 0, invalid_records: 0 },
    generated_at: "2026-11-30T00:00:10Z",
  };
}

describe("setup failure report (#101)", () => {
  it("parses the fixed DTO, including a negative (signal) exit code", () => {
    const r = parseReport(wire());
    expect(r.failure?.exitCode).toBe(-9);
    expect(r.failure?.stage).toBe("diarization_inference");
    expect(r.execution).toEqual({ engine: "whisper-cpp", variant: "vulkan", device_index: 0, vad: true, diarization_device: null });
  });

  it("refuses a malformed report instead of showing parts of it", () => {
    expect(() => parseReport({ ...wire(), attempt_id: "att_x" })).toThrow();
    expect(() => parseReport({ ...wire(), execution: { nested: { a: 1 } } })).toThrow();
    expect(() => parseReport({ ...wire({ exit_code: 1.5 }) })).toThrow();
  });

  it("copy text has the cause, ids and redacted lines but no absolute path or token", () => {
    const text = reportText(parseReport(wire()), "0.1.72");
    expect(text).toContain(`operation_id: ${OP}`);
    expect(text).toContain("child_outcome: inference_failed");
    expect(text).toContain("stage: diarization_inference");
    expect(text).toContain("exit: -9 (exited)");
    expect(text).toContain("output: error: two");
    expect(text).toContain(`file: <data folder>/logs/setup/${OP}.jsonl`);
    expect(text).not.toMatch(/[A-Za-z]:\\|\/home\/|hf_[A-Za-z0-9]/);
  });

  it("names the child's outcome first, an unknown one as unrecognized, and nothing on success", () => {
    expect(causeKeys(parseReport(wire()))).toEqual({ cause: "fs.outcome.inference_failed", hint: "fs.hint.inference_failed" });
    expect(causeKeys(parseReport(wire({ child_outcome: null, cause: "launch_failed" })))).toEqual({ cause: "fs.cause.launch_failed", hint: "fs.hint.launch_failed" });
    expect(causeKeys(parseReport(wire(null)))).toEqual({ cause: "fs.cause.unknown", hint: "fs.hint.default" });
  });

  it("an operation without attempts (older server) parses with an empty list", () => {
    const op = parseOperation({
      schema_version: 1, id: OP, revision: 1, plan_ref: { id: "plan_" + "d".repeat(32), revision: 1 }, profile_kind: "cpu", status: "queued", held: false,
      recovery_required: null, reason_code: "submitted", waiting_reason: null, attempt_number: null, steps: [], retry_of: null, error: null,
      created_at: "2026-11-30T00:00:00Z", updated_at: "2026-11-30T00:00:00Z",
    });
    expect(op.attempts).toEqual([]);
  });
});
