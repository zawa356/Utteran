<script setup lang="ts">
import { mdiAlertOutline, mdiCheckCircleOutline, mdiSendOutline } from "@mdi/js";
import { computed, onUnmounted, ref, watch } from "vue";
import { fileName } from "../../api/legacyJobs";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useCodeText } from "../../composables/v1";
import type { BatchIssue } from "../../domain/v1/batchJobs";
import type { MessageKey } from "../../i18n";
import type { JsonObject } from "../../api/v1Resources";
import { canonical } from "../../domain/v1/settings";
import V1Verify from "./V1Verify.vue";

/**
 * S5-B (`--next-ui-v1`): the selected rows as one atomic B7 batch. Two steps like the single job:
 * "check all" (B5 validation + B7 resolution for every file) → "submit" (one request, all or none).
 * After acceptance the jobs are followed in the board below; this panel does not poll.
 */
const core = useCore();
const batch = core.v1!.batch;
const board = core.v1!.board;
const s = useStore(batch.store);
const queueGate = useStore(core.v1!.queueGate.store);
const inputs = useStore(core.inputs.store);
const form = useStore(core.transcription.store);
const library = useStore(core.v1!.library.store);
// E-B: a workset transition holds admissions (the buttons follow it).
const worksets = useStore(core.v1!.worksets.store);
const { t, issue } = useCodeText();

const evaluation = computed(() => {
  void [inputs.value, form.value, library.value];
  return batch.evaluate();
});
const busy = computed(() => s.value.step === "validating" || s.value.step === "resolving" || s.value.step === "submitting");
const clock = ref(Date.now());
let timer: ReturnType<typeof setInterval> | null = null;
watch(
  () => s.value.step === "resolved",
  (resolved) => {
    if (timer) clearInterval(timer);
    timer = resolved ? setInterval(() => (clock.value = Date.now()), 1000) : null;
    clock.value = Date.now();
  },
  { immediate: true },
);
onUnmounted(() => timer && clearInterval(timer));
const canPrepare = computed(() => {
  void [s.value, evaluation.value, worksets.value];
  return batch.canPrepare();
});
const stale = computed(() => {
  void [s.value, evaluation.value];
  return batch.isStale();
});
const expired = computed(() => {
  void [s.value, clock.value];
  return batch.isExpired();
});
const canSubmit = computed(() => {
  void [s.value, clock.value, evaluation.value, queueGate.value, worksets.value];
  return batch.canSubmit();
});
const count = computed(() => s.value.prepared?.files.length ?? evaluation.value.count);
const stageTitle = computed(() => (s.value.failedAt ? t(`v1.stage.${s.value.failedAt}` as MessageKey) : ""));
/** The resolved route of one prepared file (model, device) and its warnings. */
const specOf = (fileId: string) => s.value.prepared?.resolution?.files.find((f) => f.clientFileId === fileId)?.spec ?? null;
const reviewWarnings = computed(() => batch.needsReview());
/** Distinct effective settings of the files refused for want of runnable evidence (#96 P1). */
const verifyScopes = computed(() => {
  const p = s.value.prepared;
  if (s.value.step !== "rejected" || s.value.failedAt !== "resolution" || s.value.error?.code !== "execution_unavailable" || !p) return [];
  const indexes = new Set(s.value.error.issues.map((i) => /^\/files\/(\d+)/.exec(i.path)?.[1]).filter((x): x is string => x !== undefined).map(Number));
  const seen = new Map<string, JsonObject>();
  p.files.forEach((f, i) => {
    if (indexes.size === 0 || indexes.has(i)) seen.set(canonical(f.effective), f.effective);
  });
  return [...seen.values()];
});
const nameOf = (rowId: string) => fileName(inputs.value.rows.find((r) => r.clientFileId === rowId)?.inputPath ?? "") ?? "?";
function issueText(i: BatchIssue): string {
  switch (i.field) {
    case "preset":
    case "policy":
      return `${t(`v1.field.${i.field}` as MessageKey)}: ${t(`v1.problem.${i.problem}` as MessageKey)}`;
    case "rows":
      return t(`v1.batch.issue.${i.problem}` as MessageKey);
    case "device":
      return t("v1.batch.rowIssue.device", { file: nameOf(i.rowId) });
    default:
      return t(`v1.batch.rowIssue.${i.field}` as MessageKey, { file: nameOf(i.rowId), problem: t(`tx.path.${i.problem}` as MessageKey) });
  }
}
// A newly accepted batch appears in the board without waiting for the next poll.
watch(
  () => s.value.step,
  (step) => {
    if (step !== "accepted") return;
    void board.refresh();
    // The submission moved the queue revision: the queue panel must not keep a stale one
    // (its explicit "resume" is a CAS on that revision).
    void core.v1!.job.loadQueue();
  },
);
</script>

<template>
  <section class="u-stack" aria-labelledby="v1-batch-heading" data-testid="v1-batch" :data-step="s.step">
    <h3 id="v1-batch-heading" class="p-sr-only">{{ t("v1.batch.title") }}</h3>
    <!-- #96 (prototype QueuePane "submit"): one click starts the batch; it stops for anything the person must see first. -->
    <v-btn v-if="s.step !== 'resolved' || stale || expired" color="primary" size="large" block :prepend-icon="mdiSendOutline" :disabled="!canPrepare" :loading="busy" data-testid="v1-batch-start" @click="batch.start()">{{ t("ui3.batch.start", { count: evaluation.count }) }}</v-btn>
    <v-btn v-else color="primary" size="large" block :prepend-icon="mdiSendOutline" :disabled="!canSubmit" data-testid="v1-batch-submit" @click="batch.submit()">{{ t("v1.batch.submit", { count }) }}</v-btn>
    <p class="p-sr-only" data-testid="v1-batch-count">{{ t("v1.batch.count", { count: evaluation.count }) }}</p>
    <div v-for="(i, index) in evaluation.issues" :key="index" class="p-feedback" data-testid="v1-batch-issues">
      <v-icon :icon="mdiAlertOutline" size="small" aria-hidden="true" />
      <span class="p-break">{{ issueText(i) }}</span>
    </div>
    <div class="u-row">
      <v-btn variant="text" color="primary" :disabled="!canPrepare || busy" data-testid="v1-batch-check" @click="batch.prepare()">{{ s.step === "resolved" ? t("ui3.run.recheck") : t("ui3.run.review") }}</v-btn>
      <v-btn v-if="s.prepared && !busy && s.step !== 'unknown'" variant="text" data-testid="v1-batch-reset" @click="batch.reset()">{{ t("v1.batch.reset") }}</v-btn>
    </div>
    <p v-if="s.step === 'validating'" role="status" class="text-body-medium">{{ t("v1.batch.validating", { count }) }}</p>
    <p v-if="s.step === 'resolving'" role="status" class="text-body-medium">{{ t("v1.batch.resolving", { count }) }}</p>
    <p v-if="s.step === 'submitting'" role="status" class="text-body-medium">{{ t("v1.batch.submitting", { count }) }}</p>

    <div v-if="s.prepared && s.step !== 'accepted'" class="u-stack u-tight u-batch-prepared" data-testid="v1-batch-prepared">
      <ul class="text-body-medium u-notes">
        <li v-for="(file, index) in s.prepared.files" :key="file.fileId" class="u-break" data-testid="v1-batch-file" :data-mismatch="s.mismatched.includes(file.rowId)">
          {{ t("v1.batch.file", { file: fileName(file.inputPath) ?? "?", folder: file.outputDir }) }}
          <span v-if="((s.prepared.session.files as { overrides: unknown[] }[])[index]?.overrides.length ?? 0) > 0" class="text-body-small">
            · {{ t("v1.batch.fileOverrides", { count: (s.prepared.session.files as { overrides: unknown[] }[])[index]!.overrides.length }) }}
          </span>
          <ul v-if="s.prepared.validation?.files[index]" class="text-body-small u-notes" data-testid="ea-batch-validation">
            <li v-for="item in [...s.prepared.validation.files[index]!.issues, ...s.prepared.validation.files[index]!.warnings]" :key="item.path + item.code">{{ issue(item) }}</li>
          </ul>
          <template v-if="specOf(file.fileId)">
            <div class="text-body-small" data-testid="v1-batch-route">{{ t("ui3.run.willRun", { backend: specOf(file.fileId)!.backend, model: specOf(file.fileId)!.modelId, device: t(`ui3.device.${specOf(file.fileId)!.device}` as MessageKey), compute: specOf(file.fileId)!.computeType }) }}</div>
            <ul v-if="specOf(file.fileId)!.warnings.length" class="text-body-small u-notes text-warning" data-testid="v1-batch-resolution-warnings">
              <li v-for="w in specOf(file.fileId)!.warnings" :key="w.path + w.code">{{ issue(w) }}</li>
            </ul>
          </template>
        </li>
      </ul>
      <v-alert v-if="s.step === 'resolved' && !stale && !expired && reviewWarnings" type="warning" data-testid="v1-batch-review">{{ t("ui3.batch.review") }}</v-alert>
      <p v-else-if="s.step === 'resolved' && !stale && !expired" class="text-body-medium" data-testid="v1-batch-resolved">{{ t("v1.batch.resolved", { count }) }}</p>
      <v-alert v-if="s.step === 'resolved' && stale" type="warning" data-testid="v1-batch-stale">{{ t("v1.batch.stale") }}</v-alert>
      <v-alert v-else-if="s.step === 'resolved' && expired" type="warning" data-testid="v1-batch-expired">{{ t("v1.batch.expired") }}</v-alert>
    </div>

    <template v-if="s.step === 'rejected'">
      <v-alert v-if="s.mismatched.length > 0" type="error" data-testid="v1-batch-mismatch">{{ t("v1.batch.mismatch") }}</v-alert>
      <template v-else-if="s.error">
        <ErrorAlert :error="s.error" :title="t('v1.batch.rejected', { stage: stageTitle })" testid="v1-batch-rejected" />
        <ul v-if="s.error.issues.length > 0" class="text-body-medium u-notes" data-testid="v1-batch-rejected-issues">
          <li v-for="i in s.error.issues" :key="i.path + i.code">{{ issue(i) }}</li>
        </ul>
        <!-- #96 P1: the refused files' exact settings may only need a one-time verification -->
        <V1Verify v-if="verifyScopes.length > 0" :scopes="verifyScopes" />
      </template>
    </template>

    <v-alert v-if="s.step === 'unknown'" type="warning" data-testid="v1-batch-unknown">
      <p>{{ t("v1.batch.unknown") }}</p>
      <div class="u-row mt-2">
        <v-btn variant="outlined" data-testid="v1-batch-recheck" @click="batch.recheck()">{{ t("v1.unknown.recheck") }}</v-btn>
        <v-btn variant="text" data-testid="v1-batch-giveup" @click="batch.reset()">{{ t("v1.batch.giveUp") }}</v-btn>
      </div>
    </v-alert>

    <div v-if="s.step === 'accepted'" class="p-feedback" role="status" aria-live="polite" data-testid="v1-batch-accepted">
      <v-icon :icon="mdiCheckCircleOutline" color="success" size="small" aria-hidden="true" />
      <span>{{ t("v1.batch.accepted", { count: s.jobs.length }) }}</span>
    </div>
  </section>
</template>

<style scoped>
.u-batch-prepared {
  padding: 8px 10px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 4px;
}
</style>
