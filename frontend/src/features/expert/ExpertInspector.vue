<script setup lang="ts">
import { mdiCheck, mdiUndoVariant } from "@mdi/js";
import { computed, ref, watch } from "vue";
import { fileName } from "../../api/legacyJobs";
import { useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useV1 } from "../../composables/v1";
import { OVERRIDE_FIELDS } from "../../domain/inputCollection";
import { applies, CATEGORIES, type Category, commonEffective, FIELDS, rowEffective, rowLeaf, SPEAKER_PATHS } from "../../domain/v1/settingFields";
import { summarize } from "../../domain/v1/settings";
import type { MessageKey } from "../../i18n";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import PresetManager from "../transcribe/PresetManager.vue";
import RowGlossary from "../transcribe/RowGlossary.vue";
import V1LibrarySettings from "../transcribe/V1LibrarySettings.vue";
import V1OutputFolder from "../transcribe/V1OutputFolder.vue";
import V1RowOutput from "../transcribe/V1RowOutput.vue";
import V1SettingField, { type FieldTarget } from "../transcribe/V1SettingField.vue";
import PaneHeading from "./PaneHeading.vue";

/**
 * Expert ② processing settings (prototype `expert/InspectorPane.vue` + `settings/SettingsEditor.vue`):
 * the common defaults or the files selected in ①, in five categories. Common and per-file values
 * are the same v1 settings B5/B7 receive (Preset → common → file); fields of another engine stay
 * hidden. The Preset/Policy a start uses and the execution environment are in common › 詳細.
 */
type Target = "common" | "selection";
const { core, library, inputs } = useV1();
const gate = useStore(core.gate.store);
const { t } = useI18n();
const selectedRows = computed(() => inputs.value.rows.filter((r) => r.selected));
const selected = computed(() => selectedRows.value.length);
const target = ref<Target>(selected.value > 0 ? "selection" : "common");
const category = ref<Category>("asr");
// Selecting files in ① shows their settings; nothing changes values.
watch(selected, (now, before) => {
  if (now > 0 && before === 0) target.value = "selection";
  if (now === 0) target.value = "common";
});
const preset = computed(() => library.value.preset.item);
const fieldTarget = computed<FieldTarget>(() => (target.value === "common" ? { kind: "common" } : { kind: "rows", ids: selectedRows.value.map((r) => r.clientFileId) }));
const ids = computed(() => selectedRows.value.map((r) => r.clientFileId));
/** Selected files that keep their frozen settings (submitted or with an unknown outcome). */
const editableIds = computed(() => {
  void inputs.value;
  void gate.value;
  return core.inputs.editableRows(ids.value);
});
const locked = computed(() => ids.value.length - editableIds.value.length);
/** The full name of one selected file (the list may cut it), else the count. */
const targetName = computed(() => (selected.value === 1 ? (fileName(selectedRows.value[0]!.inputPath) ?? "?") : t("ui3.inspector.targetMany", { count: selected.value })));

/** The engine every target file uses (null = mixed or unknown: only engine-neutral fields). */
const backend = computed<string | null>(() => {
  if (!preset.value) return null;
  const common = commonEffective(preset.value, library.value.screen);
  const of = (s: Record<string, unknown>) => String((s.asr as Record<string, unknown>).backend);
  if (target.value === "common") return of(common);
  const set = new Set(selectedRows.value.map((r) => of(rowEffective(common, r))));
  return set.size === 1 ? [...set][0]! : null;
});
const fields = computed(() => FIELDS.filter((f) => f.category === category.value && applies(f, backend.value)));
const mainFields = computed(() => fields.value.filter((f) => !f.detail));
const detailFields = computed(() => fields.value.filter((f) => f.detail));
/** Per category: how many of its items the selected files set themselves (prototype `.p-tabcount`). */
function overrides(c: Category): number {
  if (target.value !== "selection") return 0;
  return FIELDS.filter((f) => f.category === c && selectedRows.value.some((r) => (f.kind === "speakers" ? SPEAKER_PATHS : [f.path]).some((p) => rowLeaf(r, p) !== undefined))).length
    + (c === "prompt" && selectedRows.value.some((r) => r.overrides.glossary !== undefined) ? 1 : 0);
}
const tabs = computed(() => CATEGORIES.map((id) => ({ id, title: t(`ui3.cat.${id}` as MessageKey), overrides: overrides(id) })));
const anyOverride = computed(() => CATEGORIES.some((c) => overrides(c) > 0));
/** "すべて共通に戻す": every processing setting of the editable selected files follows the common value again (the output folder is a file property and stays). */
function resetAll() {
  const rowIds = editableIds.value;
  for (const f of FIELDS) for (const p of f.kind === "speakers" ? SPEAKER_PATHS : [f.path]) core.inputs.setRowLeaf(rowIds, p, undefined);
  core.inputs.resetToCommon([...OVERRIDE_FIELDS]);
  if (selectedRows.value.some((r) => r.overrides.glossary !== undefined)) core.inputs.setGlossary(core.inputs.editableSelection().map((r) => r.clientFileId), null);
}
// Preset/Policy open by themselves while none is chosen; they never close on their own.
const advancedOpen = ref<string[]>([]);
watch(preset, (p) => {
  if (!p && !advancedOpen.value.includes("library")) advancedOpen.value = [...advancedOpen.value, "library"];
}, { immediate: true });
const glossaryCount = computed(() => (preset.value ? summarize(preset.value.settings).glossary : 0));
const showFields = computed(() => preset.value && (target.value === "common" || selected.value > 0));
function openLibrary() {
  target.value = "common";
  category.value = "advanced";
  if (!advancedOpen.value.includes("library")) advancedOpen.value = [...advancedOpen.value, "library"];
}
</script>

<template>
  <div class="p-pane__body p-inspector" data-testid="expert-inspector" :data-target="target" :data-category="category">
    <PaneHeading id="pane-inspector-heading" :step="2" :title="t('expert.inspector')" :meta="t('ui3.inspector.targetShort', { count: selected })" />
    <v-btn-toggle
      :model-value="target"
      mandatory
      divided
      variant="outlined"
      color="primary"
      class="p-inspector__target u-target"
      :aria-label="t('ui3.inspector.target')"
      data-testid="inspector-tabs"
      @update:model-value="(v: Target) => (target = v)"
    >
      <v-btn value="common" :aria-pressed="target === 'common'" :prepend-icon="target === 'common' ? mdiCheck : undefined" data-testid="inspector-tab-common">{{ t("ui3.inspector.common") }}</v-btn>
      <v-btn value="selection" :aria-pressed="target === 'selection'" :prepend-icon="target === 'selection' ? mdiCheck : undefined" data-testid="inspector-tab-selection">{{ t("ui3.inspector.selection", { count: selected }) }}</v-btn>
    </v-btn-toggle>

    <template v-if="target === 'common'">
      <p class="text-body-medium" data-testid="inspector-common-help">{{ t("ui3.inspector.commonHelp") }}</p>
      <div class="u-row" data-testid="inspector-preset-line">
        <span class="text-body-medium p-break">{{ preset ? t("ui3.inspector.presetLine", { name: preset.name, revision: preset.revision }) : t("ui3.inspector.presetNone") }}</span>
        <v-btn v-if="category !== 'advanced'" variant="text" color="primary" data-testid="inspector-open-library" @click="openLibrary">{{ t("ui3.inspector.openLibrary") }}</v-btn>
      </div>
    </template>
    <template v-else>
      <p v-if="selected === 0" class="text-body-medium" data-testid="inspector-no-selection">{{ t("ui3.inspector.noSelection") }}</p>
      <div v-else class="u-row">
        <span class="text-body-medium font-weight-medium p-target" :title="targetName" data-testid="inspector-target">{{ targetName }}</span>
        <v-spacer />
        <v-btn variant="text" :prepend-icon="mdiUndoVariant" :disabled="!anyOverride || editableIds.length === 0" data-testid="selection-reset-all" @click="resetAll">{{ t("ui3.inspector.resetAll") }}</v-btn>
      </div>
      <p v-if="locked > 0" class="text-body-small" role="status" data-testid="inspector-locked">{{ t("ui3.inspector.locked", { count: locked }) }}</p>
    </template>

    <div class="p-editor" :data-testid="`settings-editor-${target}`">
      <!-- A wrapping row of buttons rather than scrolling tabs: every category stays visible in a narrow pane. -->
      <div class="p-editor__cats u-cats" role="group" :aria-label="t('ui3.cat.label')" data-testid="category-tabs">
        <v-btn
          v-for="c in tabs"
          :key="c.id"
          variant="text"
          :color="c.id === category ? 'primary' : undefined"
          :class="{ 'p-editor__cat--active': c.id === category }"
          :aria-pressed="c.id === category"
          :data-testid="`category-${c.id}`"
          @click="category = c.id"
        >
          {{ c.title }}
          <span v-if="c.overrides > 0" class="p-tabcount" :title="t('ui3.cat.overrides', { n: c.overrides })" :data-testid="`category-${c.id}-overrides`">{{ c.overrides }}</span>
        </v-btn>
      </div>

      <div class="p-editor__body u-stack" role="region" :aria-label="t(`ui3.cat.${category}` as MessageKey)" :data-testid="`category-panel-${category}`">
        <p v-if="target === 'selection' && selected === 0 && category !== 'advanced'" class="text-body-medium">{{ t("ui3.inspector.noSelection") }}</p>
        <p v-else-if="!preset && category !== 'advanced'" class="text-body-medium" data-testid="inspector-no-preset">{{ t("ui3.settings.needPreset") }}</p>
        <template v-if="showFields">
          <V1SettingField v-for="def in mainFields" :key="def.path" :def="def" :target="fieldTarget" />
          <v-expansion-panels v-if="detailFields.length > 0" variant="accordion" flat class="p-editor__fold">
            <v-expansion-panel :data-testid="`category-${category}-detail`">
              <v-expansion-panel-title>{{ t("ui3.inspector.detail") }}</v-expansion-panel-title>
              <v-expansion-panel-text>
                <div class="u-stack">
                  <V1SettingField v-for="def in detailFields" :key="def.path" :def="def" :target="fieldTarget" />
                </div>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </template>

        <!-- category extras: glossary, output folder, Preset/Policy and environment -->
        <template v-if="category === 'prompt' && preset">
          <div v-if="target === 'common'" class="u-row" data-testid="inspector-common-glossary">
            <span class="text-body-medium">{{ t("ui3.inspector.glossary", { count: glossaryCount }) }}</span>
            <PresetManager :preset="preset" />
          </div>
          <RowGlossary v-else-if="selected > 0" />
        </template>
        <template v-if="category === 'output'">
          <V1OutputFolder v-if="target === 'common'" />
          <V1RowOutput v-else-if="selected > 0" :ids="ids" />
        </template>
        <template v-if="category === 'advanced' && target === 'common'">
          <v-expansion-panels v-model="advancedOpen" variant="accordion" flat class="p-editor__fold" multiple>
            <v-expansion-panel value="library" data-testid="inspector-library">
              <v-expansion-panel-title>{{ t("ui3.normal.library") }}</v-expansion-panel-title>
              <v-expansion-panel-text><V1LibrarySettings /></v-expansion-panel-text>
            </v-expansion-panel>
            <v-expansion-panel value="environment" data-testid="inspector-environment">
              <v-expansion-panel-title>{{ t("ui3.inspector.environment") }}</v-expansion-panel-title>
              <v-expansion-panel-text><EnvironmentPanel detail /></v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </template>
        <p v-if="category === 'advanced' && target === 'selection' && selected > 0 && mainFields.length === 0" class="text-body-medium" data-testid="inspector-advanced-none">{{ t("ui3.inspector.advancedNone") }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
/*
 * Selection must read at a glance (#100 owner comment): the chosen target is filled with a check
 * mark, not only tinted; keyboard focus is a separate outline. Scoped until a shared rule exists.
 */
.u-target :deep(.v-btn--active) {
  background: rgba(var(--v-theme-primary), 0.16);
  font-weight: 600;
}
.u-target :deep(.v-btn:focus-visible) {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: -4px;
}
.u-cats :deep(.p-editor__cat--active) {
  box-shadow: inset 0 -3px 0 rgb(var(--v-theme-primary));
  background: rgba(var(--v-theme-primary), 0.08);
}
.u-cats :deep(.v-btn:focus-visible) {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: -2px;
}
</style>
