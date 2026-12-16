/**
 * #96: the processing settings the v1 screens edit, as registered B5 leaves (iteration 4 memo #19
 * categories). Pure definitions and value lookups only; the stores are written by the controllers
 * (`V1LibraryController.setLeaf`, `InputCollection.setRowLeaf`). The backend (B5 validation, B4
 * resolution, B7 admission) stays the authority: a value offered here is not a claim of readiness.
 */
import type { JsonObject, PresetV1 } from "../../api/v1Resources";
import { OUTPUT_FORMATS_V1 } from "../../api/v1Resources";
import type { InputRow } from "../inputCollection";
import { NATIVE_DEFAULT, NATIVE_MODELS, WORKER_MODELS } from "./setup";
import { canonical, commonOverrides, effectiveSettings, fileOverrides, leaf, type LeafValue, type ScreenDifferences, V1_LANGUAGES } from "./settings";

export const CATEGORIES = ["asr", "prompt", "diarization", "output", "advanced"] as const;
export type Category = (typeof CATEGORIES)[number];
export type FieldKind = "select" | "switch" | "number" | "text" | "formats" | "model" | "speakers";
export type Backend = "auto" | "faster-whisper" | "whisper-cpp" | "openvino-genai";

export interface FieldDef {
  readonly path: string;
  readonly category: Category;
  readonly kind: FieldKind;
  readonly options?: readonly string[];
  readonly min?: number;
  readonly max?: number;
  readonly step?: number;
  readonly integer?: boolean;
  /** Shown only while the effective backend is one of these (engine namespaces, engine limits). */
  readonly backends?: readonly Backend[];
  /** The leaf may be absent (clearing the field follows the engine default again). */
  readonly optional?: boolean;
  /** Grouped under a folded "detailed" section of its category. */
  readonly detail?: boolean;
}

/** Model candidates for the engine in use (whisper.cpp uses its native models). */
export function modelChoices(backend: string | null): readonly string[] {
  if (backend === "whisper-cpp") return NATIVE_MODELS;
  if (backend === null || backend === "auto") return [...new Set([...WORKER_MODELS, ...NATIVE_MODELS])];
  return WORKER_MODELS;
}

/** The model an engine switch writes when the current one does not fit (whisper.cpp keeps its default). */
export function defaultModelFor(backend: string): string {
  return backend === "whisper-cpp" ? NATIVE_DEFAULT : modelChoices(backend)[0]!;
}

/** Choices a backend accepts (faster-whisper refuses word timestamps "never" in its declaration). */
export function optionsFor(def: FieldDef, backend: string | null): readonly string[] {
  const options = def.options ?? [];
  if (def.path === "/asr/word_timestamps" && backend === "faster-whisper") return options.filter((o) => o !== "never");
  return options;
}

export const FIELDS: readonly FieldDef[] = [
  // The engines the v1 worker runs (OpenVINO GenAI has no worker; whisper.cpp's OpenVINO route is a variant).
  { path: "/asr/backend", category: "asr", kind: "select", options: ["auto", "faster-whisper", "whisper-cpp"] },
  { path: "/asr/whisper_cpp/variant", category: "asr", kind: "select", options: ["vulkan", "openvino_vulkan", "openvino"], backends: ["whisper-cpp"] },
  { path: "/asr/model", category: "asr", kind: "model" },
  { path: "/asr/language", category: "asr", kind: "select", options: V1_LANGUAGES },
  { path: "/asr/faster_whisper/compute_type", category: "asr", kind: "select", options: ["auto", "int8", "int8_float32", "int8_float16", "float16", "float32"], backends: ["faster-whisper"] },
  { path: "/asr/vad/enabled", category: "asr", kind: "switch" },
  { path: "/asr/beam_size", category: "asr", kind: "number", min: 1, max: 100, integer: true, detail: true },
  { path: "/asr/word_timestamps", category: "asr", kind: "select", options: ["auto", "always", "never"], detail: true },
  // Refused by the whisper.cpp and OpenVINO GenAI engine declarations (B5 engine contract).
  { path: "/asr/condition_on_previous_text", category: "asr", kind: "switch", detail: true, backends: ["faster-whisper"] },
  { path: "/asr/initial_prompt", category: "prompt", kind: "text" },
  { path: "/diarization/enabled", category: "diarization", kind: "switch" },
  { path: "/diarization/num_speakers", category: "diarization", kind: "speakers" },
  { path: "/diarization/device_preference", category: "diarization", kind: "select", options: ["auto", "cpu", "cuda", "xpu"], detail: true },
  { path: "/diarization/memory_guard", category: "diarization", kind: "select", options: ["auto", "warn", "off"], detail: true },
  { path: "/output/formats", category: "output", kind: "formats", options: OUTPUT_FORMATS_V1 },
  { path: "/output/show_speaker", category: "output", kind: "switch" },
  { path: "/output/newline", category: "output", kind: "select", options: ["lf", "crlf"] },
  { path: "/output/srt_bom", category: "output", kind: "switch" },
  { path: "/asr/whisper_cpp/threads", category: "advanced", kind: "number", min: 0, max: 256, integer: true, backends: ["whisper-cpp"], optional: true },
  { path: "/asr/whisper_cpp/temperature", category: "advanced", kind: "number", min: 0, max: 1, step: 0.1, backends: ["whisper-cpp"], optional: true },
  { path: "/asr/whisper_cpp/temperature_increment", category: "advanced", kind: "number", min: 0, max: 1, step: 0.1, backends: ["whisper-cpp"], optional: true },
  { path: "/asr/whisper_cpp/no_speech_threshold", category: "advanced", kind: "number", min: 0, max: 1, step: 0.05, backends: ["whisper-cpp"], optional: true },
  { path: "/asr/whisper_cpp/entropy_threshold", category: "advanced", kind: "number", step: 0.1, backends: ["whisper-cpp"], optional: true },
  { path: "/asr/whisper_cpp/logprob_threshold", category: "advanced", kind: "number", step: 0.1, backends: ["whisper-cpp"], optional: true },
  { path: "/postprocessing/merge_gap", category: "advanced", kind: "number", min: 0, step: 0.05 },
  { path: "/postprocessing/speaker_switch_penalty", category: "advanced", kind: "number", min: 0, step: 0.05 },
  { path: "/postprocessing/boundary_snap_enabled", category: "advanced", kind: "switch" },
  { path: "/postprocessing/boundary_snap_unit", category: "advanced", kind: "select", options: ["A", "B"] },
];

export const SPEAKER_PATHS = ["/diarization/num_speakers", "/diarization/min_speakers", "/diarization/max_speakers"] as const;
export type SpeakerMode = "auto" | "fixed" | "range";

export function field(path: string): FieldDef {
  const def = FIELDS.find((f) => f.path === path);
  if (!def) throw new Error(`unknown field ${path}`);
  return def;
}

/** The value a row sets itself for this leaf (undefined = follows the common value). */
export function rowLeaf(row: InputRow, path: string): LeafValue | undefined {
  const o = row.overrides;
  if (path === "/asr/backend") return o.asrBackend;
  if (path === "/asr/model") return o.asrModel;
  if (path === "/asr/language") return o.language;
  if (path === "/output/formats") return o.formats;
  return o.leaves?.[path];
}

/** The value the common screen sets for this leaf (undefined = follows the Preset). */
export function screenLeaf(screen: ScreenDifferences, path: string): LeafValue | undefined {
  if (path === "/asr/language") return screen.language ?? undefined;
  if (path === "/output/formats") return screen.formats ?? undefined;
  return screen.leaves?.[path];
}

export function commonEffective(preset: PresetV1, screen: ScreenDifferences): JsonObject {
  return effectiveSettings(preset.settings, commonOverrides(preset, screen));
}

export function rowEffective(common: JsonObject, row: InputRow): JsonObject {
  return effectiveSettings(common, fileOverrides(common, row));
}

export interface ValueView {
  /** The single shown value; undefined when the target is mixed or nothing is selected. */
  readonly value: LeafValue | undefined;
  readonly mixed: boolean;
  /** The target sets its own value (common: differs from the Preset; rows: any row overrides). */
  readonly own: boolean;
}

export function valueOf(settings: JsonObject, path: string): LeafValue | undefined {
  const v = leaf(settings, path);
  return v === undefined ? undefined : (v as LeafValue);
}

export function commonView(preset: PresetV1, screen: ScreenDifferences, path: string): ValueView {
  const effective = commonEffective(preset, screen);
  const set = screenLeaf(screen, path);
  return { value: valueOf(effective, path) ?? null, mixed: false, own: set !== undefined && canonical(set) !== canonical(leaf(preset.settings, path) ?? null) };
}

export function rowsView(common: JsonObject, rows: readonly InputRow[], path: string): ValueView {
  if (rows.length === 0) return { value: undefined, mixed: false, own: false };
  const values = rows.map((r) => valueOf(rowEffective(common, r), path) ?? null);
  const mixed = values.some((v) => canonical(v) !== canonical(values[0]));
  const own = rows.some((r) => rowLeaf(r, path) !== undefined);
  return { value: mixed ? undefined : values[0], mixed, own };
}

/** Speaker count as one choice (iteration 4): automatic, a fixed number, or a range. */
export function speakerMode(settings: JsonObject): SpeakerMode {
  const d = settings.diarization as JsonObject | undefined;
  if (!d) return "auto";
  if (typeof d.num_speakers === "number") return "fixed";
  if (typeof d.min_speakers === "number" || typeof d.max_speakers === "number") return "range";
  return "auto";
}

/** Whether a field applies to the effective backend ("auto" shows the engine-neutral fields only). */
export function applies(def: FieldDef, backend: string | null): boolean {
  return def.backends === undefined || (backend !== null && (def.backends as readonly string[]).includes(backend));
}

/** A number typed into a field: a finite value inside the field's own bounds, else null. */
export function parseNumber(def: FieldDef, raw: string): number | null {
  if (raw.trim() === "") return null;
  const n = Number(raw);
  if (!Number.isFinite(n)) return null;
  if (def.integer && !Number.isInteger(n)) return null;
  if (def.min !== undefined && n < def.min) return null;
  if (def.max !== undefined && n > def.max) return null;
  return n;
}

const MODEL = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$/;
export const validModel = (value: string) => MODEL.test(value);
