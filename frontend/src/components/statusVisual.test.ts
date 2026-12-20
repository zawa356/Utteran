import { describe, expect, it } from "vitest";
import { JOB_STATUS_VISUAL, jobStatusVisual } from "./statusVisual";

describe("job status visual (H1-14)", () => {
  it("covers every B7 status with an icon", () => {
    for (const [status, v] of Object.entries(JOB_STATUS_VISUAL)) expect(v.icon, status).toBeTruthy();
    expect(Object.keys(JOB_STATUS_VISUAL)).toHaveLength(10);
  });
  it("uses one cancel look, distinct from cancelling", () => {
    expect(jobStatusVisual("cancelled")).toEqual({ icon: expect.any(String), color: "secondary" });
    expect(jobStatusVisual("cancelled").icon).not.toBe(jobStatusVisual("cancelling").icon);
  });
  it("shows an unknown status neutrally, never as a known state (also for prototype keys)", () => {
    for (const s of ["nonsense", "toString", "__proto__"]) {
      expect(jobStatusVisual(s).color).toBeUndefined();
      expect(jobStatusVisual(s)).toEqual(jobStatusVisual("also-unknown"));
    }
  });
});
