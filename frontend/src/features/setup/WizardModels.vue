<script setup lang="ts">
import { computed } from "vue";
import { PROFILE_KINDS, type ProfileKind } from "../../api/setup";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { ASR_MODELS, initialChoice, nativeProfile, NATIVE_MODELS, VERIFIABLE_PROFILES, WORKER_MODELS, type NativeVariant } from "../../domain/v1/setup";
import type { MessageKey } from "../../i18n";
import { useSetupText } from "./useSetupText";

/**
 * Model choice (prototype `WizardModels.vue`, UX-006/008). Standard: the recommended model is shown
 * in a visible select next to its label and can be changed there. Custom: runtime, ASR variant
 * (Intel), several models (those the worker cannot load are "download only") and the main one.
 * Only the models the setup can verify are offered (UX-007: no unsupported model is listed).
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t, profileName } = useSetupText();
const choice = computed(() => state.value.choice);
const custom = computed(() => state.value.mode === "custom");
const native = computed(() => nativeProfile(choice.value.profile));
const workerModels = computed<readonly string[]>(() => (native.value ? NATIVE_MODELS : WORKER_MODELS));
const modelChoices = computed<readonly string[]>(() => (native.value ? NATIVE_MODELS : ASR_MODELS));
const recommendedModel = computed(() => initialChoice(choice.value.profile).primary);
const modelTitle = (m: string) => (m === recommendedModel.value ? t("ui3.setup.modelRecommended", { model: m }) : m);
const standardItems = computed(() => workerModels.value.map((m) => ({ value: m, title: modelTitle(m) })));
const primaryItems = computed(() => choice.value.models.filter((m) => workerModels.value.includes(m)).map((m) => ({ value: m, title: m })));
const profiles = computed(() =>
  PROFILE_KINDS.map((value) => ({
    value,
    title: profileName(value),
    props: { disabled: !VERIFIABLE_PROFILES.includes(value), subtitle: VERIFIABLE_PROFILES.includes(value) ? undefined : t("fs.profile.unsupported") },
  })),
);
const variants = computed(() => (["vulkan", "openvino_vulkan", "openvino"] as NativeVariant[]).map((value) => ({ value, title: t(`fs.variant.${value}` as MessageKey) })));

function toggleModel(model: string, on: boolean | null): void {
  const models = on ? [...new Set([...choice.value.models, model])] : choice.value.models.filter((m) => m !== model);
  if (models.length === 0) return;
  const primary = models.includes(choice.value.primary) ? choice.value.primary : (models.find((m) => workerModels.value.includes(m)) ?? choice.value.primary);
  setup.edit({ models, primary });
}
</script>

<template>
  <section class="u-stack" :aria-label="t('ui3.setup.models')" data-testid="fsetup-models-step" :data-method="custom ? 'custom' : 'standard'">
    <template v-if="!custom">
      <v-select
        :label="t('ui3.setup.model')"
        :items="standardItems"
        :model-value="choice.primary"
        class="u-setup-field"
        data-testid="fsetup-standard-model"
        @update:model-value="(m: string) => setup.edit({ primary: m, models: [m] })"
      />
    </template>
    <template v-else>
      <div class="u-setup-fields">
        <v-select
          :label="t('ui3.setup.runtime')"
          :items="profiles"
          :model-value="choice.profile"
          class="u-setup-field"
          data-testid="fsetup-profile"
          @update:model-value="(p: ProfileKind) => setup.edit({ profile: p })"
        />
        <v-select
          v-if="choice.profile === 'intel'"
          :label="t('fs.choice.variant')"
          :items="variants"
          :model-value="choice.variant ?? 'vulkan'"
          class="u-setup-field"
          data-testid="gsetup-variant"
          @update:model-value="(variant: NativeVariant) => setup.edit({ variant })"
        />
      </div>
      <fieldset class="p-fieldset" data-testid="fsetup-models">
        <legend class="text-body-medium font-weight-medium">{{ t("fs.choice.models") }}</legend>
        <v-checkbox
          v-for="m in modelChoices"
          :key="m"
          :model-value="choice.models.includes(m)"
          color="primary"
          hide-details
          :data-testid="`fsetup-model-${m}`"
          @update:model-value="(on: boolean | null) => toggleModel(m, on)"
        >
          <template #label>
            <span>
              <span class="font-weight-medium">{{ m }}</span>
              <span v-if="m === recommendedModel" class="text-body-medium">{{ t("fs.recommended") }}</span>
              <span v-if="!workerModels.includes(m)" class="text-body-medium"> · {{ t("fs.choice.downloadOnly") }}</span>
            </span>
          </template>
        </v-checkbox>
      </fieldset>
      <v-select
        v-if="primaryItems.length > 1"
        :label="t('fs.choice.primary')"
        :items="primaryItems"
        :model-value="choice.primary"
        class="u-setup-field"
        data-testid="fsetup-primary"
        @update:model-value="(p: string) => setup.edit({ primary: p })"
      />
    </template>
  </section>
</template>

<style scoped>
/* One width for the setup's selects so labels and values line up (UX-008). */
.u-setup-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-start;
}
.u-setup-field {
  flex: 0 1 320px;
  max-width: 320px;
  min-width: 200px;
}
</style>
