<script setup lang="ts">
import { mdiCheck, mdiMinus, mdiUndoVariant } from "@mdi/js";
import { computed, ref, watch } from "vue";
import { useStore } from "../../composables/useStore";
import { useCodeText, useV1 } from "../../composables/v1";
import type { LeafValue } from "../../domain/v1/settings";
import {
  commonEffective,
  commonView,
  type FieldDef,
  defaultModelFor,
  modelChoices,
  optionsFor,
  parseNumber,
  rowEffective,
  rowLeaf,
  rowsView,
  SPEAKER_PATHS,
  speakerMode,
  type SpeakerMode,
  validModel,
  type ValueView,
} from "../../domain/v1/settingFields";
import type { MessageKey } from "../../i18n";

/**
 * #96: one processing setting, for one of three targets — the common defaults, the files selected
 * in Expert ①, or the file Normal shows. Normal edits only the file on screen (Design Freeze
 * iteration 4 #14/#8: never the common value, other rows or a submitted snapshot). Values come
 * from the same v1 effective settings that B5/B7 receive (Preset → common → file).
 */
export type FieldTarget = { kind: "common" } | { kind: "rows"; ids: readonly string[] } | { kind: "file"; id: string };
const props = defineProps<{ def: FieldDef; target: FieldTarget; readonly?: boolean }>();
const { core, v1, library, inputs } = useV1();
// The admission ledger decides which rows are locked: follow it too, not only the rows.
const gate = useStore(core.gate.store);
const { t } = useCodeText();

const preset = computed(() => library.value.preset.item);
const key = computed(() => props.def.path.slice(1).replaceAll("/", "."));
const label = computed(() => t(`ui3.field.${key.value}` as MessageKey));
const rows = computed(() => {
  const ids = props.target.kind === "rows" ? props.target.ids : props.target.kind === "file" ? [props.target.id] : [];
  return inputs.value.rows.filter((r) => ids.includes(r.clientFileId));
});
const common = computed(() => (preset.value ? commonEffective(preset.value, library.value.screen) : null));
const view = computed<ValueView>(() => {
  if (!preset.value || !common.value) return { value: undefined, mixed: false, own: false };
  if (props.target.kind === "common") return commonView(preset.value, library.value.screen, props.def.path);
  return rowsView(common.value, rows.value, props.def.path);
});
/** Rows that may change (accepted/unknown rows keep their frozen values). */
const editable = computed(() => {
  void inputs.value;
  void gate.value;
  const ids = new Set(core.inputs.editableRows(rows.value.map((r) => r.clientFileId)));
  return rows.value.filter((r) => ids.has(r.clientFileId));
});
const disabled = computed(() => props.readonly || !preset.value || (props.target.kind !== "common" && editable.value.length === 0));

const ENGINE_NAMESPACES: Record<string, string> = { "faster-whisper": "/asr/faster_whisper/", "whisper-cpp": "/asr/whisper_cpp/", "openvino-genai": "/asr/openvino_genai/" };

const toRows = computed(() => props.target.kind !== "common");
function writeTo(path: string, value: LeafValue | undefined, ids?: readonly string[]) {
  if (toRows.value) core.inputs.setRowLeaf(ids ?? rows.value.map((r) => r.clientFileId), path, value);
  else v1.library.setLeaf(path, value);
}
function write(path: string, value: LeafValue | undefined) {
  writeTo(path, value);
  if (path === "/asr/backend" && typeof value === "string") switchEngine(value);
}

/** The settings under this target's own layer (what it inherits). */
const inherited = computed<Record<string, unknown> | null>(() => {
  if (!preset.value) return null;
  return toRows.value ? common.value : preset.value.settings;
});
/**
 * Engine choices that would leave settings of another engine inherited from a lower layer (B5:
 * inactive_backend_settings). B5 cannot override a whole namespace, so those choices are not
 * offered here (another Preset is the way); nothing of another layer is removed.
 */
function inheritedConflict(engine: string): boolean {
  if (engine === "auto" || !inherited.value) return false;
  const asr = inherited.value.asr as Record<string, unknown> | undefined;
  return Object.entries(ENGINE_NAMESPACES).some(([other, ns]) => {
    if (other === engine) return false;
    const value = asr?.[ns.split("/")[2]!];
    return value !== null && value !== undefined && (typeof value !== "object" || Object.keys(value as object).length > 0);
  });
}
/** A changed engine: this target's own settings of other engines go, and the model follows. */
function switchEngine(engine: string) {
  const keep = ENGINE_NAMESPACES[engine];
  const owned = toRows.value ? rows.value.flatMap((r) => Object.keys(r.overrides.leaves ?? {})) : Object.keys(library.value.screen.leaves ?? {});
  for (const leafPath of new Set(owned)) {
    if (Object.values(ENGINE_NAMESPACES).some((ns) => leafPath.startsWith(ns)) && !(keep && leafPath.startsWith(keep))) writeTo(leafPath, undefined);
  }
  const choices = modelChoices(engine);
  const current = toRows.value
    ? rows.value.map((r) => String(((rowEffective(common.value!, r).asr as Record<string, unknown>) ?? {}).model))
    : [String((((common.value ?? {}) as Record<string, Record<string, unknown>>).asr ?? {}).model)];
  if (!toRows.value) {
    if (current.some((m) => !choices.includes(m))) writeTo("/asr/model", defaultModelFor(engine));
    return;
  }
  // Only the rows whose model does not fit the new engine change; a valid model stays.
  const invalid = rows.value.filter((_, i) => !choices.includes(current[i]!)).map((r) => r.clientFileId);
  if (invalid.length > 0) writeTo("/asr/model", defaultModelFor(engine), invalid);
}
function reset() {
  for (const path of props.def.kind === "speakers" ? SPEAKER_PATHS : [props.def.path]) writeTo(path, undefined);
}
const canReset = computed(() => {
  const group = props.def.kind === "speakers" ? SPEAKER_PATHS : [props.def.path];
  if (props.target.kind === "common") return group.some((p) => preset.value !== null && commonView(preset.value, library.value.screen, p).own);
  return group.some((p) => rows.value.some((r) => rowLeaf(r, p) !== undefined));
});
const resetLabel = computed(() => t(props.target.kind === "common" ? "ui3.field.resetPreset" : props.target.kind === "file" ? "ui3.field.resetDefault" : "ui3.field.resetCommon"));

function optionLabel(value: string): string {
  if (props.def.path === "/asr/language") return t(`tx.lang.${value}` as MessageKey);
  const k = `ui3.opt.${key.value}.${value}` as MessageKey;
  const text = t(k);
  return text === k ? value : text;
}
const backend = computed<string | null>(() => {
  if (!common.value) return null;
  const of = (x: Record<string, unknown>) => String((x.asr as Record<string, unknown>).backend);
  if (props.target.kind === "common") return of(common.value);
  const set = new Set(rows.value.map((r) => of(rowEffective(common.value!, r))));
  return set.size === 1 ? [...set][0]! : null;
});
const items = computed(() => optionsFor(props.def, backend.value).map((value) => {
  const blocked = props.def.path === "/asr/backend" && inheritedConflict(value);
  return { title: optionLabel(value), value, props: { disabled: blocked, subtitle: blocked ? t("ui3.field.engineConflict") : undefined } };
}));
const modelItems = computed(() => modelChoices(backend.value));
const mixedText = computed(() => (view.value.mixed ? t("ui3.field.mixed") : undefined));

// ---- numbers: typed into a buffer and applied on Enter/blur; an invalid entry changes nothing
const draft = ref<string | null>(null);
const shownNumber = computed(() => draft.value ?? (typeof view.value.value === "number" ? String(view.value.value) : ""));
function commitNumber() {
  const raw = draft.value;
  draft.value = null;
  if (raw === null) return;
  if (raw.trim() === "") {
    // An optional engine/post-processing leaf may be cleared (follow the default again).
    if (props.def.optional) write(props.def.path, undefined);
    return;
  }
  const n = parseNumber(props.def, raw);
  if (n !== null) write(props.def.path, n);
}
const numberError = computed(() => {
  const raw = draft.value;
  if (raw === null) return [];
  if (raw.trim() === "") return props.def.optional ? [] : [t("ui3.field.required")];
  return parseNumber(props.def, raw) === null ? [t("ui3.field.invalidNumber")] : [];
});

// ---- formats (at least one). With several files each file keeps its own set: a chip adds the
// format to every file that lacks it, or (when every file has it) removes it from each.
const formatError = ref(false);
// A refusal belongs to the files it was shown for.
watch(() => rows.value.map((r) => r.clientFileId).join("|"), () => (formatError.value = false));
const formatSets = computed<readonly (readonly string[])[]>(() => {
  if (!common.value) return [];
  if (!toRows.value) return [Array.isArray(view.value.value) ? (view.value.value as readonly string[]) : []];
  return editable.value.map((r) => (((rowEffective(common.value!, r).output as Record<string, unknown>).formats as string[]) ?? []));
});
const formatState = (f: string): "all" | "some" | "none" => {
  const sets = formatSets.value;
  const n = sets.filter((x) => x.includes(f)).length;
  return n === 0 ? "none" : n === sets.length ? "all" : "some";
};
function toggleFormat(f: string) {
  const remove = formatState(f) === "all";
  const order = props.def.options ?? [];
  const nextOf = (set: readonly string[]) => order.filter((x) => (x === f ? !remove : set.includes(x)));
  if (formatSets.value.some((set) => nextOf(set).length === 0)) {
    formatError.value = true;
    return;
  }
  formatError.value = false;
  if (!toRows.value) return write(props.def.path, nextOf(formatSets.value[0] ?? []));
  editable.value.forEach((r, i) => writeTo(props.def.path, nextOf(formatSets.value[i]!), [r.clientFileId]));
}

// ---- model
function onModel(value: string | null) {
  if (value && validModel(value)) write(props.def.path, value);
}

// ---- speakers: one choice for automatic / fixed / range (three leaves change together)
const speakerSettings = computed(() => {
  if (!common.value) return null;
  if (props.target.kind === "common") return common.value;
  return rows.value.length > 0 ? rowEffective(common.value, rows.value[0]!) : null;
});
const mode = computed<SpeakerMode | null>(() => {
  if (!speakerSettings.value) return null;
  if (props.target.kind !== "common" && rows.value.length > 1) {
    const modes = new Set(rows.value.map((r) => speakerMode(rowEffective(common.value!, r))));
    if (modes.size > 1) return null;
  }
  return speakerMode(speakerSettings.value);
});
const speakerValues = (name: "num_speakers" | "min_speakers" | "max_speakers") => {
  const sets = toRows.value && common.value ? rows.value.map((r) => rowEffective(common.value!, r)) : speakerSettings.value ? [speakerSettings.value] : [];
  return sets.map((x) => {
    const d = x.diarization as Record<string, unknown> | undefined;
    return typeof d?.[name] === "number" ? (d[name] as number) : null;
  });
};
/** The one value of a count leaf, or null when unset or mixed (`speakerMixed` tells which). */
const speaker = (name: "num_speakers" | "min_speakers" | "max_speakers") => {
  const values = speakerValues(name);
  return values.length > 0 && values.every((v) => v === values[0]) ? values[0]! : null;
};
const speakerMixed = (name: "num_speakers" | "min_speakers" | "max_speakers") => new Set(speakerValues(name)).size > 1;
function setMode(next: SpeakerMode) {
  const [num, min, max] = SPEAKER_PATHS;
  if (!num || !min || !max || next === mode.value) return;
  // Per file: a file already in the chosen mode keeps its own counts (nothing else is lost).
  const targets: (readonly string[] | undefined)[] = toRows.value ? editable.value.map((r) => [r.clientFileId]) : [undefined];
  for (const ids of targets) {
    const row = ids ? rows.value.find((r) => r.clientFileId === ids[0]) : undefined;
    const settings = row && common.value ? rowEffective(common.value, row) : speakerSettings.value;
    const d = (settings?.diarization ?? {}) as Record<string, unknown>;
    const n = (k: string) => (typeof d[k] === "number" ? (d[k] as number) : null);
    if (settings && speakerMode(settings) === next) continue;
    if (next === "auto") [num, min, max].forEach((p) => writeTo(p, null, ids));
    if (next === "fixed") {
      writeTo(num, n("num_speakers") ?? 2, ids);
      writeTo(min, null, ids);
      writeTo(max, null, ids);
    }
    if (next === "range") {
      writeTo(num, null, ids);
      writeTo(min, n("min_speakers") ?? 1, ids);
      writeTo(max, n("max_speakers") ?? 4, ids);
    }
  }
}
const speakerDef = { ...props.def, min: 1, max: 100, integer: true };
function onSpeaker(path: string, raw: string) {
  const n = parseNumber(speakerDef, raw);
  if (n !== null) write(path, n);
}
const speakerModes = computed(() => (["auto", "fixed", "range"] as const).map((value) => ({ title: t(`ui3.speakers.${value}` as MessageKey), value })));

// ---- Design Freeze row head (prototype `InspectorField`): label, where the value comes from, reset
const id = computed(() => `u-field-${props.target.kind}-${key.value.replaceAll(".", "-")}`);
/** Expert "selected files": does none / some / every selected file set its own value? */
const coverage = computed<"none" | "some" | "all">(() => {
  const group = props.def.kind === "speakers" ? SPEAKER_PATHS : [props.def.path];
  const own = rows.value.filter((r) => group.some((p) => rowLeaf(r, p) !== undefined)).length;
  return own === 0 ? "none" : own === rows.value.length ? "all" : "some";
});
const labelled = computed(() => props.def.kind === "select" || props.def.kind === "number" || props.def.kind === "text" || props.def.kind === "model");
</script>

<template>
  <div class="p-field u-setting" :data-testid="`setting-${key}`" :data-own="view.own" :data-mixed="view.mixed">
    <div class="p-field__head">
      <label v-if="labelled" :for="id" class="text-body-medium font-weight-medium">{{ label }}</label>
      <span v-else :id="`${id}-label`" class="text-body-medium font-weight-medium">{{ label }}</span>
      <v-chip
        v-if="target.kind === 'rows' && rows.length > 0"
        label
        :color="coverage === 'none' ? undefined : 'primary'"
        :variant="coverage === 'none' ? 'outlined' : 'tonal'"
        :data-testid="`source-${key}`"
        :data-coverage="coverage"
      >
        {{ t(`ui3.field.source.${coverage}` as MessageKey) }}
      </v-chip>
      <v-spacer />
      <v-btn
        v-if="canReset"
        variant="text"
        :prepend-icon="mdiUndoVariant"
        :disabled="readonly"
        :aria-label="`${resetLabel}: ${label}`"
        :data-testid="`reset-${key}`"
        @click="reset"
      >
        {{ resetLabel }}
      </v-btn>
    </div>
    <v-select
      v-if="def.kind === 'select'"
      :id="id"
      :items="items"
      :model-value="view.value ?? null"
      :placeholder="mixedText ?? (view.value === null ? t('ui3.field.engineDefault') : undefined)"
      persistent-placeholder
      :disabled="disabled"
      hide-details
      :data-testid="`field-${key}`"
      @update:model-value="(v: unknown) => write(def.path, v as string)"
    />
    <v-switch
      v-else-if="def.kind === 'switch'"
      :model-value="view.value === true"
      :indeterminate="view.mixed"
      :label="view.mixed ? t('ui3.field.mixed') : view.value === true ? t('ui3.field.on') : t('ui3.field.off')"
      :aria-labelledby="`${id}-label`"
      :disabled="disabled"
      color="primary"
      hide-details
      inset
      :data-testid="`field-${key}`"
      @update:model-value="(v: boolean | null) => write(def.path, v === true)"
    />
    <v-text-field
      v-else-if="def.kind === 'number'"
      :id="id"
      type="number"
      class="p-number"
      :min="def.min"
      :max="def.max"
      :step="def.step ?? 1"
      :model-value="shownNumber"
      :placeholder="mixedText ?? (view.value === null || view.value === undefined ? t('ui3.field.engineDefault') : undefined)"
      persistent-placeholder
      :error-messages="numberError"
      :disabled="disabled"
      hide-details="auto"
      :data-testid="`field-${key}`"
      @update:model-value="(v: string) => (draft = v ?? '')"
      @blur="commitNumber"
      @keydown.enter="commitNumber"
    />
    <v-textarea
      v-else-if="def.kind === 'text'"
      :id="id"
      variant="outlined"
      :model-value="typeof view.value === 'string' ? view.value : ''"
      :placeholder="mixedText"
      persistent-placeholder
      :disabled="disabled"
      :counter="32768"
      :maxlength="32768"
      rows="3"
      auto-grow
      hide-details="auto"
      spellcheck="false"
      :data-testid="`field-${key}`"
      @update:model-value="(v: string) => write(def.path, v === '' ? null : v)"
    />
    <v-combobox
      v-else-if="def.kind === 'model'"
      :id="id"
      variant="outlined"
      :items="modelItems"
      :model-value="typeof view.value === 'string' ? view.value : null"
      :placeholder="mixedText"
      persistent-placeholder
      :disabled="disabled"
      hide-details
      spellcheck="false"
      :data-testid="`field-${key}`"
      @update:model-value="onModel"
    />
    <div v-else-if="def.kind === 'formats'" :data-testid="`field-${key}`">
      <div class="u-formats" role="group" :aria-labelledby="`${id}-label`">
        <v-chip
          v-for="f in def.options"
          :key="f"
          label
          size="default"
          :variant="formatState(f) === 'some' ? 'tonal' : 'outlined'"
          :color="formatState(f) !== 'none' ? 'primary' : undefined"
          :prepend-icon="formatState(f) === 'all' ? mdiCheck : formatState(f) === 'some' ? mdiMinus : undefined"
          :disabled="disabled"
          :aria-pressed="formatState(f) === 'all' ? 'true' : formatState(f) === 'some' ? 'mixed' : 'false'"
          :data-testid="`format-${f}`"
          :data-selected="formatState(f) === 'all'"
          :data-state="formatState(f)"
          @click="toggleFormat(f)"
        >
          {{ f.toUpperCase() }}
        </v-chip>
      </div>
      <p v-if="formatError" class="text-body-small text-error mt-1" role="status" data-testid="format-empty">{{ t("ui3.field.formatsEmpty") }}</p>
    </div>
    <div v-else-if="def.kind === 'speakers'" class="u-speakers" :data-testid="`field-${key}`">
      <v-select
        :items="speakerModes"
        :model-value="mode"
        :placeholder="mode === null ? t('ui3.field.mixed') : undefined"
        persistent-placeholder
        :aria-labelledby="`${id}-label`"
        :disabled="disabled"
        hide-details
        data-testid="field-speakers-mode"
        @update:model-value="setMode"
      />
      <v-text-field
        v-if="mode === 'fixed'"
        :label="t('ui3.field.speakersCount')"
        type="number"
        min="1"
        max="100"
        :model-value="String(speaker('num_speakers') ?? '')"
        :placeholder="speakerMixed('num_speakers') ? t('ui3.field.mixed') : undefined"
        persistent-placeholder
        :disabled="disabled"
        hide-details
        data-testid="field-speakers-num"
        @update:model-value="(v: string) => onSpeaker(SPEAKER_PATHS[0], v)"
      />
      <template v-if="mode === 'range'">
        <v-text-field :label="t('ui3.field.speakersMin')" type="number" min="1" max="100" :model-value="String(speaker('min_speakers') ?? '')" :placeholder="speakerMixed('min_speakers') ? t('ui3.field.mixed') : undefined" persistent-placeholder :disabled="disabled" hide-details data-testid="field-speakers-min" @update:model-value="(v: string) => onSpeaker(SPEAKER_PATHS[1], v)" />
        <v-text-field :label="t('ui3.field.speakersMax')" type="number" min="1" max="100" :model-value="String(speaker('max_speakers') ?? '')" :placeholder="speakerMixed('max_speakers') ? t('ui3.field.mixed') : undefined" persistent-placeholder :disabled="disabled" hide-details data-testid="field-speakers-max" @update:model-value="(v: string) => onSpeaker(SPEAKER_PATHS[2], v)" />
      </template>
    </div>
    <p v-if="view.mixed && def.kind !== 'formats'" class="text-body-small mt-1" :data-testid="`mixed-${key}`">{{ t("ui3.field.mixedNote") }}</p>
  </div>
</template>

<style scoped>
.u-setting {
  min-width: 0;
}
.u-speakers {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
  gap: 8px;
}
/* Same chip size and an even gap when they wrap (prototype `.p-formats`, which targets a v-chip-group). */
.u-formats {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.u-formats > .v-chip {
  min-width: 4.75rem;
  justify-content: center;
}
</style>
