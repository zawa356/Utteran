<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { SetupOperation } from "../../api/setup";
import { toApiError } from "../../domain/operation";
import { useCore, useI18n } from "../../composables/core";

const { setup } = useCore().v1!;
const { t } = useI18n();
const operations = ref<SetupOperation[] | null>(null);
const selectedId = ref("");
const selected = computed(() => operations.value?.find(operation => operation.id === selectedId.value));
const selectedAttempt = ref("");
const file = ref<string | null>(null);
const phase = ref<"idle" | "loading" | "opening" | "missing" | "error">("idle");
watch(selectedId, () => { selectedAttempt.value = selected.value?.attempts.at(-1)?.id ?? ""; });
watch(selectedAttempt, () => { file.value = null; phase.value = "idle"; });

async function load(): Promise<void> {
  phase.value = "loading";
  try {
    // Newest first: the operation to diagnose is usually the latest one.
    operations.value = (await setup.logOperations())
      .filter(operation => operation.attempts.length > 0)
      .sort((a, b) => b.createdAt.localeCompare(a.createdAt));
    if (!selected.value) selectedId.value = operations.value[0]?.id ?? "";
    phase.value = "idle";
  } catch {
    phase.value = "error";
  }
}
async function open(): Promise<void> {
  const id = selectedId.value;
  const attempt = selectedAttempt.value;
  if (!id || !attempt) return;
  phase.value = "opening";
  file.value = null;
  try {
    const opened = await setup.openLogFolder(id, attempt);
    if (selectedId.value === id && selectedAttempt.value === attempt) {
      file.value = opened;
      phase.value = "idle";
    }
  } catch (error) {
    if (selectedId.value === id && selectedAttempt.value === attempt) {
      phase.value = toApiError(error).code === "diagnostic_log_missing" ? "missing" : "error";
    }
  }
}
</script>

<template>
  <details class="u-stack" data-testid="setup-log-history">
    <summary>{{ t("log.setupHistory") }}</summary>
    <div class="u-row mt-2">
      <v-btn variant="outlined" size="small" :loading="phase === 'loading'" :disabled="phase === 'opening'" data-testid="setup-log-history-load" @click="load">
        {{ t("log.loadSetupHistory") }}
      </v-btn>
      <template v-if="operations?.length">
        <label class="u-row text-body-2">
          {{ t("log.setupOperation") }}
          <select v-model="selectedId" data-testid="setup-log-history-operation">
            <option v-for="operation in operations" :key="operation.id" :value="operation.id">
              {{ operation.createdAt }} · {{ operation.profileKind }} · {{ operation.id }}
            </option>
          </select>
        </label>
        <label class="u-row text-body-2">
          {{ t("fs.diag.attempt") }}
          <select v-model="selectedAttempt" data-testid="setup-log-history-attempt">
            <option v-for="attempt in selected?.attempts" :key="attempt.id" :value="attempt.id">#{{ attempt.number }}</option>
          </select>
        </label>
        <v-btn variant="outlined" size="small" :loading="phase === 'opening'" :disabled="!selectedAttempt || phase === 'loading'" data-testid="setup-log-history-open" @click="open">{{ t("log.open") }}</v-btn>
      </template>
    </div>
    <p v-if="file" class="text-body-2 p-break" role="status">{{ t("fs.diag.logFile", { file }) }} {{ t("log.findAttempt", { id: selectedAttempt }) }}</p>
    <p v-else-if="phase === 'missing'" class="text-body-2" role="status">{{ t("log.attemptMissing") }}</p>
    <p v-else-if="phase === 'error'" class="text-body-2" role="alert">{{ t(operations ? "log.attemptOpenFailed" : "log.setupHistoryFailed") }}</p>
    <p v-else-if="operations?.length === 0" class="text-body-2" role="status">{{ t("log.setupHistoryEmpty") }}</p>
  </details>
</template>
