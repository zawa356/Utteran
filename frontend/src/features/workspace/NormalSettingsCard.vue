<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "../../composables/core";
import { useV1 } from "../../composables/v1";
import { field } from "../../domain/v1/settingFields";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import V1LibrarySettings from "../transcribe/V1LibrarySettings.vue";
import V1SettingField, { type FieldTarget } from "../transcribe/V1SettingField.vue";

/**
 * Design Freeze Normal "設定" card (prototype `normal/NormalSettingsCard.vue`): the effective values
 * of the file on screen — language, speaker diarization and output formats; the model and the
 * speaker count under "詳細". An edit changes only that file (never the common value, other rows
 * or a submitted job). The Preset/Policy a start uses and the execution environment are folded
 * inside "詳細" too, and open by themselves only when a start needs them.
 */
const { library, inputs } = useV1();
const { t } = useI18n();
const primary = computed(() => inputs.value.rows.find((r) => r.clientFileId === inputs.value.primaryId) ?? null);
// Normal edits only the file on screen; without a file the defaults are shown read-only.
const target = computed<FieldTarget>(() => (primary.value ? { kind: "file", id: primary.value.clientFileId } : { kind: "common" }));
const readonly = computed(() => !primary.value);
const basic = [field("/asr/language"), field("/diarization/enabled"), field("/output/formats")];
const detail = [field("/asr/model"), field("/diarization/num_speakers")];

const needsLibrary = computed(() => {
  const l = library.value;
  return !l.preset.item || !l.policy.item || l.preset.missing || l.policy.missing
    || l.preset.newerRevision !== null || l.policy.newerRevision !== null
    || l.presets.phase === "error" || l.policies.phase === "error"
    || l.preset.phase === "error" || l.policy.phase === "error";
});
// Decide only once the lists and a restored selection have answered.
const settled = computed(() => {
  const l = library.value;
  return l.presets.phase !== "idle" && l.presets.phase !== "pending" && l.policies.phase !== "idle" && l.policies.phase !== "pending"
    && l.preset.phase !== "pending" && l.policy.phase !== "pending";
});
const open = ref<string[]>([]);
const inner = ref<string[]>([]);
// Opened by itself when a start needs it; it never closes on its own.
watch([needsLibrary, settled], ([needed, ready]) => {
  if (!needed || !ready) return;
  if (!open.value.includes("details")) open.value = [...open.value, "details"];
  if (!inner.value.includes("library")) inner.value = [...inner.value, "library"];
}, { immediate: true });
</script>

<template>
  <v-card class="p-card" tag="section" aria-labelledby="normal-settings-heading" data-testid="normal-settings">
    <div class="p-card__head"><h2 id="normal-settings-heading" class="p-card__title">{{ t("ui3.normal.settings") }}</h2></div>
    <div class="p-fields-wrap">
      <div class="p-fields--compact" data-testid="settings-fields-normal">
        <V1SettingField v-for="def in basic" :key="def.path" :class="{ 'u-field--full': def.kind === 'formats' }" :def="def" :target="target" :readonly="readonly" />
      </div>
    </div>
    <v-expansion-panels v-model="open" multiple variant="accordion" flat>
      <v-expansion-panel value="details" data-testid="normal-details" :data-needed="needsLibrary && settled">
        <v-expansion-panel-title data-testid="normal-details-toggle">
          {{ t("ui3.normal.details") }}
          <v-chip v-if="needsLibrary && settled" color="warning" variant="tonal" class="ml-2" data-testid="normal-details-needed">{{ t("ui3.normal.detailsNeeded") }}</v-chip>
        </v-expansion-panel-title>
        <v-expansion-panel-text>
          <div class="u-stack">
            <div class="p-fields-wrap">
              <div class="p-fields--compact">
                <V1SettingField v-for="def in detail" :key="def.path" :def="def" :target="target" :readonly="readonly" />
              </div>
            </div>
            <v-expansion-panels v-model="inner" multiple variant="accordion" flat class="p-editor__fold">
              <v-expansion-panel value="library" data-testid="normal-library" :data-needed="needsLibrary">
                <v-expansion-panel-title data-testid="normal-library-toggle">
                  {{ t("ui3.normal.library") }}
                  <v-chip v-if="needsLibrary && settled" color="warning" variant="tonal" class="ml-2" data-testid="normal-library-needed">{{ t("ui3.normal.detailsNeeded") }}</v-chip>
                </v-expansion-panel-title>
                <v-expansion-panel-text><V1LibrarySettings /></v-expansion-panel-text>
              </v-expansion-panel>
              <v-expansion-panel value="environment" data-testid="normal-environment">
                <v-expansion-panel-title data-testid="normal-environment-toggle">{{ t("ui3.inspector.environment") }}</v-expansion-panel-title>
                <v-expansion-panel-text><EnvironmentPanel /></v-expansion-panel-text>
              </v-expansion-panel>
            </v-expansion-panels>
          </div>
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>
  </v-card>
</template>

<style scoped>
/* Output formats always take a full row (prototype `.p-fields--compact > [data-testid="field-formats"]`). */
.u-field--full {
  grid-column: 1 / -1;
}
</style>
