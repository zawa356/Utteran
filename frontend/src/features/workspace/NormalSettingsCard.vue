<script setup lang="ts">
import { mdiAlertOutline, mdiClose } from "@mdi/js";
import { computed, ref } from "vue";
import { useI18n } from "../../composables/core";
import { useV1 } from "../../composables/v1";
import { field } from "../../domain/v1/settingFields";
import type { MessageKey } from "../../i18n";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import V1LibrarySettings from "../transcribe/V1LibrarySettings.vue";
import V1SettingField, { type FieldTarget } from "../transcribe/V1SettingField.vue";

/**
 * Design Freeze Normal "設定" card (prototype `normal/NormalSettingsCard.vue`): the effective values
 * of the file on screen — language, speaker diarization and output formats; the model and the
 * speaker count under "詳細". An edit changes only that file (never the common value, other rows
 * or a submitted job).
 *
 * #100 UX-034: a beginner never has to deal with the Preset/Policy library or the execution
 * environment. While the chosen pair is usable, "詳細" only names the Preset with a "change" link.
 * When a start cannot use it (none saved, not chosen, gone, unreadable) one short reason with a
 * way out is shown in the card itself. The existing library (choose / create / manage / reload)
 * and the environment open only on request, below the card's fields, and never by themselves.
 * Nothing is chosen, created or adopted implicitly.
 */
const { library, inputs } = useV1();
const { t } = useI18n();
const primary = computed(() => inputs.value.rows.find((r) => r.clientFileId === inputs.value.primaryId) ?? null);
// Normal edits only the file on screen; without a file the defaults are shown read-only.
const target = computed<FieldTarget>(() => (primary.value ? { kind: "file", id: primary.value.clientFileId } : { kind: "common" }));
const readonly = computed(() => !primary.value);
const basic = [field("/asr/language"), field("/diarization/enabled"), field("/output/formats")];
const detail = [field("/asr/model"), field("/diarization/num_speakers")];

// Decide only once the lists and a restored selection have answered.
const settled = computed(() => {
  const l = library.value;
  return l.presets.phase !== "idle" && l.presets.phase !== "pending" && l.policies.phase !== "idle" && l.policies.phase !== "pending"
    && l.preset.phase !== "pending" && l.policy.phase !== "pending";
});
/** Why a start cannot use the saved Preset/Policy now (first one that applies), or null. */
const attention = computed<MessageKey | null>(() => {
  const l = library.value;
  if (!settled.value) return null;
  if (l.presets.phase === "error" || l.policies.phase === "error") return "ui3.normal.need.listError";
  for (const kind of ["preset", "policy"] as const) {
    const list = kind === "preset" ? l.presets : l.policies;
    const s = l[kind];
    if (s.missing) return `ui3.normal.need.${kind}Missing`;
    if (s.phase === "error") return "ui3.normal.need.selectError";
    if (!s.item) return list.items.length === 0 ? `ui3.normal.need.${kind}Empty` : `ui3.normal.need.${kind}`;
  }
  return null;
});
const preset = computed(() => library.value.preset.item);
const newer = computed(() => library.value.preset.newerRevision !== null || library.value.policy.newerRevision !== null);

/** The library and the environment, open only on request (#100 UX-034). */
const manage = ref(false);
const environment = ref<string[]>([]);
</script>

<template>
  <v-card class="p-card" tag="section" aria-labelledby="normal-settings-heading" data-testid="normal-settings">
    <div class="p-card__head"><h2 id="normal-settings-heading" class="p-card__title">{{ t("ui3.normal.settings") }}</h2></div>
    <div class="p-fields-wrap">
      <div class="p-fields--compact" data-testid="settings-fields-normal">
        <V1SettingField v-for="def in basic" :key="def.path" :class="{ 'u-field--full': def.kind === 'formats' }" :def="def" :target="target" :readonly="readonly" />
      </div>
    </div>
    <!-- A start cannot use the saved Preset/Policy: one short reason and the way to fix it. -->
    <div v-if="attention" class="u-need" role="status" data-testid="normal-library-needed" :data-reason="attention">
      <div class="p-reason">
        <v-icon :icon="mdiAlertOutline" size="small" aria-hidden="true" />
        <span class="p-break">{{ t(attention) }}</span>
      </div>
      <v-btn v-if="!manage" variant="outlined" size="small" data-testid="normal-library-toggle" @click="manage = true">{{ t("ui3.normal.libraryFix") }}</v-btn>
    </div>
    <v-expansion-panels variant="accordion" flat>
      <v-expansion-panel value="details" data-testid="normal-details">
        <v-expansion-panel-title data-testid="normal-details-toggle">{{ t("ui3.normal.details") }}</v-expansion-panel-title>
        <v-expansion-panel-text>
          <div class="u-stack">
            <div class="p-fields-wrap">
              <div class="p-fields--compact">
                <V1SettingField v-for="def in detail" :key="def.path" :def="def" :target="target" :readonly="readonly" />
              </div>
            </div>
            <div v-if="!attention && preset" class="u-row u-preset" data-testid="normal-preset">
              <span class="text-body-medium u-break" data-testid="normal-preset-name">{{ t("ui3.normal.presetName", { name: preset.name }) }}</span>
              <span v-if="newer" class="text-body-small" data-testid="normal-preset-newer">{{ t("ui3.normal.presetNewer") }}</span>
              <v-btn v-if="!manage" variant="text" size="small" data-testid="normal-library-toggle" @click="manage = true">{{ t("ui3.normal.libraryChange") }}</v-btn>
            </div>
          </div>
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>
    <!-- The existing library and environment views, only on request. -->
    <section v-if="manage" class="u-stack u-manage" aria-labelledby="normal-library-heading" data-testid="normal-library">
      <div class="u-row">
        <h3 id="normal-library-heading" class="p-editor__heading">{{ t("ui3.normal.library") }}</h3>
        <v-spacer />
        <v-btn variant="text" size="small" :prepend-icon="mdiClose" data-testid="normal-library-close" @click="manage = false">{{ t("ui3.normal.libraryClose") }}</v-btn>
      </div>
      <V1LibrarySettings />
      <v-expansion-panels v-model="environment" multiple variant="accordion" flat class="p-editor__fold">
        <v-expansion-panel value="environment" data-testid="normal-environment">
          <v-expansion-panel-title data-testid="normal-environment-toggle">{{ t("ui3.inspector.environment") }}</v-expansion-panel-title>
          <v-expansion-panel-text><EnvironmentPanel /></v-expansion-panel-text>
        </v-expansion-panel>
      </v-expansion-panels>
    </section>
  </v-card>
</template>

<style scoped>
/* Output formats always take a full row (prototype `.p-fields--compact > [data-testid="field-formats"]`). */
.u-field--full {
  grid-column: 1 / -1;
}
.u-need {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  margin: 4px 0 12px;
}
.u-need .p-reason {
  flex: 1 1 100%;
  flex-wrap: nowrap;
  align-items: flex-start;
}
.u-need .p-reason > span {
  min-width: 0;
}
.u-preset {
  align-items: center;
}
.u-manage {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}
</style>
