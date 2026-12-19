<script setup lang="ts">
import { mdiRefresh } from "@mdi/js";
import { computed, onMounted, ref, watch } from "vue";
import type { PolicyV1, PresetV1 } from "../../api/v1Resources";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCodeText, useV1 } from "../../composables/v1";
import { summarize, V1_LANGUAGES } from "../../domain/v1/settings";
import type { MessageKey } from "../../i18n";
import PresetManager from "../transcribe/PresetManager.vue";

/**
 * Settings → Presets (Expert), #96 port of the prototype's `settings/PresetManager.vue` layout: the
 * saved Presets as a list, the selected one's content, and the real management dialog (E-A: rename,
 * glossary, settings JSON; save as a new revision / duplicate / delete, each with revision CAS and an
 * explicit confirmation). Execution policies are listed read-only (the product has no policy edit).
 * Nothing is saved here implicitly; a first Preset/Policy is created in the transcription settings.
 * Preset import/export files are not offered: the product has no such format.
 */
const { v1, library } = useV1();
const { t } = useCodeText();
onMounted(() => {
  if (library.value.presets.phase === "idle" || library.value.policies.phase === "idle") void v1.library.load();
});
const presets = computed<readonly PresetV1[]>(() => library.value.presets.items);
const policies = computed<readonly PolicyV1[]>(() => library.value.policies.items);
const selectedId = ref<string | null>(null);
watch(presets, (items) => {
  if (!items.some((p) => p.id === selectedId.value)) selectedId.value = items[0]?.id ?? null;
}, { immediate: true });
const selected = computed(() => presets.value.find((p) => p.id === selectedId.value) ?? null);
const summary = computed(() => (selected.value ? summarize(selected.value.settings) : null));
const langText = (code: string) => ((V1_LANGUAGES as readonly string[]).includes(code) ? t(`tx.lang.${code}` as MessageKey) : code);
const subtitle = (p: PresetV1) => {
  const s = summarize(p.settings);
  return `${s.model} · ${langText(s.language)}`;
};
const loading = computed(() => library.value.presets.phase === "pending" || library.value.policies.phase === "pending");
</script>

<template>
  <div class="u-stack" data-testid="preset-library" :data-lists="`${library.presets.phase}/${library.policies.phase}`">
    <div class="u-row" role="toolbar" :aria-label="t('settings.presets.toolbar')">
      <PresetManager v-if="selected" :key="selected.id" :preset="selected" />
      <v-spacer />
      <v-btn variant="text" :prepend-icon="mdiRefresh" :loading="loading" data-testid="preset-library-reload" @click="v1.library.load()">{{ t("v1.lib.reload") }}</v-btn>
    </div>
    <ErrorAlert v-if="library.presets.phase === 'error' && library.presets.error" :error="library.presets.error" testid="preset-library-error" @retry="v1.library.loadList('preset')" />
    <p v-if="library.presets.truncated" class="text-body-small">{{ t("v1.lib.truncated") }}</p>
    <p v-if="library.presets.phase === 'done' && presets.length === 0" class="text-body-medium" data-testid="preset-library-empty">{{ t("settings.presets.empty") }}</p>
    <div v-if="presets.length > 0" class="p-presets">
      <v-card>
        <v-list color="primary" lines="two" :aria-label="t('settings.presets.list')" data-testid="settings-presets">
          <v-list-item
            v-for="p in presets"
            :key="p.id"
            :title="p.name"
            :subtitle="subtitle(p)"
            :active="p.id === selectedId"
            :aria-current="p.id === selectedId ? 'true' : undefined"
            :data-testid="`preset-row-${p.id}`"
            @click="selectedId = p.id"
          />
        </v-list>
      </v-card>
      <v-card v-if="selected && summary" class="pa-3 u-stack" data-testid="preset-detail">
        <h3 class="u-subheading p-ellipsis" :title="selected.name">{{ selected.name }}</h3>
        <dl class="p-dl text-body-medium">
          <dt>{{ t("settings.presets.model") }}</dt><dd>{{ summary.model }} ({{ summary.backend }})</dd>
          <dt>{{ t("settings.presets.language") }}</dt><dd>{{ langText(summary.language) }}</dd>
          <dt>{{ t("settings.presets.diarization") }}</dt><dd>{{ summary.diarization ? t("settings.presets.on") : t("settings.presets.off") }}</dd>
          <dt>{{ t("settings.presets.formats") }}</dt><dd>{{ summary.formats.map((f) => f.toUpperCase()).join(" · ") }}</dd>
          <dt>{{ t("settings.presets.prompt") }}</dt><dd>{{ summary.prompt ? t("ui3.lib.promptSet") : t("ui3.lib.promptNone") }}</dd>
          <dt>{{ t("settings.presets.glossary") }}</dt><dd>{{ t("settings.presets.terms", { count: summary.glossary }) }}</dd>
          <dt>{{ t("settings.presets.revision") }}</dt><dd class="text-body-small">{{ selected.id }} · {{ t("settings.presets.rev", { revision: selected.revision }) }}</dd>
        </dl>
      </v-card>
    </div>
    <p class="text-body-small">{{ t("settings.presets.createHint") }}</p>

    <h3 class="u-subheading mt-2">{{ t("settings.policies.title") }}</h3>
    <ErrorAlert v-if="library.policies.phase === 'error' && library.policies.error" :error="library.policies.error" testid="policy-library-error" @retry="v1.library.loadList('policy')" />
    <p v-if="library.policies.phase === 'done' && policies.length === 0" class="text-body-medium">{{ t("settings.policies.empty") }}</p>
    <v-card v-if="policies.length > 0">
      <v-table density="compact" class="p-table" data-testid="settings-policies">
        <thead>
          <tr>
            <th scope="col">{{ t("settings.policies.name") }}</th>
            <th scope="col">{{ t("settings.policies.profiles") }}</th>
            <th scope="col" class="p-col-state">{{ t("settings.policies.objective") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in policies" :key="p.id" :data-testid="`policy-row-${p.id}`">
            <td><span class="p-ellipsis p-line" :title="p.name">{{ p.name }}</span><span class="p-ellipsis p-line text-body-small">{{ p.id }} · {{ t("settings.presets.rev", { revision: p.revision }) }}</span></td>
            <td class="text-body-medium">{{ p.mode === "fixed" ? t("settings.policies.fixed") : p.allowedProfileIds.join(" · ") }}</td>
            <td class="text-body-medium">{{ t(`settings.policies.objective.${p.objective}` as MessageKey) }}</td>
          </tr>
        </tbody>
      </v-table>
    </v-card>
    <p v-if="library.policies.truncated" class="text-body-small">{{ t("v1.lib.truncated") }}</p>
  </div>
</template>
