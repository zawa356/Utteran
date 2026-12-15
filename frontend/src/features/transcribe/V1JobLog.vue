<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { JobV1 } from "../../api/v1Resources";
import { useCore, useI18n } from "../../composables/core";

const { job } = defineProps<{ job: JobV1 }>();
const { api } = useCore().v1!;
const { t } = useI18n();
const selection = ref<string | null>(null);
const attempt = computed(() => selection.value ?? job.attemptIds?.at(-1) ?? null);
const result = ref<Awaited<ReturnType<typeof api.openJobLogFolder>> | null>(null);
const phase = ref<"idle" | "pending" | "done" | "failed">("idle");
watch(() => job.id, () => { selection.value = null; });
watch(() => [job.id, attempt.value], () => { result.value = null; phase.value = "idle"; });

async function openLog(): Promise<void> {
  const id = job.id;
  const requested = attempt.value;
  phase.value = "pending";
  try {
    const found = await api.openJobLogFolder(id, requested);
    if (job.id !== id || attempt.value !== requested) return;
    result.value = found;
    phase.value = "done";
  } catch {
    if (job.id === id && attempt.value === requested) phase.value = "failed";
  }
}
</script>

<template>
  <div class="u-stack u-tight" data-testid="v1-job-log">
    <div class="u-row">
      <label v-if="job.attemptIds && job.attemptIds.length > 1" class="u-row text-body-2">
        {{ t("fs.diag.attempt") }}
        <select v-model="selection" data-testid="v1-job-log-attempt">
          <option :value="null">{{ t("log.latestAttempt") }}</option>
          <option v-for="(attemptId, index) in job.attemptIds" :key="attemptId" :value="attemptId">#{{ index + 1 }}</option>
        </select>
      </label>
      <v-btn variant="outlined" size="small" :loading="phase === 'pending'" data-testid="v1-job-log-open" @click="openLog">{{ t("log.open") }}</v-btn>
    </div>
    <div v-if="result?.file" class="text-body-small p-break" role="status" data-testid="v1-job-log-location">
      <p><code>{{ result.file }}</code> · {{ t("log.findAttempt", { id: result.attemptId ?? job.id }) }}</p>
      <p v-if="result.attemptId && !result.workerRecorded">{{ t("log.workerMissing") }}</p>
      <p v-if="result.reason === 'log_in_other_location'" data-testid="v1-job-log-reason">{{ t("log.reason.log_in_other_location") }}</p>
      <p v-if="!result.opened">{{ t("log.attemptOpenFailed") }}</p>
    </div>
    <p v-else-if="phase === 'done'" class="text-body-small p-break" role="status" data-testid="v1-job-log-reason">{{ t(`log.reason.${result?.reason ?? "unknown"}`) }}</p>
    <p v-else-if="phase === 'failed'" class="text-body-small p-break" role="alert">{{ t("log.attemptOpenFailed") }}</p>
  </div>
</template>
