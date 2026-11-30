<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useV1 } from "../../composables/v1";
import { applies, CATEGORIES, type Category, commonEffective, FIELDS, rowEffective } from "../../domain/v1/settingFields";
import { summarize } from "../../domain/v1/settings";
import type { MessageKey } from "../../i18n";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import PresetManager from "../transcribe/PresetManager.vue";
import RowGlossary from "../transcribe/RowGlossary.vue";
import V1LibrarySettings from "../transcribe/V1LibrarySettings.vue";
import V1OutputFolder from "../transcribe/V1OutputFolder.vue";
import V1RowOutput from "../transcribe/V1RowOutput.vue";
import V1SettingField, { type FieldTarget } from "../transcribe/V1SettingField.vue";

/**
 * Expert ② processing settings (Design Freeze, iteration 4 memo #19 / iteration 5): the common
 * defaults or the files selected in ①, in five categories. Common and per-file values are the
 * same v1 settings B5/B7 receive (Preset → common → file); fields of another engine stay hidden.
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
const locked = computed(() => {
  void inputs.value;
  void gate.value;
  return ids.value.length - core.inputs.editableRows(ids.value).length;
});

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
// Preset/Policy open by themselves while none is chosen; they never close on their own.
const advancedOpen = ref<string[]>([]);
watch(preset, (p) => {
  if (!p && !advancedOpen.value.includes("library")) advancedOpen.value = [...advancedOpen.value, "library"];
}, { immediate: true });
const glossaryCount = computed(() => (preset.value ? summarize(preset.value.settings).glossary : 0));
const showFields = computed(() => preset.value && (target.value === "common" || selected.value > 0));
</script>

<template>
  <div class="u-inspector" data-testid="expert-inspector" :data-target="target" :data-category="category">
    <v-btn-toggle
      :model-value="target"
      mandatory
      divided
      variant="outlined"
      density="compact"
      color="primary"
      class="u-inspector__target"
      :aria-label="t('ui3.inspector.target')"
      data-testid="inspector-tabs"
      @update:model-value="(v: Target) => (target = v)"
    >
      <v-btn value="common" data-testid="inspector-tab-common">{{ t("ui3.inspector.common") }}</v-btn>
      <v-btn value="selection" data-testid="inspector-tab-selection">{{ t("ui3.inspector.selection", { count: selected }) }}</v-btn>
    </v-btn-toggle>

    <!-- A wrapping row of buttons rather than scrolling tabs: every category stays visible in a narrow pane. -->
    <div class="u-cats" role="group" :aria-label="t('ui3.cat.label')" data-testid="category-tabs">
      <v-btn
        v-for="c in CATEGORIES"
        :key="c"
        variant="text"
        :color="c === category ? 'primary' : undefined"
        :class="{ 'u-cat--active': c === category }"
        :aria-pressed="c === category"
        :data-testid="`category-${c}`"
        @click="category = c"
      >
        {{ t(`ui3.cat.${c}` as MessageKey) }}
      </v-btn>
    </div>

    <div class="u-cat-body u-stack" role="region" :aria-label="t(`ui3.cat.${category}` as MessageKey)" :data-testid="`category-panel-${category}`">
      <p v-if="target === 'selection' && locked > 0" class="text-caption" role="status" data-testid="inspector-locked">{{ t("ui3.inspector.locked", { count: locked }) }}</p>
      <p v-if="target === 'selection' && selected === 0" class="text-body-2" data-testid="inspector-no-selection">{{ t("ui3.inspector.noSelection") }}</p>
      <p v-else-if="!preset && category !== 'advanced'" class="text-body-2" data-testid="inspector-no-preset">{{ t("ui3.settings.needPreset") }}</p>
      <template v-if="showFields">
        <V1SettingField v-for="def in mainFields" :key="def.path" :def="def" :target="fieldTarget" />
        <v-expansion-panels v-if="detailFields.length > 0" variant="accordion" flat class="u-fold">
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
          <span class="text-body-2">{{ t("ui3.inspector.glossary", { count: glossaryCount }) }}</span>
          <PresetManager :preset="preset" />
        </div>
        <RowGlossary v-else-if="selected > 0" />
      </template>
      <template v-if="category === 'output'">
        <V1OutputFolder v-if="target === 'common'" />
        <V1RowOutput v-else-if="selected > 0" :ids="ids" />
      </template>
      <template v-if="category === 'advanced' && target === 'common'">
        <v-expansion-panels v-model="advancedOpen" variant="accordion" flat class="u-fold" multiple>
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
    </div>
  </div>
</template>

<style scoped>
.u-inspector__target {
  max-width: 100%;
}
.u-inspector__target :deep(.v-btn) {
  min-width: 0;
}
.u-cats {
  position: sticky;
  top: 44px; /* below the sticky pane title (10 + 24 + 8 px + border) */
  z-index: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  margin-top: 12px;
  border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background: rgb(var(--v-theme-surface));
}
.u-cats :deep(.v-btn) {
  padding: 0 10px;
  font-size: 0.9375rem;
}
.u-cat--active {
  box-shadow: inset 0 -2px 0 rgb(var(--v-theme-primary));
  font-weight: 600;
}
.u-cat-body {
  padding-top: 12px;
}
</style>
