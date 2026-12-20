<script setup lang="ts">
import { computed } from "vue";
import type { JsonObject } from "../../api/v1Resources";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import ErrorAlert from "../../components/ErrorAlert.vue";
import SetupReadiness from "./SetupReadiness.vue";
import { useSetupText } from "./useSetupText";

/**
 * The selected configuration as a profile card (prototype `environment/ProfileCard.vue`): what it
 * uses (engine, model, diarization — from the selected Preset) and whether transcription can run
 * with it now (F-A readiness; details and "Check again" here, moved out of the wizard's first page).
 * Nothing set up yet: one line and "Set up…". A new configuration is still verified by the setup;
 * this card never lends its evidence to another one.
 */
const emit = defineEmits<{ setup: []; verify: [] }>();
const core = useCore();
const library = useStore(core.v1!.library.store);
const { t } = useSetupText();
const preset = computed(() => library.value.preset.item);
const policy = computed(() => library.value.policy.item);
/*
 * Review P2-1: "not set up" only when both lists loaded empty. Loading (lists or selections),
 * a failed list/selection and "lists exist but nothing selected" are shown as such, never as
 * "setup not finished" (an unknown state is not invented).
 */
const waiting = (phase: string) => phase === "idle" || phase === "pending";
const loading = computed(() => {
  const l = library.value;
  return waiting(l.presets.phase) || waiting(l.policies.phase) || l.preset.phase === "pending" || l.policy.phase === "pending";
});
const loadError = computed(() => {
  const l = library.value;
  return l.presets.error ?? l.policies.error ?? (l.preset.phase === "error" ? l.preset.error : null) ?? (l.policy.phase === "error" ? l.policy.error : null);
});
const setupState = useStore(core.v1!.setup.store);
const setupUnknown = computed(() => {
  void setupState.value;
  return core.v1!.setup.recoveryUnknown();
});
const empty = computed(() => library.value.presets.items.length === 0 && library.value.policies.items.length === 0);
const facts = computed(() => {
  const settings = preset.value?.settings;
  if (!settings) return [];
  const asr = (settings.asr ?? {}) as JsonObject;
  const diarization = (settings.diarization ?? {}) as JsonObject;
  const engine = asr.backend === "whisper-cpp" ? "whisper.cpp" : String(asr.backend ?? "—");
  const variant = asr.backend === "whisper-cpp" ? ((asr.whisper_cpp ?? {}) as JsonObject).variant : null;
  return [
    { id: "engine", label: t("fs.config.engine"), value: variant ? `${engine}（${String(variant)}）` : engine },
    { id: "model", label: t("fs.config.model"), value: String(asr.model ?? "—") },
    { id: "diarization", label: t("fs.config.diarization"), value: diarization.enabled === true ? t("fs.config.on") : t("fs.config.off") },
  ];
});
</script>

<template>
  <v-card tag="section" :aria-label="t('fs.config.title')" data-testid="setup-config">
    <div class="p-profile">
      <h2 class="text-body-large font-weight-medium">{{ t("fs.config.title") }}</h2>
      <p v-if="loading" class="text-body-medium" role="status">{{ t("fs.config.loading") }}</p>
      <template v-else-if="preset && policy">
        <div>
          <dl class="p-dl text-body-medium" data-testid="setup-config-facts">
            <template v-for="f in facts" :key="f.id">
              <dt>{{ f.label }}</dt>
              <dd :data-testid="`setup-config-${f.id}`">{{ f.value }}</dd>
            </template>
          </dl>
        </div>
        <SetupReadiness @verify="emit('verify')" />
      </template>
      <ErrorAlert v-else-if="loadError" :error="loadError" :retry-label="t('common.retry')" :on-retry="() => core.v1!.library.load()" testid="setup-config-error" />
      <p v-else-if="!empty" class="text-body-medium" data-testid="setup-config-unselected">{{ t("fs.ready.noSelection") }}</p>
      <template v-else>
        <p class="text-body-medium" data-testid="setup-config-none">{{ t("fs.config.none") }}</p>
        <div class="u-row">
          <v-btn color="primary" :disabled="setupUnknown" data-testid="env-action-setup" @click="emit('setup')">{{ t("ui3.setup.open") }}</v-btn>
        </div>
      </template>
    </div>
  </v-card>
</template>
