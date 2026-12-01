<script setup lang="ts">
import iconUrl from "../../assets/utteran.svg";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import type { SetupMode } from "../../domain/v1/setup";
import { useSetupText } from "./useSetupText";

/**
 * First page of the first run (prototype `WizardWelcome.vue`, UX-001/002/003): what happens, and
 * the setup method as a primary radio group with one short line under each option. The method is
 * not the app's Normal/Expert mode; the next page can switch it without losing a choice.
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t } = useSetupText();
</script>

<template>
  <div class="u-stack p-wizard__page" data-testid="fsetup-welcome">
    <div class="u-row">
      <img :src="iconUrl" width="40" height="40" alt="" class="p-appicon" />
      <h2 class="p-wizard__title">{{ t("ui3.setup.welcomeTitle") }}</h2>
    </div>
    <p class="text-body-large">{{ t("ui3.setup.welcome") }}</p>
    <v-radio-group
      :model-value="state.mode === 'custom' ? 'custom' : 'standard'"
      :label="t('ui3.setup.method')"
      hide-details
      data-testid="fsetup-choice"
      @update:model-value="(m: unknown) => m && setup.setMode(m as SetupMode)"
    >
      <v-radio value="standard" color="primary" data-testid="fsetup-mode-standard">
        <template #label>
          <div>
            <div class="font-weight-medium">{{ t("fs.mode.standard") }}</div>
            <div class="text-body-medium">{{ t("ui3.setup.standardBody") }}</div>
          </div>
        </template>
      </v-radio>
      <v-radio value="custom" color="primary" data-testid="fsetup-mode-custom">
        <template #label>
          <div>
            <div class="font-weight-medium">{{ t("fs.mode.custom") }}</div>
            <div class="text-body-medium">{{ t("ui3.setup.customBody") }}</div>
          </div>
        </template>
      </v-radio>
    </v-radio-group>
  </div>
</template>
