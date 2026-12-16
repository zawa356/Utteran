<script setup lang="ts">
import { computed } from "vue";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import type { DiarizationDevice } from "../../domain/v1/setup";
import type { MessageKey } from "../../i18n";
import SetupToken from "./SetupToken.vue";
import { useSetupText } from "./useSetupText";

/**
 * Optional features (prototype `WizardFeatures.vue`). Diarization on shows — on this page — its
 * device, the token (register here, or skip: diarization is then not set up this time and the
 * transcription setup continues, UX-012) and the model terms. Token and terms are two separate
 * requirements (UX-011): a stored token never accepts the terms. The speaker count is a job setting
 * and is not asked here (UX-009).
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t } = useSetupText();
const choice = computed(() => state.value.choice);
const devices = computed<DiarizationDevice[]>(() => {
  if (choice.value.profile === "intel") return ["auto", "xpu", "cpu"];
  if (choice.value.profile === "cuda") return ["auto", "cuda", "cpu"];
  return ["auto", "cpu"];
});
const deviceItems = computed(() => devices.value.map((value) => ({ value, title: t(`fs.diarizationDevice.${value}` as MessageKey) })));
</script>

<template>
  <div class="u-stack p-wizard__page" data-testid="fsetup-features">
    <h2 class="p-wizard__title">{{ t("ui3.setup.step.features") }}</h2>
    <div>
      <v-switch
        :label="t('fs.choice.diarization')"
        :model-value="choice.diarization"
        color="primary"
        hide-details
        data-testid="fsetup-diarization"
        @update:model-value="(on: boolean | null) => setup.edit({ diarization: on === true })"
      />
      <p class="text-body-medium">{{ t("fs.choice.diarizationHint") }}</p>
    </div>
    <section v-if="choice.diarization" class="p-inline-req u-stack" aria-labelledby="fsetup-req-heading" data-testid="fsetup-diarization-note">
      <h3 id="fsetup-req-heading" class="text-body-large font-weight-medium">{{ t("fs.choice.requirements") }}</h3>
      <v-select
        :label="t('fs.choice.diarizationDevice')"
        :items="deviceItems"
        :model-value="choice.diarizationDevice ?? 'auto'"
        class="u-setup-device"
        data-testid="gsetup-diarization-device"
        @update:model-value="(diarizationDevice: DiarizationDevice) => setup.edit({ diarizationDevice })"
      />
      <SetupToken @skip="setup.edit({ diarization: false })" />
      <v-checkbox
        :label="t('fs.choice.agreement')"
        :model-value="choice.agreementAccepted"
        color="primary"
        hide-details
        data-testid="fsetup-agreement"
        @update:model-value="(on: boolean | null) => setup.edit({ agreementAccepted: on === true })"
      />
    </section>
    <ErrorAlert v-if="state.plan.phase === 'error' && state.plan.error" :error="state.plan.error" :title="t('fs.plan.failed')" testid="fsetup-plan-error" />
  </div>
</template>

<style scoped>
.u-setup-device {
  max-width: 320px;
}
</style>
