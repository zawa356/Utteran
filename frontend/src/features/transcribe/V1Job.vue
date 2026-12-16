<script setup lang="ts">
import { mdiAlertOutline, mdiClose, mdiInformationOutline, mdiPlay } from "@mdi/js";
import { computed, onUnmounted, ref, watch } from "vue";
import { fileName } from "../../api/legacyJobs";
import ErrorAlert from "../../components/ErrorAlert.vue";
import V1StatusChip from "../../components/V1StatusChip.vue";
import { useStore } from "../../composables/useStore";
import { useI18n } from "../../composables/core";
import { useCodeText, useV1 } from "../../composables/v1";
import V1Artifacts from "./V1Artifacts.vue";
import V1JobLog from "./V1JobLog.vue";
import V1Verify from "./V1Verify.vue";
import { summarize, V1_LANGUAGES } from "../../domain/v1/settings";
import type { MessageKey } from "../../i18n";

/**
 * S5-A (`--next-ui-v1`): the only start path in v1 mode, shared by Normal and Expert.
 * Two steps: "check" (B5 validation + B7 resolution) → "submit" (B7 job, the same frozen request).
 * The status is the last `GET /api/v1/jobs/{id}`; "accepted" is never "started" or "done".
 */
/** `bare` (#96): inside the Design Freeze "文字起こし" card — the card names the area. */
defineProps<{ bare?: boolean }>();
const { v1, job: s, inputs, evaluation, block, stale } = useV1();
const { t, reason, issue, status, formIssue } = useCodeText();
const { language } = useI18n();

const queueGate = useStore(v1.queueGate.store);
const worksets = useStore(v1.worksets.store);
const queueBusy = computed(() => queueGate.value.owner !== null);
const prepared = computed(() => s.value.prepared);
const resolution = computed(() => prepared.value?.resolution ?? null);
const spec = computed(() => resolution.value?.files[0]?.spec ?? null);
const busy = computed(() => s.value.step === "validating" || s.value.step === "resolving" || s.value.step === "submitting");
const canCheck = computed(() => evaluation.value.session !== null && block.value === null);

// Client clock for the token lifetime (the server decides; this only disables the button).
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
const secondsLeft = computed(() => (resolution.value ? Math.max(0, Math.floor((Date.parse(resolution.value.expiresAt) - clock.value) / 1000)) : 0));
const expired = computed(() => !!resolution.value && secondsLeft.value <= 0);
// The domain decides (resolved, fresh, unexpired, no open cancel); `s` and the clock make it re-evaluate.
const canSubmit = computed(() => {
  void [s.value, clock.value, evaluation.value, queueGate.value, worksets.value];
  return v1.job.canSubmit();
});

const effective = computed(() => (prepared.value ? summarize(prepared.value.effective) : null));
const stageTitle = computed(() => (s.value.failedAt ? t(`v1.stage.${s.value.failedAt}` as MessageKey) : ""));
const view = computed(() => s.value.job);
const trackedRow = computed(() => view.value
  ? inputs.value.rows.find(row => v1.job.fileIdFor(row.clientFileId) === view.value?.clientFileId)
  : undefined);
const trackedName = computed(() => fileName(trackedRow.value?.inputPath ?? "") ?? t("v1.board.unknownFile"));
const previousInput = computed(() => !!trackedRow.value && trackedRow.value.clientFileId !== inputs.value.primaryId);

// #100 UX-034: file names are known only for rows of this page (the API carries no path); never guessed.
const recentNames = computed(() => new Map(inputs.value.rows.map((row) => [v1.job.fileIdFor(row.clientFileId), fileName(row.inputPath) ?? "?"])));
const recentName = (clientFileId: string) => recentNames.value.get(clientFileId) ?? t("v1.board.unknownFile");
const when = (iso: string) => {
  const time = new Date(iso);
  return Number.isNaN(time.getTime()) ? iso : time.toLocaleString(language.value === "ja" ? "ja-JP" : "en-US");
};

const queue = computed(() => s.value.queue.view);
const cancellable = computed(() => !!view.value && s.value.tracking !== "final" && view.value.status !== "cancelling");
// An open (pending/unknown) cancel intent pins the shown job: no follow/dismiss until it is settled (PR #48 P1).
const switchBlocked = computed(() => {
  void s.value;
  return v1.job.switchBlocked();
});

/** Resolution refused for want of runnable evidence: the frozen effective settings to verify. */
const verifyScopes = computed(() => (s.value.step === "rejected" && s.value.failedAt === "resolution" && s.value.error?.code === "execution_unavailable" && prepared.value ? [prepared.value.effective] : []));

function langText(code: string): string {
  return (V1_LANGUAGES as readonly string[]).includes(code) ? t(`tx.lang.${code}` as MessageKey) : code;
}
function deviceText(device: string): string {
  return t(`ui3.device.${device}` as MessageKey);
}

// The queue and the server's job list are shown when they are needed: the queue is paused while a
// tracked job or any queued item waits, a queue/control action failed or is unknown, or a send's outcome is
// unknown/lost (the list is how it is re-checked). They never close on their own.
const needsRecords = computed(() => {
  const q = s.value.queue;
  const tracked = !!s.value.job && s.value.tracking === "active";
  const waiting = q.view?.dispatch === "paused" && q.view.items.length > 0;
  return (tracked && q.view?.dispatch === "paused") || waiting || switchBlocked.value !== null || q.phase === "error"
    || s.value.control.phase === "unknown" || s.value.control.phase === "rejected" || s.value.control.phase === "conflict"
    || s.value.step === "unknown" || s.value.tracking === "lost" || s.value.recent.phase === "error";
});
const records = ref<string[]>(needsRecords.value ? ["records"] : []);
/** An unfinished job shows an honest, indeterminate bar: B7 reports no progress (no made-up % or ETA). */
const active = computed(() => !!view.value && s.value.tracking === "active" && (view.value.status === "running" || view.value.status === "cancelling"));
watch(needsRecords, (needed) => {
  if (needed && !records.value.includes("records")) records.value = [...records.value, "records"];
});
</script>

<template>
  <section :class="bare ? 'u-run' : 'u-stack'" aria-labelledby="v1-job-heading" data-testid="v1-job" :data-step="s.step">
    <h3 id="v1-job-heading" :class="bare ? 'p-sr-only' : 'u-subheading'">{{ t("v1.job.title") }}</h3>

    <!-- Normal (Design Freeze run card): one click starts (check → submit of the same request); it stops for anything the person must see. -->
    <div v-if="bare" class="u-stack" data-testid="v1-actions">
      <v-btn
        v-if="!(s.step === 'resolved' && prepared) || stale || expired"
        color="primary"
        size="large"
        block
        :prepend-icon="mdiPlay"
        :disabled="!canCheck"
        :loading="busy"
        data-testid="v1-start"
        @click="v1.job.start()"
      >
        {{ t("ui3.run.start") }}
      </v-btn>
      <v-btn v-if="s.step === 'resolved' && prepared && !stale && !expired" color="primary" size="large" block :prepend-icon="mdiPlay" :disabled="!canSubmit" data-testid="v1-submit" @click="v1.job.submit()">{{ t("ui3.run.startReviewed") }}</v-btn>
    </div>
    <div v-else class="u-row">
      <v-btn color="primary" variant="outlined" :disabled="!canCheck" :loading="s.step === 'validating' || s.step === 'resolving'" data-testid="v1-check" @click="v1.job.prepare()">{{ t("v1.job.check") }}</v-btn>
      <v-btn color="primary" :disabled="!canSubmit" :loading="s.step === 'submitting'" data-testid="v1-submit" @click="v1.job.submit()">{{ t("v1.job.submit") }}</v-btn>
      <v-btn v-if="prepared && !busy && s.step !== 'unknown' && s.step !== 'accepted'" variant="text" data-testid="v1-reset" @click="v1.job.reset()">{{ t("v1.job.reset") }}</v-btn>
    </div>

    <!-- Why "start" is unavailable: short reasons (the fields themselves are in the cards on the left). -->
    <div v-if="evaluation.issues.length > 0" class="u-stack u-tight" data-testid="v1-missing">
      <div v-for="i in evaluation.issues" :key="i.field + i.problem" class="p-reason">
        <v-icon :icon="mdiAlertOutline" size="small" aria-hidden="true" />
        <span class="p-break">{{ formIssue(i) }}</span>
      </div>
    </div>
    <p v-if="evaluation.selectedCount > 1 && !bare" class="text-body-small" data-testid="v1-single-only">{{ t("v1.job.singleOnly", { count: evaluation.selectedCount }) }}</p>
    <v-alert v-if="evaluation.workerLimits.length > 0" type="warning" data-testid="v1-worker-limits">
      {{ t("v1.job.workerLimits") }}
      <ul class="u-notes">
        <li v-for="c in evaluation.workerLimits" :key="c">{{ reason(c) }}</li>
      </ul>
    </v-alert>
    <div v-if="block && block !== 'tracking'" class="p-reason" role="status" data-testid="v1-block">
      <v-icon :icon="mdiInformationOutline" size="small" aria-hidden="true" />
      <span>{{ t(`v1.block.${block}` as MessageKey) }}</span>
    </div>
    <div v-if="bare" class="u-row">
      <v-btn variant="text" :disabled="!canCheck || busy" data-testid="v1-check" @click="v1.job.prepare()">{{ s.step === "resolved" && prepared ? t("ui3.run.recheck") : t("ui3.run.review") }}</v-btn>
      <v-btn v-if="prepared && !busy && s.step !== 'unknown' && s.step !== 'accepted'" variant="text" data-testid="v1-reset" @click="v1.job.reset()">{{ t("v1.job.reset") }}</v-btn>
    </div>
    <p v-if="s.step === 'validating'" role="status" class="text-body-medium" data-testid="v1-validating">{{ t("v1.job.validating") }}</p>
    <p v-if="s.step === 'resolving'" role="status" class="text-body-medium" data-testid="v1-resolving">{{ t("v1.job.resolving") }}</p>
    <p v-if="s.step === 'submitting'" role="status" class="text-body-medium" data-testid="v1-submitting">{{ t("v1.job.submitting") }}</p>

    <!-- The frozen request: what will run (engine, model, device); the basis is folded. -->
    <div v-if="prepared && effective && s.step !== 'accepted'" class="u-stack u-tight" data-testid="v1-prepared">
      <p class="text-body-medium u-break" data-testid="v1-prepared-summary">{{ fileName(prepared.inputPath) ?? "?" }} · {{ effective.model }} · {{ langText(effective.language) }} · {{ effective.formats.join(", ").toUpperCase() }}</p>
      <p class="text-body-small u-path" data-testid="v1-prepared-output">{{ prepared.outputDir }}</p>
      <p v-if="prepared.validation" class="text-body-small" data-testid="v1-validated">{{ t("ui3.run.validated") }}</p>
      <v-alert v-if="prepared.validation?.files[0]?.warnings.length" type="warning" data-testid="ea-validation-warnings">
        <ul class="u-notes">
          <li v-for="w in prepared.validation.files[0].warnings" :key="w.path + w.code">{{ issue(w) }}</li>
        </ul>
      </v-alert>
      <ul v-if="prepared.validation?.files[0]?.issues.length" class="text-body-medium u-notes">
        <li v-for="i in prepared.validation.files[0].issues" :key="i.path + i.code">{{ issue(i) }}</li>
      </ul>
      <div v-if="spec && resolution" class="u-stack u-tight" data-testid="v1-resolution">
        <p class="text-body-medium" data-testid="v1-resolution-run">{{ t("ui3.run.willRun", { backend: spec.backend, model: spec.modelId, device: deviceText(spec.device), compute: spec.computeType }) }}</p>
        <v-alert v-if="spec.warnings.length > 0" type="warning" data-testid="v1-resolution-warnings">
          <ul class="u-notes">
            <li v-for="w in spec.warnings" :key="w.path + w.code">{{ issue(w) }}</li>
          </ul>
        </v-alert>
        <details class="u-more" data-testid="v1-resolution-details">
          <summary>{{ t("ui3.run.basis") }}</summary>
          <p class="text-body-small u-break" data-testid="v1-resolution-spec">
            {{ t("v1.job.spec", { profile: spec.profileId, recipe: spec.recipeId, model: spec.modelId, revision: spec.modelRevision, device: spec.device, compute: spec.computeType, confidence: spec.confidence }) }}
          </p>
          <p class="text-body-small" data-testid="v1-resolution-evidence">{{ t("v1.job.evidence", { kinds: spec.evidenceKinds.join(", ") || "-" }) }}</p>
          <p class="text-body-small u-break">{{ t("ui3.run.library", { preset: prepared.presetName, policy: prepared.policyName }) }}</p>
          <p v-if="spec.fallbackCandidateIds.length > 0" class="text-body-small">{{ t("v1.job.fallbackRecorded", { count: spec.fallbackCandidateIds.length }) }}</p>
        </details>
        <p v-if="s.step === 'resolved' && expired" class="text-body-medium" data-testid="v1-expires">{{ t("v1.job.expired") }}</p>
      </div>
      <v-alert v-if="stale && s.step === 'resolved'" type="warning" data-testid="v1-stale">{{ t("v1.job.stale") }}</v-alert>
    </div>

    <!-- Refusals (no job was created) -->
    <template v-if="s.step === 'rejected'">
      <v-alert v-if="s.mismatch" type="error" data-testid="v1-mismatch">{{ t("v1.job.mismatch") }}</v-alert>
      <template v-else-if="s.error">
        <ErrorAlert :error="s.error" :title="t('v1.job.rejected', { stage: stageTitle })" testid="v1-rejected" />
        <ul v-if="s.error.issues.length > 0" class="text-body-medium u-notes" data-testid="v1-rejected-issues">
          <li v-for="i in s.error.issues" :key="i.path + i.code">{{ issue(i) }}</li>
        </ul>
        <!-- #96 P1: these exact settings may only need a one-time verification -->
        <V1Verify v-if="verifyScopes.length > 0" :scopes="verifyScopes" />
      </template>
    </template>

    <!-- Unknown outcome: the same key + frozen body only, on request -->
    <v-alert v-if="s.step === 'unknown'" type="warning" :title="t('v1.unknown.title', { stage: stageTitle })" data-testid="v1-unknown">
      <p>{{ s.failedAt === "submission" ? t("v1.unknown.submission") : t("v1.unknown.other") }}</p>
      <p class="text-body-small">{{ t("v1.unknown.memory") }}</p>
      <div class="u-row mt-2">
        <v-btn variant="outlined" data-testid="v1-recheck" @click="v1.job.recheck()">{{ t("v1.unknown.recheck") }}</v-btn>
        <v-btn variant="text" data-testid="v1-recent-open" @click="v1.job.loadRecent()">{{ t("v1.recent.reload") }}</v-btn>
        <v-btn variant="text" data-testid="v1-unknown-acknowledge" @click="v1.job.reset()">{{ t("v1.unknown.acknowledge") }}</v-btn>
      </div>
    </v-alert>

    <!-- The durable job (GET is the authority): short state; ids and reasons are folded. -->
    <div v-if="view || s.tracking === 'lost'" class="u-stack" :class="{ 'u-run__first': bare }" data-testid="v1-status-card">
      <template v-if="view">
        <div class="u-row">
          <span class="text-body-large font-weight-medium u-break" data-testid="v1-tracked-input">{{ previousInput ? t("v1.job.previousInput", { file: trackedName }) : trackedName }}</span>
          <span role="status" aria-live="polite" data-testid="v1-status"><V1StatusChip :value="view.status" /></span>
          <!-- #100 UX-034: the origin note sits beside the state only while the job is live; once final it is in the details. -->
          <span v-if="s.tracking === 'active' && s.origin === 'submitted'" class="text-body-small" data-testid="v1-accepted-note">{{ t("ui3.run.accepted") }}</span>
          <span v-else-if="s.tracking === 'active' && s.origin === 'followed'" class="text-body-small" data-testid="v1-followed-note">{{ t("ui3.run.followed") }}</span>
        </div>
        <v-progress-linear v-if="active" indeterminate color="primary" height="6" rounded :aria-label="status(view.status)" data-testid="v1-job-progress" />
        <p v-if="view.held" class="text-body-medium">{{ t("v1.job.held") }}</p>
        <div v-if="view.blockReason" class="p-reason" data-testid="v1-job-block">
          <v-icon :icon="mdiAlertOutline" size="small" aria-hidden="true" />
          <span class="p-break">{{ t("v1.job.blocked", { reason: reason(view.blockReason) }) }}</span>
        </div>
        <div v-if="view.recoveryRequired" class="p-reason" data-testid="v1-job-recovery">
          <v-icon :icon="mdiAlertOutline" size="small" aria-hidden="true" />
          <span class="p-break">{{ t("v1.job.recovery", { reason: reason(view.recoveryRequired) }) }}</span>
        </div>
        <v-alert v-if="view.errorCode" type="error" role="alert" data-testid="v1-job-error">
          {{ t("v1.job.error", { reason: reason(view.errorCode) }) }}
          <div class="text-body-small">{{ t("common.errorCode", { code: view.errorCode }) }}</div>
        </v-alert>
        <V1JobLog v-if="view.errorCode || view.blockReason || view.recoveryRequired || view.status === 'interrupted'" :key="view.id" :job="view" />
        <!-- Result: the read-only view of this job's own output folder (formats, sizes, integrity). -->
        <div v-if="s.tracking === 'final'" class="u-stack u-tight" data-testid="v1-job-result">
          <div class="u-row">
            <h3 class="text-body-large font-weight-medium">{{ t("ui3.run.result") }}</h3>
            <span v-if="view.artifactCount !== null" class="text-body-medium" data-testid="v1-job-artifacts">{{ t("v1.job.artifacts", { count: view.artifactCount }) }}</span>
          </div>
          <V1Artifacts :job-id="view.id" />
        </div>
        <p v-else-if="view.artifactCount !== null" class="text-body-medium" data-testid="v1-job-artifacts">{{ t("v1.job.artifacts", { count: view.artifactCount }) }}</p>
        <details class="u-more">
          <summary>{{ t("ui3.run.jobDetails") }}</summary>
          <p class="text-body-small u-break" data-testid="v1-job-id">{{ t("v1.job.id", { id: view.id, revision: view.revision }) }}</p>
          <p v-if="s.tracking !== 'active' && s.origin === 'submitted'" class="text-body-small" data-testid="v1-accepted-detail">{{ t("ui3.run.accepted") }}</p>
          <p v-else-if="s.tracking !== 'active' && s.origin === 'followed'" class="text-body-small" data-testid="v1-followed-detail">{{ t("ui3.run.followed") }}</p>
          <p class="text-body-small u-break" data-testid="v1-job-reason">{{ t("v1.job.reason", { reason: reason(view.reasonCode) }) }}</p>
        </details>
      </template>
      <p v-if="s.tracking === 'lost'" class="text-body-medium" data-testid="v1-lost">{{ t("v1.job.lost") }}</p>
      <p v-if="s.tracking === 'stopped'" class="text-body-small" data-testid="v1-stopped">{{ t("v1.job.stopped") }}</p>
      <p v-if="s.poll.failures > 0" class="text-body-small" data-testid="v1-poll-failing">{{ t("tx.job.poll.failing", { count: s.poll.failures }) }}</p>
      <v-alert v-if="s.cancel.phase !== 'idle'" :type="s.cancel.phase === 'rejected' || s.cancel.phase === 'unknown' ? 'warning' : 'info'" role="status" data-testid="v1-cancel-state">
        {{ t(`v1.cancel.${s.cancel.phase}` as MessageKey) }}
        <div v-if="s.cancel.jobId" class="text-body-small" data-testid="v1-cancel-target">{{ t("v1.cancel.target", { id: s.cancel.jobId }) }}</div>
        <template v-if="s.cancel.phase === 'unknown'" #append>
          <v-btn variant="text" data-testid="v1-cancel-recheck" @click="v1.job.recheckCancel()">{{ t("v1.unknown.recheck") }}</v-btn>
          <v-btn variant="text" data-testid="v1-cancel-discard" @click="v1.job.discardCancel()">{{ t("v1.cancel.discard") }}</v-btn>
        </template>
      </v-alert>
      <ErrorAlert v-if="s.cancel.phase === 'rejected' && s.cancel.error" :error="s.cancel.error" testid="v1-cancel-error" />
      <div class="u-row">
        <v-btn v-if="cancellable" variant="outlined" :prepend-icon="mdiClose" :loading="s.cancel.phase === 'pending'" :disabled="queueBusy" data-testid="v1-cancel" @click="v1.job.cancel()">{{ t("v1.cancel.button") }}</v-btn>
        <v-btn variant="text" data-testid="v1-refresh" @click="v1.job.refresh()">{{ t("v1.job.refresh") }}</v-btn>
        <v-btn v-if="s.tracking !== 'active'" variant="text" :disabled="switchBlocked !== null" data-testid="v1-dismiss" @click="v1.job.dismiss()">{{ t("tx.job.dismiss") }}</v-btn>
      </div>
    </div>

    <v-expansion-panels v-model="records" multiple variant="accordion" flat class="p-editor__fold" data-testid="v1-records">
      <v-expansion-panel value="records" :data-needed="needsRecords">
        <v-expansion-panel-title data-testid="v1-records-toggle">
          {{ t("ui3.run.records") }}
          <v-chip v-if="needsRecords" color="warning" variant="tonal" class="ml-2" data-testid="v1-records-needed">{{ t("ui3.normal.detailsNeeded") }}</v-chip>
        </v-expansion-panel-title>
        <v-expansion-panel-text>
          <div class="u-stack">
            <v-alert v-if="queueBusy" type="info">{{ t("queue.disabled.busy") }}</v-alert>
            <!-- The v1 queue (paused after first start / recovery; resumed only explicitly) -->
            <section class="u-stack u-tight" aria-labelledby="v1-queue-heading" data-testid="v1-queue">
              <h3 id="v1-queue-heading" class="p-editor__heading">{{ t("v1.queue.title") }}</h3>
              <ErrorAlert v-if="s.queue.phase === 'error' && s.queue.error" :error="s.queue.error" testid="v1-queue-error" @retry="v1.job.loadQueue()" />
              <template v-if="queue">
                <p class="text-body-medium" role="status" data-testid="v1-queue-dispatch">{{ queue.dispatch === "paused" ? t("v1.queue.paused") : t("v1.queue.running") }}</p>
                <p class="text-body-small" data-testid="v1-queue-count">{{ t("ui3.queue.count", { count: queue.items.length }) }}</p>
              </template>
              <v-alert v-if="s.control.phase === 'conflict'" type="info" data-testid="v1-queue-conflict">{{ t("v1.queue.conflict") }}</v-alert>
              <ErrorAlert v-if="s.control.phase === 'rejected' && s.control.error" :error="s.control.error" testid="v1-queue-control-error" />
              <v-alert v-if="s.control.phase === 'unknown'" type="warning" data-testid="v1-queue-unknown">
                {{ t("v1.queue.unknown") }}
                <template #append>
                  <v-btn variant="text" data-testid="v1-queue-recheck" @click="v1.job.recheckResume()">{{ t("v1.unknown.recheck") }}</v-btn>
                </template>
              </v-alert>
              <div class="u-row">
                <v-btn
                  v-if="queue?.dispatch === 'paused'"
                  variant="outlined"
                  :loading="s.control.phase === 'pending'"
                  :disabled="queueBusy || s.queue.phase !== 'done'"
                  data-testid="v1-queue-resume"
                  @click="v1.job.resumeQueue()"
                >
                  {{ t("v1.queue.resume") }}
                </v-btn>
                <v-btn variant="text" :loading="s.queue.phase === 'pending'" data-testid="v1-queue-reload" @click="v1.job.loadQueue()">{{ t("v1.queue.reload") }}</v-btn>
              </div>
            </section>
            <v-divider />
            <!-- Durable jobs on the server (re-display after a restart; not a claim about an unknown send) -->
            <section class="u-stack u-tight" aria-labelledby="v1-recent-heading" data-testid="v1-recent" :data-phase="s.recent.phase">
              <h3 id="v1-recent-heading" class="p-editor__heading">{{ t("v1.recent.title") }}</h3>
              <ErrorAlert v-if="s.recent.phase === 'error' && s.recent.error" :error="s.recent.error" testid="v1-recent-error" />
              <p v-if="switchBlocked" class="text-body-small" role="status" data-testid="v1-switch-blocked">{{ t(`v1.switch.${switchBlocked}` as MessageKey) }}</p>
              <p v-if="s.recent.phase === 'done' && s.recent.items.length === 0" class="text-body-medium" data-testid="v1-recent-empty">{{ t("v1.recent.empty") }}</p>
              <v-list v-if="s.recent.items.length > 0" data-testid="v1-recent-items">
                <v-list-item v-for="item in s.recent.items" :key="item.id" data-testid="v1-recent-item" :data-status="item.status" :data-job-id="item.id">
                  <!-- #100 UX-034: Normal names the file (when known on this page) and the state; the id stays in Expert and in the shown job's details. -->
                  <v-list-item-title v-if="bare" class="u-break"><span data-testid="v1-recent-name">{{ recentName(item.clientFileId) }}</span> · {{ status(item.status) }}</v-list-item-title>
                  <v-list-item-title v-else class="u-break">{{ status(item.status) }} · {{ t("v1.job.id", { id: item.id, revision: item.revision }) }}</v-list-item-title>
                  <v-list-item-subtitle data-testid="v1-recent-time">{{ when(item.createdAt) }}</v-list-item-subtitle>
                  <template #append>
                    <v-btn variant="text" :disabled="view?.id === item.id || switchBlocked !== null" data-testid="v1-recent-follow" @click="v1.job.follow(item.id)">{{ t("v1.recent.follow") }}</v-btn>
                  </template>
                </v-list-item>
              </v-list>
              <div class="u-row">
                <v-btn variant="text" :loading="s.recent.phase === 'pending'" data-testid="v1-recent-reload" @click="v1.job.loadRecent()">{{ t("v1.recent.reload") }}</v-btn>
              </div>
            </section>
          </div>
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>
  </section>
</template>

<style scoped>
/* Normal run card: the shown job (state, progress, result) comes first, the next start below it. */
.u-run {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.u-run > * {
  margin: 0;
}
.u-run__first {
  order: -1;
}
</style>
