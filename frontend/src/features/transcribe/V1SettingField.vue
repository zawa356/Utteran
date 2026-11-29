<script setup lang="ts">
import { mdiCheck, mdiUndoVariant } from "@mdi/js";
import { computed } from "vue";
import { useCodeText, useV1 } from "../../composables/v1";
import type { LeafValue } from "../../domain/v1/settings";
import {
  commonEffective,
  commonView,
  type FieldDef,
  MODEL_CHOICES,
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

function write(path: string, value: LeafValue | undefined) {
  if (props.target.kind === "common" || (props.target.kind === "file" && !fileOwns(path))) v1.library.setLeaf(path, value);
  else core.inputs.setRowLeaf(rows.value.map((r) => r.clientFileId), path, value);
}
function reset() {
  for (const path of props.def.kind === "speakers" ? SPEAKER_PATHS : [props.def.path]) {
    if (props.target.kind === "common") v1.library.setLeaf(path, undefined);
    else core.inputs.setRowLeaf(rows.value.map((r) => r.clientFileId), path, undefined);
  }
}
const canReset = computed(() => view.value.own && (props.target.kind !== "file" || fileOwns(props.def.path)));
const resetLabel = computed(() => (props.target.kind === "common" ? t("ui3.field.resetPreset") : t("ui3.field.resetCommon")));

function optionLabel(value: string): string {
  if (props.def.path === "/asr/language") return t(`tx.lang.${value}` as MessageKey);
  const k = `ui3.opt.${key.value}.${value}` as MessageKey;
  const text = t(k);
  return text === k ? value : text;
}
const items = computed(() => (props.def.options ?? []).map((value) => ({ title: optionLabel(value), value })));
const mixedText = computed(() => (view.value.mixed ? t("ui3.field.mixed") : undefined));

// ---- numbers: written only when valid; an invalid entry shows an error and changes nothing
function onNumber(raw: string) {
  const n = parseNumber(props.def, raw);
  if (n !== null) write(props.def.path, n);
}
const numberError = (raw: unknown): true | string => (raw === "" || raw === null || raw === undefined || parseNumber(props.def, String(raw)) !== null ? true : t("ui3.field.invalidNumber"));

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
        :model-value="typeof view.value === 'number' ? String(view.value) : ''"
        :placeholder="mixedText ?? (view.value === null ? t('ui3.field.engineDefault') : undefined)"
        persistent-placeholder
        :rules="[numberError]"
        :disabled="disabled"
        density="compact"
        hide-details="auto"
        :data-testid="`field-${key}`"
        @update:model-value="onNumber"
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
        :items="MODEL_CHOICES"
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
