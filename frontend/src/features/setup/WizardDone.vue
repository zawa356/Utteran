<script setup lang="ts">
import { mdiCheckCircleOutline } from "@mdi/js";
import { computed } from "vue";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import OperationDetails from "./OperationDetails.vue";
import SetupReadiness from "./SetupReadiness.vue";
import { useSetupText } from "./useSetupText";

/**
 * Completion (prototype `WizardDone.vue`; owner 2026-12-01): one heading, then whether
 * transcription can run now (the readiness the controller asked for after the success — setup
 * success alone is never shown as "ready") and the next action, which is the primary "Done" at the
 * bottom right of the footer. "Check again" is secondary. Per-model results (names, reused or
 * fetched) and every id are in the folded details; no second success banner.
 */
defineProps<{ firstRun?: boolean }>();
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t } = useSetupText();
const op = computed(() => state.value.operation!);
</script>

<template>
  <div class="u-stack p-wizard__page" data-testid="fsetup-operation" :data-status="op.status">
    <div class="u-row">
      <v-icon :icon="mdiCheckCircleOutline" color="success" aria-hidden="true" />
      <h2 class="p-wizard__title" role="status" data-testid="fsetup-succeeded">{{ t("fs.done.title") }}</h2>
    </div>
    <SetupReadiness />
    <p v-if="state.defaults.phase === 'created'" class="text-body-medium" data-testid="fsetup-defaults-created">{{ t("fs.defaults.created") }}</p>
    <p v-if="state.defaults.phase === 'kept'" class="text-body-medium" data-testid="fsetup-defaults-kept">{{ t("fs.defaults.kept") }}</p>
    <ErrorAlert
      v-if="state.defaults.phase === 'error' && state.defaults.error"
      :error="state.defaults.error"
      :title="t('fs.defaults.failed')"
      testid="fsetup-defaults-error"
      :retry-label="t('fs.defaults.retry')"
      :on-retry="() => setup.retryDefaults()"
    />
    <OperationDetails :op="op" />
  </div>
</template>
