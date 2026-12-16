import { describe, expect, it } from "vitest";
import type { FetchLike } from "../../api/http";
import { createFakeHost } from "../../host/fake";
import { json } from "../../test/fakeFetch";
import { fakeV1Server, V1_POLICY, V1_PRESET } from "../../test/v1Server";
import { createCore } from "../core";
import { parentFolder, resolveOutput } from "./outputFolder";

const posix = (...parts: string[]) => ["", ...parts].join("/");
const win = (...parts: string[]) => ["C:", ...parts].join("\\");

describe("UX-029 parentFolder / resolveOutput", () => {
  it("cuts the folder of an absolute input path and keeps roots; unknown stays null", () => {
    expect(parentFolder(posix("synthetic", "a", "x.wav"))).toBe(posix("synthetic", "a"));
    expect(parentFolder("/x.wav")).toBe("/");
    expect(parentFolder(win("synthetic", "x.wav"))).toBe(win("synthetic"));
    expect(parentFolder("C:\\x.wav")).toBe("C:\\");
    expect(parentFolder("C:/synthetic/x.wav")).toBe("C:/synthetic");
    // Owner review P2: on POSIX a backslash is part of the file name, never a separator.
    expect(parentFolder("/synthetic/audio/a\\b.wav")).toBe("/synthetic/audio");
    expect(parentFolder("\\\\server\\share\\x.wav")).toBe("\\\\server\\share");
    expect(parentFolder("x.wav")).toBeNull();
    expect(parentFolder(posix("synthetic", ""))).toBeNull();
    expect(parentFolder("")).toBeNull();
  });

  it("precedence: per-file > common > input folder", () => {
    const input = posix("synthetic", "in", "x.wav");
    const inherit = { inputPath: input, output: { kind: "inherit" } as const };
    expect(resolveOutput({ inputPath: input, output: { kind: "custom", path: "/p" } }, "/c")).toEqual({ dir: "/p", source: "row" });
    expect(resolveOutput(inherit, "/c")).toEqual({ dir: "/c", source: "common" });
    expect(resolveOutput(inherit, "")).toEqual({ dir: posix("synthetic", "in"), source: "input" });
    expect(resolveOutput({ inputPath: "rel.wav", output: { kind: "inherit" } }, "")).toEqual({ dir: "", source: "none" });
  });
});

const SAVED = posix("synthetic", "saved");
const media = (dir: string, name: string) => posix("synthetic", dir, name);

async function ready(savedDefault: string) {
  const v1 = fakeV1Server();
  const fetch: FetchLike = async (url, init) => {
    const path = new URL(url, "http://x").pathname;
    if (path.startsWith("/api/v1/")) return v1.fetch(url, init);
    if (path === "/api/settings") return json(200, { theme: "system", language: "ja", default_profile: null, default_output_dir: savedDefault });
    if (path === "/api/environment") return json(503, { detail: "synthetic" });
    throw new Error(`unexpected ${init.method} ${url}`);
  };
  const host = createFakeHost();
  const core = createCore({ fetch, host, apiMode: "v1-dev" });
  await core.start();
  await core.v1!.library.select("preset", V1_PRESET);
  await core.v1!.library.select("policy", V1_POLICY);
  const add = async (path: string) => {
    host.nextPick = path;
    await core.inputs.pick(host);
  };
  return { core, host, add, single: core.v1!.job, batch: core.v1!.batch };
}

describe("UX-029 default output folder in v1 (Normal single job, Expert batch)", () => {
  it("Normal: no common folder -> the input's folder; replacing the input follows it", async () => {
    const { core, add, single } = await ready("");
    await add(media("one", "a.wav"));
    expect(single.evaluate().outputDir).toBe(posix("synthetic", "one"));
    expect(single.evaluate().session).not.toBeNull();
    await add(media("two", "b.wav"));
    core.inputs.setPrimary(core.inputs.store.get().rows[1]!.clientFileId);
    const ev = single.evaluate();
    expect(ev.outputDir).toBe(posix("synthetic", "two"));
    expect((ev.session as { files: { output_dir: string }[] }).files[0]!.output_dir).toBe(posix("synthetic", "two"));
  });

  it("a saved common setting beats the input's folder; a typed common too", async () => {
    const { core, add, single } = await ready(SAVED);
    await add(media("one", "a.wav"));
    expect(single.evaluate().outputDir).toBe(SAVED);
    core.transcription.edit({ outputDir: posix("synthetic", "typed") });
    expect(single.evaluate().outputDir).toBe(posix("synthetic", "typed"));
  });

  it("a manual per-file choice survives and beats the common one; reset returns to the automatic value", async () => {
    const { core, add, single } = await ready("");
    await add(media("one", "a.wav"));
    const id = core.inputs.store.get().rows[0]!.clientFileId;
    core.inputs.setRowOutput([id], { kind: "custom", path: posix("synthetic", "manual") });
    expect(single.evaluate().outputDir).toBe(posix("synthetic", "manual"));
    core.transcription.edit({ outputDir: posix("synthetic", "common") });
    expect(single.evaluate().outputDir).toBe(posix("synthetic", "manual"));
    core.inputs.setRowOutput([id], { kind: "inherit" });
    core.transcription.edit({ outputDir: "" });
    expect(single.evaluate().outputDir).toBe(posix("synthetic", "one"));
  });

  it("Expert batch: different parents each get their own folder; manual and common rules apply per row", async () => {
    const { core, add, batch } = await ready("");
    await add(media("one", "a.wav"));
    await add(media("two", "b.wav"));
    await add(media("three", "c.wav"));
    core.inputs.selectAll();
    const dirs = () => batch.evaluate().files.map((f) => f.outputDir);
    expect(dirs()).toEqual([posix("synthetic", "one"), posix("synthetic", "two"), posix("synthetic", "three")]);
    const rows = core.inputs.store.get().rows;
    core.inputs.setRowOutput([rows[1]!.clientFileId], { kind: "custom", path: posix("synthetic", "manual") });
    expect(dirs()).toEqual([posix("synthetic", "one"), posix("synthetic", "manual"), posix("synthetic", "three")]);
    core.transcription.edit({ outputDir: SAVED });
    expect(dirs()).toEqual([SAVED, posix("synthetic", "manual"), SAVED]);
  });

  it("an input whose folder is not knowable keeps the old behaviour (output issue, nothing sent)", async () => {
    const { core, add, single } = await ready("");
    await add(media("one", "a.wav"));
    core.inputs.store.patch({ rows: core.inputs.store.get().rows.map((r) => ({ ...r, inputPath: "rel.wav" })) });
    expect(single.evaluate().issues.map((i) => i.field)).toContain("output");
  });
});
