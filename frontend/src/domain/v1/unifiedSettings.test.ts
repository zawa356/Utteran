import { describe, expect, it } from "vitest";
import type { JsonObject, PresetV1 } from "../../api/v1Resources";
import type { InputRow } from "../inputCollection";
import { commonOverrides, effectiveSettings, fileOverrides, presetSettings, type ScreenDifferences } from "./settings";
import { project, restorePlan } from "./worksetProjection";

/**
 * #96 P2-2/P2-4: one rule from the common settings to the file's snapshot and back from a saved
 * workset: Preset → common differences (incl. further leaves) → file differences → B5 overrides.
 */
const preset: PresetV1 = {
  id: "pre_1", revision: 3, name: "Synthetic",
  settings: presetSettings({ name: "Synthetic", model: "large-v3-turbo", language: "ja", formats: ["srt", "json"] }),
} as PresetV1;

const row = (overrides: InputRow["overrides"]): InputRow => ({
  clientFileId: "row-1", inputPath: "/synthetic/in/a.wav", source: "typed", selected: true,
  overrides, output: { kind: "inherit" }, attemptFloor: 0,
});

describe("unified v1 settings", () => {
  const screen: ScreenDifferences = {
    language: "en",
    formats: null,
    leaves: { "/diarization/enabled": true, "/asr/initial_prompt": "議事録", "/asr/model": "large-v3", "/output/newline": "lf" },
  };

  it("common differences contain only real changes, in code-point order", () => {
    // "/output/newline" equals the Preset (lf) and stays inherited.
    expect(commonOverrides(preset, screen)).toEqual([
      { path: "/asr/language", value: "en" },
      { path: "/asr/initial_prompt", value: "議事録" },
      { path: "/asr/model", value: "large-v3" },
      { path: "/diarization/enabled", value: true },
    ]);
  });

  it("a file inherits the v1 common value and overrides only what differs from it", () => {
    const common = effectiveSettings(preset.settings, commonOverrides(preset, screen));
    const r = row({ language: "en", leaves: { "/diarization/enabled": false, "/asr/whisper_cpp/threads": 4 } });
    const own = fileOverrides(common, r);
    // language "en" equals the common value: no file override.
    expect(own).toEqual([
      { path: "/asr/whisper_cpp/threads", value: 4 },
      { path: "/diarization/enabled", value: false },
    ]);
    const effective = effectiveSettings(common, own) as { asr: JsonObject; diarization: JsonObject };
    expect(effective.asr.language).toBe("en");
    expect(effective.asr.initial_prompt).toBe("議事録");
    expect((effective.asr.whisper_cpp as JsonObject).threads).toBe(4);
    expect(effective.diarization.enabled).toBe(false);
  });

  it("a saved workset restores the same common and file settings (round trip)", () => {
    const r = row({ asrModel: "kotoba-whisper-v2.0", leaves: { "/output/show_speaker": false, "/diarization/num_speakers": 3 } });
    const library = { preset: { ref: { id: "pre_1", revision: 3 } }, policy: { ref: null }, screen } as never;
    const wire = project({ rows: [r], primaryId: "row-1" }, { draft: { outputDir: "/synthetic/out", outputSource: "typed" } } as never, library);
    expect(wire.common.settings?.map((s) => s.path)).toEqual(["/asr/initial_prompt", "/asr/model", "/diarization/enabled", "/output/newline"]);
    expect(wire.inputs[0]!.overrides.settings).toEqual([
      { path: "/diarization/num_speakers", value: 3 },
      { path: "/output/show_speaker", value: false },
    ]);
    const plan = restorePlan(JSON.parse(JSON.stringify(wire)));
    expect(plan.screen.leaves).toEqual(screen.leaves);
    expect(plan.rows[0]!.overrides).toEqual(r.overrides);
    const before = fileOverrides(effectiveSettings(preset.settings, commonOverrides(preset, screen)), r);
    const after = fileOverrides(effectiveSettings(preset.settings, commonOverrides(preset, plan.screen)), { ...r, overrides: plan.rows[0]!.overrides });
    expect(after).toEqual(before);
  });
});
