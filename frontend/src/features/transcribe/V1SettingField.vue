<script setup lang="ts">
import { mdiCheck, mdiUndoVariant } from "@mdi/js";
import { computed, ref } from "vue";
import { useCodeText, useV1 } from "../../composables/v1";
import type { LeafValue } from "../../domain/v1/settings";
import {
  commonEffective,
  commonView,
  type FieldDef,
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
 * in Expert ①, or the file Normal shows. The file target edits its own value when it has one and
 * otherwise the common default (Design Freeze #8/#14). Values come from the same v1 effective
 * settings that B5/B7 receive (Preset → common → file).
 */
export type FieldTarget = { kind: "common" } | { kind: "rows"; ids: readonly string[] } | { kind: "file"; id: string };
const props = defineProps<{ def: FieldDef; target: FieldTarget }>();
const { core, v1, library, inputs } = useV1();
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
const disabled = computed(() => !preset.value || (props.target.kind !== "common" && rows.value.length === 0));
/** Normal: the file edits its own value only when it already has one. */
const fileOwns = (path: string) => props.target.kind === "file" && rows.value[0] !== undefined && rowLeaf(rows.value[0], path) !== undefined;

/** Leaves that change together: the speaker count is one choice of three leaves. */
const groupOf = (path: string): readonly string[] => ((SPEAKER_PATHS as readonly string[]).includes(path) ? SPEAKER_PATHS : [path]);
const ENGINE_NAMESPACES: Record<string, string> = { "faster-whisper": "/asr/faster_whisper/", "whisper-cpp": "/asr/whisper_cpp/", "openvino-genai": "/asr/openvino_genai/" };

function writeTo(toRows: boolean, path: string, value: LeafValue | undefined) {
  if (toRows) core.inputs.setRowLeaf(rows.value.map((r) => r.clientFileId), path, value);
  else v1.library.setLeaf(path, value);
}
function write(path: string, value: LeafValue | undefined) {
  // The file edits its own values only when it owns any leaf of the group; else the common ones.
  const toRows = props.target.kind === "rows" || (props.target.kind === "file" && groupOf(path).some(fileOwns));
  writeTo(toRows, path, value);
  if (path === "/asr/backend" && typeof value === "string") {
    // Settings of another engine would be refused by B5 (inactive_backend_settings): drop the
    // ones this target set itself, so nothing hidden stays behind.
    const keep = ENGINE_NAMESPACES[value];
    const owned = toRows ? rows.value.flatMap((r) => Object.keys(r.overrides.leaves ?? {})) : Object.keys(library.value.screen.leaves ?? {});
    for (const leafPath of new Set(owned)) {
      if (Object.values(ENGINE_NAMESPACES).some((ns) => leafPath.startsWith(ns)) && !(keep && leafPath.startsWith(keep))) writeTo(toRows, leafPath, undefined);
    }
  }
}
function reset() {
  for (const path of props.def.kind === "speakers" ? SPEAKER_PATHS : [props.def.path]) {
    if (props.target.kind === "common") v1.library.setLeaf(path, undefined);
    else core.inputs.setRowLeaf(rows.value.map((r) => r.clientFileId), path, undefined);
  }
}
const canReset = computed(() => {
  const group = props.def.kind === "speakers" ? SPEAKER_PATHS : [props.def.path];
  if (props.target.kind === "common") return group.some((p) => preset.value !== null && commonView(preset.value, library.value.screen, p).own);
  return group.some((p) => rows.value.some((r) => rowLeaf(r, p) !== undefined));
});
const resetLabel = computed(() => (props.target.kind === "common" ? t("ui3.field.resetPreset") : t("ui3.field.resetCommon")));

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
const items = computed(() => optionsFor(props.def, backend.value).map((value) => ({ title: optionLabel(value), value })));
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

// ---- formats (at least one)
const formats = computed<readonly string[]>(() => (Array.isArray(view.value.value) ? (view.value.value as readonly string[]) : []));
function toggleFormat(f: string) {
  const on = !formats.value.includes(f);
  const next = (props.def.options ?? []).filter((x) => (x === f ? on : formats.value.includes(x)));
  if (next.length > 0) write(props.def.path, next);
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
const speaker = (name: "num_speakers" | "min_speakers" | "max_speakers") => {
  const d = speakerSettings.value?.diarization as Record<string, unknown> | undefined;
  return typeof d?.[name] === "number" ? (d[name] as number) : null;
};
function setMode(next: SpeakerMode) {
  const [num, min, max] = SPEAKER_PATHS;
  if (!num || !min || !max) return;
  if (next === "auto") [num, min, max].forEach((p) => write(p, null));
  if (next === "fixed") {
    write(num, speaker("num_speakers") ?? 2);
    write(min, null);
    write(max, null);
  }
  if (next === "range") {
    write(num, null);
    write(min, speaker("min_speakers") ?? 1);
    write(max, speaker("max_speakers") ?? 4);
  }
}
const speakerDef = { ...props.def, min: 1, max: 100, integer: true };
function onSpeaker(path: string, raw: string) {
  const n = parseNumber(speakerDef, raw);
  if (n !== null) write(path, n);
}
const speakerModes = computed(() => (["auto", "fixed", "range"] as const).map((value) => ({ title: t(`ui3.speakers.${value}` as MessageKey), value })));
</script>

<template>
  <div class="u-setting" :data-testid="`setting-${key}`" :data-own="view.own" :data-mixed="view.mixed">
    <div class="u-setting__control">
      <v-select
        v-if="def.kind === 'select'"
        :label="label"
        :items="items"
        :model-value="view.value ?? null"
        :placeholder="mixedText ?? (view.value === null ? t('ui3.field.engineDefault') : undefined)"
        persistent-placeholder
        :disabled="disabled"
        density="compact"
        hide-details
        :data-testid="`field-${key}`"
        @update:model-value="(v: unknown) => write(def.path, v as string)"
      />
      <v-switch
        v-else-if="def.kind === 'switch'"
        :label="label"
        :model-value="view.value === true"
        :indeterminate="view.mixed"
        :disabled="disabled"
        color="primary"
        density="compact"
        hide-details
        inset
        :data-testid="`field-${key}`"
        @update:model-value="(v: boolean | null) => write(def.path, v === true)"
      />
      <v-text-field
        v-else-if="def.kind === 'number'"
        :label="label"
        type="number"
        :min="def.min"
        :max="def.max"
        :step="def.step ?? 1"
        :model-value="shownNumber"
        :placeholder="mixedText ?? (view.value === null || view.value === undefined ? t('ui3.field.engineDefault') : undefined)"
        persistent-placeholder
        :error-messages="numberError"
        :disabled="disabled"
        density="compact"
        hide-details="auto"
        :data-testid="`field-${key}`"
        @update:model-value="(v: string) => (draft = v ?? '')"
        @blur="commitNumber"
        @keydown.enter="commitNumber"
      />
      <v-textarea
        v-else-if="def.kind === 'text'"
        :label="label"
        :model-value="typeof view.value === 'string' ? view.value : ''"
        :placeholder="mixedText"
        persistent-placeholder
        :disabled="disabled"
        :counter="32768"
        :maxlength="32768"
        rows="3"
        auto-grow
        density="compact"
        hide-details="auto"
        spellcheck="false"
        :data-testid="`field-${key}`"
        @update:model-value="(v: string) => write(def.path, v === '' ? null : v)"
      />
      <v-combobox
        v-else-if="def.kind === 'model'"
        :label="label"
        :items="modelItems"
        :model-value="typeof view.value === 'string' ? view.value : null"
        :placeholder="mixedText"
        persistent-placeholder
        :disabled="disabled"
        density="compact"
        hide-details
        spellcheck="false"
        :data-testid="`field-${key}`"
        @update:model-value="onModel"
      />
      <fieldset v-else-if="def.kind === 'formats'" class="u-fieldset u-field" :data-testid="`field-${key}`">
        <legend class="u-field__label">{{ label }}<span v-if="view.mixed" class="text-medium-emphasis"> · {{ mixedText }}</span></legend>
        <div class="u-chips" role="group" :aria-label="label">
          <v-chip
            v-for="f in def.options"
            :key="f"
            label
            variant="outlined"
            :color="formats.includes(f) ? 'primary' : undefined"
            :prepend-icon="formats.includes(f) ? mdiCheck : undefined"
            :disabled="disabled"
            :aria-pressed="formats.includes(f)"
            :data-testid="`format-${f}`"
            :data-selected="formats.includes(f)"
            @click="toggleFormat(f)"
          >
            {{ f.toUpperCase() }}
          </v-chip>
        </div>
      </fieldset>
      <div v-else-if="def.kind === 'speakers'" class="u-speakers" :data-testid="`field-${key}`">
        <v-select
          :label="t('ui3.field.speakers')"
          :items="speakerModes"
          :model-value="mode"
          :placeholder="mode === null ? t('ui3.field.mixed') : undefined"
          persistent-placeholder
          :disabled="disabled"
          density="compact"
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
          density="compact"
          hide-details
          data-testid="field-speakers-num"
          @update:model-value="(v: string) => onSpeaker(SPEAKER_PATHS[0], v)"
        />
        <template v-if="mode === 'range'">
          <v-text-field :label="t('ui3.field.speakersMin')" type="number" min="1" max="100" :model-value="String(speaker('min_speakers') ?? '')" density="compact" hide-details data-testid="field-speakers-min" @update:model-value="(v: string) => onSpeaker(SPEAKER_PATHS[1], v)" />
          <v-text-field :label="t('ui3.field.speakersMax')" type="number" min="1" max="100" :model-value="String(speaker('max_speakers') ?? '')" density="compact" hide-details data-testid="field-speakers-max" @update:model-value="(v: string) => onSpeaker(SPEAKER_PATHS[2], v)" />
        </template>
      </div>
    </div>
    <v-btn
      v-if="canReset"
      :icon="mdiUndoVariant"
      variant="text"
      size="small"
      density="comfortable"
      :aria-label="`${resetLabel}: ${label}`"
      :title="resetLabel"
      :data-testid="`reset-${key}`"
      @click="reset"
    />
  </div>
</template>

<style scoped>
.u-setting {
  display: flex;
  align-items: flex-start;
  gap: 4px;
  min-width: 0;
}
.u-setting__control {
  flex: 1 1 auto;
  min-width: 0;
}
.u-speakers {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
  gap: 8px;
}
</style>
