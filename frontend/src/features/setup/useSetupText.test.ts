import { describe, expect, it } from "vitest";
import { formatLocalWithUtcOffset } from "./useSetupText";

function expectedOffset(d: Date): string {
  const off = -d.getTimezoneOffset();
  const a = Math.abs(off);
  return `UTC${off < 0 ? "-" : "+"}${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")}`;
}

describe("formatLocalWithUtcOffset (UX-031/032)", () => {
  it("shows local time with its UTC offset", () => {
    const iso = "2026-12-16T01:00:00Z";
    const d = new Date(iso);
    const p = (n: number) => String(n).padStart(2, "0");
    const local = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    expect(formatLocalWithUtcOffset(iso)).toBe(`${local} (${expectedOffset(d)})`);
  });
  it("keeps unparseable input visible", () => {
    expect(formatLocalWithUtcOffset("not a time")).toBe("not a time");
  });
});
