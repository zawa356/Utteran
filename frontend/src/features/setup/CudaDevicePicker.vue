<script setup lang="ts">
import { computed } from "vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { cudaChoiceRequired, cudaChoices, isTerminal, toSelection } from "../../domain/v1/setup";
import { useSetupText } from "./useSetupText";

/**
 * #126: on a host with several NVIDIA GPUs the CUDA setup runs on one GPU the person chooses
 * (never automatic). Only GPUs attested by UUID are offered, by physical name and memory; the
 * others are shown disabled. The choice travels as an opaque reference only.
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t } = useSetupText();

const diag = computed(() => state.value.diagnostics.data);
const shown = computed(() => cudaChoiceRequired(state.value.choice, diag.value));
const choices = computed(() => cudaChoices(diag.value));
const locked = computed(() => state.value.operation !== null && !isTerminal(state.value.operation));
const selected = computed(() => state.value.choice.cudaDevice?.ref ?? null);
const gib = (bytes: number | null) => (bytes === null ? t("fs.gpu.memoryUnknown") : t("fs.gpu.memory", { gb: (bytes / 1024 ** 3).toFixed(1) }));
const sameName = (name: string | null) => choices.value.filter((c) => c.name === name).length > 1;
const label = (c: { index: number; name: string | null; memoryBytes: number | null }) =>
  c.name === null ? t("fs.gpu.unverified") : `${c.name} (${gib(c.memoryBytes)})${sameName(c.name) ? t("fs.gpu.position", { n: c.index + 1 }) : ""}`;

function choose(ref: unknown): void {
  const choice = choices.value.find((c) => c.ref === ref);
  const value = choice ? toSelection(choice) : null;
  if (value) setup.edit({ cudaDevice: value });
}
</script>

<template>
  <section v-if="shown" class="u-stack u-tight" data-testid="fsetup-cuda-device" :aria-label="t('fs.gpu.title')">
    <v-radio-group
      :model-value="selected"
      :label="t('fs.gpu.title')"
      :disabled="locked"
      hide-details
      @update:model-value="choose"
    >
      <v-radio
        v-for="c in choices"
        :key="c.index"
        :value="c.ref ?? `unverified-${c.index}`"
        :disabled="!c.selectable"
        color="primary"
        :data-testid="`fsetup-cuda-device-${c.index}`"
        :label="label(c)"
      />
    </v-radio-group>
    <p class="text-body-medium" data-testid="fsetup-cuda-device-hint">{{ t("fs.gpu.hint") }}</p>
    <p v-if="!selected" role="status" class="text-body-medium p-reason" data-testid="fsetup-cuda-device-required">{{ t("fs.gpu.required") }}</p>
  </section>
</template>
