import type { SetupReport } from "../../api/setup";

/**
 * #101: plain-text form of the private failure report for "Copy diagnostics".
 *
 * Language-neutral `key: value` lines so a maintainer can read it whatever the UI language.
 * Only fields the server already redacted and bounded are included; nothing is added here
 * (no URL, no local path - the log file is relative to the data folder - no settings body).
 */
export function reportText(report: SetupReport, appVersion: string | null = null): string {
  const lines: string[] = ["Utteran setup diagnostics (redacted)"];
  const add = (key: string, value: unknown) => {
    if (value === null || value === undefined || value === "" || (Array.isArray(value) && value.length === 0)) return;
    lines.push(`${key}: ${Array.isArray(value) ? value.join(", ") : String(value)}`);
  };
  add("app_version", appVersion);
  add("generated_at", report.generatedAt);
  add("operation_id", report.operationId);
  add("status", report.status);
  add("profile", report.profileKind);
  add("attempt", report.attemptNumber === null ? null : `${report.attemptNumber} (${report.attemptId ?? "-"})`);
  add("attempts", report.attempts.length);
  add("started_at", report.startedAt);
  add("ended_at", report.endedAt);
  add("duration_ms", report.durationMs);
  const f = report.failure;
  if (f) {
    lines.push("[failure]");
    add("step", f.stepId === null ? null : `${f.stepId} (${f.stepKind ?? "-"})`);
    add("cause", f.cause);
    add("error_code", f.errorCode);
    add("reason_code", f.reasonCode);
    add("child_outcome", f.childOutcome);
    add("evidence", f.evidence);
    add("stage", f.stage);
    add("exit", f.exitCode === null ? f.exitObserved : `${f.exitCode} (${f.exitObserved})`);
    add("exception_types", f.exceptionTypes);
    add("detail", f.detail);
    add("issues", f.issues);
    for (const line of f.outputSummary) lines.push(`output: ${line}`);
  }
  if (report.execution) {
    lines.push("[execution]");
    for (const [key, value] of Object.entries(report.execution)) add(key, value);
  }
  if (report.stages.length) {
    lines.push("[stages]");
    for (const s of report.stages) lines.push(`${s.name}: ${s.status} ${s.durationMs} ms`);
  }
  lines.push("[steps]");
  for (const s of report.steps) {
    const exit = s.exitCode === null ? "" : ` exit=${s.exitCode}`;
    const took = s.durationMs === null ? "" : ` ${s.durationMs} ms`;
    lines.push(`${s.stepId} ${s.kind}${s.target ? ` ${s.target}` : ""}: ${s.status}${s.reasonCode ? ` (${s.reasonCode})` : ""}${exit}${took}`);
  }
  lines.push("[log]");
  add("state", report.log.state);
  add("file", report.log.file === null ? null : `<data folder>/${report.log.file}`);
  add("debug", report.log.debug);
  if (report.log.writeFailures) add("write_failures", report.log.writeFailures);
  if (report.log.invalidRecords) add("invalid_records", report.log.invalidRecords);
  return lines.join("\n") + "\n";
}

/** Message key suffix for the known cause: the child's own outcome first, then the cause. */
export function causeKeys(report: SetupReport | null): { cause: string; hint: string } {
  const f = report?.failure ?? null;
  if (!f) return { cause: "fs.cause.unknown", hint: "fs.hint.default" };
  if (f.childOutcome && f.childOutcome !== "passed") return { cause: `fs.outcome.${f.childOutcome}`, hint: `fs.hint.${f.childOutcome}` };
  return { cause: `fs.cause.${f.cause}`, hint: `fs.hint.${f.cause}` };
}
