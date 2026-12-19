<script setup lang="ts">
import { mdiAlertOutline, mdiCheckCircleOutline, mdiMinusCircleOutline } from "@mdi/js";
import { computed } from "vue";
import type { Diagnostics } from "../../api/setup";
import { useSetupText } from "./useSetupText";

/**
 * What the F-B diagnostics found on this PC, as states (UX-004/005): GPU with its driver and the
 * runtime check underneath it, memory and free disk. Problems that need the person (missing VC++
 * runtime, unknown NVIDIA driver, an OS that cannot build environments) stay visible with the
 * official source; normal facts (VC++ present, every probe value, the recommendation's reasons)
 * are in the folded details. Nothing here says "ready": a runtime check is not a verification.
 */
const props = defineProps<{ diag: Diagnostics; idPrefix?: string }>();
const { t, code, tri, bytes, profileName } = useSetupText();
const id = (name: string) => `${props.idPrefix ?? "fsetup"}-${name}`;

const gpu = computed(() => props.diag.gpu);
const runtime = computed(() => props.diag.runtime);
const vc = computed(() => props.diag.vcredist);
const vcProblem = computed(() => vc.value !== null && (vc.value.state === "missing" || vc.value.state === "partial"));
const driverMissing = computed(() => props.diag.recommendation?.reasonCodes.includes("nvidia_driver_unknown") === true);
const runtimeText = computed(() => {
  const r = runtime.value;
  if (props.diag.runtimePhase === "running") return t("fs.diag.runtimeRunning");
  if (!r) return t("fs.diag.runtimeNotRun");
  if (r.profile === "intel") {
    return [t("fs.diag.vulkan", { value: tri(r.vulkan) }), t("fs.diag.xpu", { value: tri(r.torchXpu) }), t("fs.diag.openvino", { value: tri(r.openvinoGpu) })].join(t("fs.sep"));
  }
  return [t("fs.diag.ct2", { value: tri(r.ctranslate2Cuda) }), t("fs.diag.torch", { value: tri(r.torchCuda) })].join(t("fs.sep"));
});
const runtimeReason = computed(() => (runtime.value?.reasonCode && runtime.value.ctranslate2Cuda === null ? code("fs.reason", runtime.value.reasonCode) : null));
const showRuntime = computed(() => gpu.value?.state === "detected" || runtime.value !== null || props.diag.runtimePhase === "running");
</script>

<template>
  <div class="u-stack u-tight">
    <dl class="p-dl text-body-medium" :data-testid="id('detected')">
      <dt>{{ t("fs.diag.gpu") }}</dt>
      <dd :data-testid="id('gpu')">
        <span v-if="!gpu">{{ t("fs.tri.unknown") }}</span>
        <span v-else-if="gpu.state === 'unknown'" :data-testid="id('gpu-unknown')">{{ code("fs.reason", gpu.reasonCode) || t("fs.tri.unknown") }}</span>
        <span v-else-if="gpu.state === 'none'"><v-icon :icon="mdiMinusCircleOutline" size="small" aria-hidden="true" /> {{ t("fs.diag.noGpu") }}</span>
        <div v-for="(a, i) in gpu?.adapters ?? []" :key="i" :data-testid="id(`adapter-${i}`)">
          <v-icon :icon="mdiCheckCircleOutline" size="small" aria-hidden="true" /> {{ a.name }}<template v-if="a.driverVersion">{{ t("fs.sep") }}<span class="text-body-small">{{ t("fs.diag.driver", { version: a.driverVersion }) }}</span></template>
        </div>
        <div v-if="showRuntime" class="text-body-medium" :data-testid="id('runtime')">
          <span class="text-medium-emphasis">{{ t("fs.diag.runtimeLabel") }}</span>
          <span v-if="runtimeReason" :data-testid="id('runtime-reason')">{{ runtimeReason }}</span>
          <span v-else>{{ runtimeText }}</span>
          <span v-if="runtime && runtime.attempts > 1" :data-testid="id('runtime-retried')">{{ t("fs.sep") }}{{ t("fs.diag.retried") }}</span>
        </div>
      </dd>
      <dt>{{ t("fs.diag.memory") }}</dt>
      <dd :data-testid="id('memory')">{{ bytes(diag.memoryTotalBytes) || t("fs.tri.unknown") }}</dd>
      <dt>{{ t("fs.diag.disk") }}</dt>
      <dd :data-testid="id('disk')">{{ bytes(diag.diskFreeBytes) || t("fs.tri.unknown") }}</dd>
    </dl>
    <p v-if="!diag.os.venvBuildSupported" class="p-reason text-body-medium" :data-testid="id('os-limited')">
      <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />{{ t("fs.diag.osLimited") }}
    </p>
    <div v-if="driverMissing" class="p-reason text-body-medium" role="note" :data-testid="id('driver-missing')">
      <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />
      <span>{{ t("fs.diag.driverMissing") }} <code class="u-break">{{ gpu?.driverDownloadUrl }}</code></span>
    </div>
    <div v-if="vcProblem && vc" class="p-reason text-body-medium" role="note" :data-testid="id('vcredist-missing')">
      <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />
      <span>{{ t("fs.vc.fix", { state: code("fs.vc", vc.state) }) }} <code class="u-break">{{ vc.downloadUrl }}</code></span>
    </div>
    <details class="u-more" :data-testid="id('diag-details')">
      <summary>{{ t("fs.detail.diagTitle") }}</summary>
      <div>
        <dl class="p-dl text-body-medium">
          <dt>{{ t("fs.diag.vcredist") }}</dt>
          <dd :data-testid="id('vcredist')">{{ code("fs.vc", vc?.state ?? "unknown") }}<span v-if="vc?.version"> ({{ vc.version }})</span></dd>
          <template v-if="runtime">
            <dt>{{ t("fs.diag.runtimeProfile") }}</dt>
            <dd>{{ runtime.profile ?? "—" }}<span v-if="runtime.cudaDeviceCount !== null">{{ t("fs.sep") }}{{ t("fs.diag.cudaDevices", { n: runtime.cudaDeviceCount }) }}</span></dd>
            <dt>{{ t("fs.diag.runtime") }}</dt>
            <dd>{{ runtimeText }}<span v-if="runtime.reasonCode"> ({{ runtime.reasonCode }})</span></dd>
          </template>
          <template v-if="diag.recommendation">
            <dt>{{ t("fs.diag.recommendedProfile") }}</dt>
            <dd :data-testid="id('recommendation-detail')">
              {{ profileName(diag.recommendation.profile) }}
              <ul class="p-bullets">
                <li v-for="c in diag.recommendation.reasonCodes" :key="c">{{ code("fs.reason", c) }}</li>
              </ul>
            </dd>
          </template>
          <template v-for="(a, i) in gpu?.adapters ?? []" :key="i">
            <dt>{{ t("fs.diag.adapter", { n: i + 1 }) }}</dt>
            <dd>{{ a.vendor }} · {{ a.name }}<span v-if="a.driverVersion"> · {{ a.driverVersion }}</span></dd>
          </template>
          <dt>{{ t("fs.diag.os") }}</dt>
          <dd>{{ diag.os.platform }}</dd>
          <dt>{{ t("fs.diag.generation") }}</dt>
          <dd>{{ diag.generation }} · {{ diag.phase }}</dd>
        </dl>
      </div>
    </details>
  </div>
</template>
