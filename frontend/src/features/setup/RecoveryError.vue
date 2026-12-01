<script setup lang="ts">
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useSetupText } from "./useSetupText";

/**
 * #103 review P2-1: the setup state could not be read (recovery failed). Says what is not known
 * (whether a setup is running), why (the error and its code) and what to do ("Check again", a GET).
 * No new plan or start is offered meanwhile; leaving the wizard or closing the app stays possible.
 */
const setup = useCore().v1!.setup;
const state = useStore(setup.store);
const { t } = useSetupText();
</script>

<template>
  <div class="u-stack u-tight" data-testid="fsetup-recovery-error">
    <ErrorAlert
      v-if="state.recovery.error"
      :error="state.recovery.error"
      :title="t('fs.recovery.failedTitle')"
      testid="fsetup-recovery-alert"
    />
    <p class="text-body-medium">{{ t("fs.recovery.body") }}</p>
    <div class="u-row">
      <v-btn variant="tonal" color="primary" :loading="state.recovery.phase === 'pending'" :disabled="state.recovery.phase === 'pending'" data-testid="fsetup-recovery-retry" @click="setup.recover()">
        {{ t("fs.recovery.retry") }}
      </v-btn>
    </div>
  </div>
</template>
