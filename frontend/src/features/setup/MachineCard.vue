<script setup lang="ts">
import { computed } from "vue";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import MachineFacts from "./MachineFacts.vue";
import { useSetupText } from "./useSetupText";

/**
 * This PC (F-B diagnostics) as a profile card: GPU, driver and runtime check, memory, disk and the
 * problems that need the person; normal facts in the details. "Re-detect" on the page refreshes it
 * (one pass at a time on the server). Opening the page only reads the last result.
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t, profileName } = useSetupText();
const diag = computed(() => state.value.diagnostics.data);
const detecting = computed(() => state.value.diagnostics.phase === "pending" || diag.value?.phase === "running");
</script>

<template>
  <v-card tag="section" :aria-label="t('fs.machine.title')" data-testid="setup-machine">
    <div class="p-profile">
      <div class="u-row">
        <h2 class="text-body-large font-weight-medium">{{ t("fs.machine.title") }}</h2>
        <v-chip v-if="diag?.recommendation" label color="primary" variant="tonal" data-testid="setup-machine-recommended">
          {{ t("fs.machine.recommended", { profile: profileName(diag.recommendation.profile) }) }}
        </v-chip>
      </div>
      <div v-if="detecting" role="status" class="u-stack u-tight">
        <v-progress-linear indeterminate color="primary" :aria-label="t('fs.diag.running')" />
        <span class="text-body-medium">{{ t("fs.diag.running") }}</span>
      </div>
      <ErrorAlert v-if="state.diagnostics.phase === 'error' && state.diagnostics.error" :error="state.diagnostics.error" :title="t('fs.diag.failed')" testid="setup-diag-error" :on-retry="() => setup.loadDiagnostics()" />
      <MachineFacts v-if="diag && diag.phase !== 'idle'" :diag="diag" id-prefix="setup" />
      <p v-else-if="!detecting" class="text-body-medium" data-testid="setup-not-detected">{{ t("fs.diag.notDetected") }}</p>
    </div>
  </v-card>
</template>
