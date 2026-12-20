<script setup lang="ts">
import { computed } from "vue";
import type { ProfileKind } from "../../api/setup";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { isTerminal, VERIFIABLE_PROFILES, type SetupMode } from "../../domain/v1/setup";
import CudaDevicePicker from "./CudaDevicePicker.vue";
import MachineFacts from "./MachineFacts.vue";
import { useSetupText } from "./useSetupText";
import WizardModels from "./WizardModels.vue";

/**
 * Environment and models (prototype `WizardEnvironment.vue`): the method switch at the top, what
 * was detected (only after the person asked; opening never probes), the runtime to set up and the
 * models. Standard follows the recommendation (#95: Intel → whisper.cpp base) until the person picks
 * something; custom edits the same choice. A GPU that was not recommended is only in custom.
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t, profileName } = useSetupText();

const diag = computed(() => state.value.diagnostics.data);
const detecting = computed(() => state.value.diagnostics.phase === "pending" || diag.value?.phase === "running");
const running = computed(() => state.value.operation !== null && !isTerminal(state.value.operation));
const custom = computed(() => state.value.mode === "custom");
const choice = computed(() => state.value.choice);
const recommended = computed(() => {
  const p = diag.value?.recommendation?.profile;
  return p && VERIFIABLE_PROFILES.includes(p) ? p : null;
});
/** Standard: the recommended runtime and the CPU (always possible), plus the current choice. */
const offered = computed<ProfileKind[]>(() => [...new Set<ProfileKind>([recommended.value ?? choice.value.profile, choice.value.profile, "cpu"])]);
const hint = (p: ProfileKind) => t(p === "cpu" ? "ui3.setup.cpuHint" : "ui3.setup.gpuHint");
</script>

<template>
  <div class="u-stack p-wizard__page" data-testid="fsetup-environment">
    <div class="u-row">
      <h2 class="p-wizard__title">{{ t("ui3.setup.step.environment") }}</h2>
      <v-spacer />
      <v-btn-toggle
        :model-value="custom ? 'custom' : 'standard'"
        mandatory
        divided
        variant="outlined"
        color="primary"
        :aria-label="t('ui3.setup.method')"
        data-testid="fsetup-mode-switch"
        @update:model-value="(m: unknown) => setup.setMode(m as SetupMode)"
      >
        <v-btn value="standard" :aria-pressed="!custom" data-testid="fsetup-mode-switch-standard">{{ t("fs.mode.standard") }}</v-btn>
        <v-btn value="custom" :aria-pressed="custom" data-testid="fsetup-mode-switch-custom">{{ t("fs.mode.custom") }}</v-btn>
      </v-btn-toggle>
    </div>

    <section class="u-stack u-tight" :aria-label="t('fs.diag.title')" data-testid="fsetup-diagnostics">
      <div v-if="detecting" role="status" class="u-stack u-tight" data-testid="fsetup-detecting">
        <v-progress-linear indeterminate color="primary" :aria-label="t('fs.diag.running')" />
        <span class="text-body-medium">{{ t("fs.diag.running") }}</span>
      </div>
      <ErrorAlert
        v-if="state.diagnostics.phase === 'error' && state.diagnostics.error"
        :error="state.diagnostics.error"
        :title="t('fs.diag.failed')"
        testid="fsetup-diag-error"
        :on-retry="() => setup.loadDiagnostics()"
      />
      <MachineFacts v-if="diag && diag.phase !== 'idle'" :diag="diag" />
      <p v-else-if="!detecting" class="text-body-medium" data-testid="fsetup-not-detected">{{ t("fs.diag.notDetected") }}</p>
      <div class="u-row">
        <v-btn v-if="!diag || diag.phase === 'idle'" color="primary" variant="tonal" :loading="detecting" :disabled="detecting || running" data-testid="fsetup-detect" @click="setup.redetect(false)">
          {{ t("fs.diag.detect") }}
        </v-btn>
        <v-btn v-else variant="outlined" :loading="detecting" :disabled="detecting || running" data-testid="fsetup-redetect" @click="setup.redetect(true)">
          {{ t("fs.diag.redetect") }}
        </v-btn>
      </div>
    </section>

    <div v-if="!custom" class="u-stack" data-testid="fsetup-standard-summary">
      <v-radio-group
        :model-value="choice.profile"
        :label="t('ui3.setup.runtime')"
        hide-details
        data-testid="fsetup-standard-profile"
        @update:model-value="(p: unknown) => p && setup.edit({ profile: p as ProfileKind })"
      >
        <v-radio v-for="p in offered" :key="p" :value="p" color="primary" :data-testid="`fsetup-standard-profile-${p}`">
          <template #label>
            <div>
              <div class="font-weight-medium">
                {{ profileName(p) }}<span v-if="p === recommended" data-testid="fsetup-recommendation">{{ t("fs.recommended") }}</span>
              </div>
              <div class="text-body-medium">{{ hint(p) }}</div>
            </div>
          </template>
        </v-radio>
      </v-radio-group>
      <CudaDevicePicker />
      <WizardModels />
    </div>
    <template v-else>
      <CudaDevicePicker />
      <WizardModels />
    </template>
  </div>
</template>
