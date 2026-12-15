import { describe, expect, it } from "vitest";
import { json, scriptedFetch } from "../test/fakeFetch";
import { createHttpClient } from "./http";
import { createSetupApi } from "./setup";
import { createV1ResourcesApi } from "./v1Resources";

// H1-05: the GUI may only learn a fixed relative log name for the attempt it asked about.
const JOB = `job_${"a".repeat(32)}`;
const ATTEMPT = `att_${"b".repeat(32)}`;
const OTHER_ATTEMPT = `att_${"c".repeat(32)}`;
const SETUP = `setup_${"d".repeat(32)}`;

const jobReply = (over: Record<string, unknown> = {}) =>
  json(200, { schema_version: 1, job_id: JOB, attempt_id: ATTEMPT, file: "app.log.2", opened: true, worker_recorded: true, reason: "found", ...over });

describe("job log folder", () => {
  it("returns the fixed file name for the requested attempt", async () => {
    const fetch = scriptedFetch([jobReply()]);
    const api = createV1ResourcesApi(createHttpClient({ fetch }));
    await expect(api.openJobLogFolder(JOB, ATTEMPT)).resolves.toEqual({ jobId: JOB, attemptId: ATTEMPT, file: "app.log.2", opened: true, workerRecorded: true, reason: "found" });
    expect(fetch.calls[0]?.url).toBe(`/api/v1/jobs/${JOB}/log-folder?attempt_id=${ATTEMPT}`);
    expect(fetch.calls[0]?.init.method).toBe("POST");
  });

  it("keeps an honest missing state", async () => {
    const api = createV1ResourcesApi(createHttpClient({ fetch: scriptedFetch([jobReply({ file: null, opened: false, worker_recorded: false })]) }));
    await expect(api.openJobLogFolder(JOB, ATTEMPT)).resolves.toMatchObject({ file: null, opened: false, workerRecorded: false });
  });

  it.each([
    ["a path", { file: "../app.log" }],
    ["an absolute path", { file: "/var/log/app.log" }],
    ["an unknown rotation", { file: "app.log.6" }],
    ["another attempt", { attempt_id: OTHER_ATTEMPT }],
    ["an unknown reason", { reason: "somewhere" }],
    ["a non-string reason", { reason: 3 }],
    ["another job", { job_id: `job_${"e".repeat(32)}` }],
  ])("rejects %s", async (_label, over) => {
    const api = createV1ResourcesApi(createHttpClient({ fetch: scriptedFetch([jobReply(over)]) }));
    await expect(api.openJobLogFolder(JOB, ATTEMPT)).rejects.toThrow();
  });

  it.each(["found", "log_in_other_location", "expired", "not_recorded", "unknown"])("accepts reason %s", async (reason) => {
    const api = createV1ResourcesApi(createHttpClient({ fetch: scriptedFetch([jobReply({ reason })]) }));
    await expect(api.openJobLogFolder(JOB, ATTEMPT)).resolves.toMatchObject({ reason });
  });

  it("treats an absent reason as unknown", async () => {
    const body = { schema_version: 1, job_id: JOB, attempt_id: ATTEMPT, file: null, opened: false, worker_recorded: false };
    const api = createV1ResourcesApi(createHttpClient({ fetch: scriptedFetch([json(200, body)]) }));
    await expect(api.openJobLogFolder(JOB, ATTEMPT)).resolves.toMatchObject({ reason: "unknown" });
  });

  it("never sends a malformed attempt id", async () => {
    const fetch = scriptedFetch([]);
    const api = createV1ResourcesApi(createHttpClient({ fetch }));
    await expect(api.openJobLogFolder(JOB, "att_../x")).rejects.toThrow();
    expect(fetch.calls).toHaveLength(0);
  });
});

describe("setup log folder", () => {
  const reply = (file: unknown) => json(200, { schema_version: 1, file });

  it.each([`logs/setup/${SETUP}.jsonl`, `logs/setup/${SETUP}.1.jsonl`])("accepts %s", async (file) => {
    const fetch = scriptedFetch([reply(file)]);
    await expect(createSetupApi(createHttpClient({ fetch })).openLogFolder(SETUP, ATTEMPT)).resolves.toBe(file);
    expect(fetch.calls[0]?.url).toBe(`/api/v1/setup-operations/${SETUP}/log-folder?attempt_id=${ATTEMPT}`);
  });

  it.each([
    ["another operation", `logs/setup/setup_${"f".repeat(32)}.jsonl`],
    ["a traversal", `logs/setup/../${SETUP}.jsonl`],
    ["an older rotation", `logs/setup/${SETUP}.2.jsonl`],
  ])("rejects %s", async (_label, file) => {
    await expect(createSetupApi(createHttpClient({ fetch: scriptedFetch([reply(file)]) })).openLogFolder(SETUP, ATTEMPT)).rejects.toThrow();
  });
});
