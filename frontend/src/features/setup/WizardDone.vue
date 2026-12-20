<script setup lang="ts">
import { mdiCheckCircleOutline } from "@mdi/js";
import { computed, ref } from "vue";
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
const v1 = core.v1!;
const library = useStore(v1.library.store);

/**
 * #127 P2-1: the run verified a chosen GPU but the existing processing settings were kept (they
 * are never changed). The person can make a new CUDA Policy on that GPU and use it; nothing is
 * overwritten and the old Policy and its history stay as they are.
 */
const verifiedGpu = computed(() => {
  void state.value;
  return state.value.mode === "verify" ? null : (setup.planFor(op.value)?.verification?.cudaDevice ?? null);
});
const offerGpuPolicy = computed(
  () => verifiedGpu.value !== null && state.value.defaults.phase === "kept" && library.value.policy.item?.cudaDevice?.ref !== verifiedGpu.value.ref,
);
const gpuPolicyCreated = ref(false);
/** Name and memory: GPUs of the same model are told apart by their memory. */
const gpuLabel = computed(() => {
  const gpu = verifiedGpu.value;
  if (!gpu) return "";
  return gpu.memoryBytes === null ? gpu.name : `${gpu.name} · ${t("fs.gpu.memory", { gb: (gpu.memoryBytes / 1024 ** 3).toFixed(1) })}`;
});
async function useGpuPolicy(): Promise<void> {
  const gpu = verifiedGpu.value;
  if (!gpu || library.value.createPolicy.phase === "pending") return;
  if (await v1.library.createCudaPolicy(t("fs.gpu.policyName", { name: gpu.name }), gpu)) {
    gpuPolicyCreated.value = true;
    await setup.checkReadiness();
  }
}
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
    <div v-if="offerGpuPolicy || gpuPolicyCreated" class="u-stack u-tight" data-testid="fsetup-gpu-policy">
      <p v-if="gpuPolicyCreated" role="status" class="text-body-medium" data-testid="fsetup-gpu-policy-created">{{ t("fs.gpu.policyCreated", { name: gpuLabel }) }}</p>
      <template v-else>
        <p class="text-body-medium">{{ t("fs.gpu.policyOffer", { name: gpuLabel }) }}</p>
        <div>
          <v-btn variant="outlined" :loading="library.createPolicy.phase === 'pending'" data-testid="fsetup-gpu-policy-create" @click="useGpuPolicy">{{ t("fs.gpu.policyCreate") }}</v-btn>
        </div>
        <ErrorAlert v-if="library.createPolicy.error" :error="library.createPolicy.error" testid="fsetup-gpu-policy-error" />
      </template>
    </div>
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
