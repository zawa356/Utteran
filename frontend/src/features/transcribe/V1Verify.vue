<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import type { JsonObject } from "../../api/v1Resources";
import type { ProfileKind } from "../../api/setup";
import ErrorAlert from "../../components/ErrorAlert.vue";
import SetupFailureDetails from "../settings/SetupFailureDetails.vue";
import { useCodeText, useV1 } from "../../composables/v1";
import { useStore } from "../../composables/useStore";
import { canonical } from "../../domain/v1/settings";
import { isTerminal, scopeKey, verificationCandidate, verifyRefusal } from "../../domain/v1/setup";
import type { MessageKey } from "../../i18n";
import { ja } from "../../i18n/ja";

/**
 * #96 P1: the start was refused because these exact settings have no B4 evidence yet (evidence is
 * scoped to the whole effective settings). One scope at a time: ask readiness (read-only); when a
 * candidate can be verified, offer the same plan → explicit approval → operation as Setup does —
 * nothing is downloaded, built or started without the person's confirmation, existing evidence is
 * reused (a ready scope needs nothing), and the transcription is never submitted automatically.
 */
const props = defineProps<{ scopes: readonly JsonObject[] }>();
const { core, library } = useV1();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t } = useCodeText();
const known = (key: string): MessageKey | null => (key in ja ? (key as MessageKey) : null);
const text = (prefix: string, code: string) => t(known(`${prefix}.${code}`) ?? "fs.code.other", { code });

const index = ref(0);
const scope = computed(() => props.scopes[index.value] ?? null);
const policy = computed(() => library.value.policy.item);
const key = computed(() => (scope.value && policy.value ? scopeKey(scope.value, policy.value) : null));
const readiness = computed(() => (key.value !== null && state.value.readiness.key === key.value ? state.value.readiness : null));
const data = computed(() => (readiness.value?.phase === "done" ? readiness.value.data : null));
// #146 S3-07: the candidate the planned smoke verifies (never a CPU one listed first).
const candidate = computed(() => (data.value && scope.value ? verificationCandidate(data.value.candidates, scope.value) : null));
const refusal = computed(() => (scope.value ? verifyRefusal(scope.value) : null));
/** The setup controller is busy with this scope's verification (plan, start or operation). */
const mine = computed(() => {
  const target = setup.verificationTarget();
  return state.value.mode === "verify" && target !== null && scope.value !== null && canonical(target) === canonical(scope.value);
});
const plan = computed(() => (mine.value ? state.value.plan.plan : null));
const op = computed(() => (mine.value ? state.value.operation : null));
const running = computed(() => op.value !== null && !isTerminal(op.value));
const finished = computed(() => op.value !== null && isTerminal(op.value));
const allReady = computed(() => index.value >= props.scopes.length);
const canStart = computed(() => !!plan.value && plan.value.missingCredentials.length === 0 && (plan.value.requiredAgreements.length === 0 || state.value.choice.agreementAccepted) && state.value.start.phase !== "pending");

function check() {
  if (scope.value) void setup.checkReadiness(scope.value);
}
onMounted(check);
watch(() => props.scopes.map((s) => canonical(s)).join("\n"), () => {
  index.value = 0;
  check();
});
// A ready scope needs nothing more: go on to the next one.
watch(data, (d) => {
  if (d?.state === "ready" && !running.value) {
    index.value += 1;
    check();
  }
});
async function verify() {
  if (candidate.value && scope.value) await setup.prepareVerification(candidate.value.profileId as ProfileKind, scope.value);
}
</script>

<template>
  <div class="u-stack u-tight" data-testid="v1-verify" :data-step="allReady ? 'ready' : plan ? 'plan' : op ? 'operation' : 'check'">
    <template v-if="allReady">
      <p class="text-body-2" role="status" data-testid="v1-verify-ready">{{ t("ui3.verify.ready") }}</p>
    </template>
    <template v-else>
      <p v-if="scopes.length > 1" class="text-caption" data-testid="v1-verify-count">{{ t("ui3.verify.count", { n: index + 1, total: scopes.length }) }}</p>
      <p v-if="readiness?.phase === 'pending'" class="text-body-2" role="status">{{ t("fs.ready.checking") }}</p>
      <ErrorAlert v-if="readiness?.phase === 'error' && readiness.error" :error="readiness.error" :title="t('fs.ready.failed')" testid="v1-verify-error" :on-retry="check" />
      <!-- the answer was replaced by another check (another panel, Setup): ask again explicitly -->
      <div v-if="!readiness && !running" class="u-row">
        <v-btn variant="outlined" data-testid="v1-verify-recheck" @click="check()">{{ t("ui3.run.recheck") }}</v-btn>
      </div>

      <!-- needs a verification of these settings (once; reused afterwards) -->
      <template v-if="data && data.state !== 'ready' && !running">
        <template v-if="candidate && refusal === null">
          <p class="text-body-2" data-testid="v1-verify-needed">{{ t("ui3.verify.needed", { device: candidate.device, model: candidate.modelId }) }}</p>
          <div v-if="!plan || finished" class="u-row">
            <v-btn color="primary" variant="tonal" :loading="state.plan.phase === 'pending'" :disabled="setup.busy() || setup.startUnknown()" data-testid="v1-verify-plan" @click="verify()">{{ t("ui3.verify.plan") }}</v-btn>
          </div>
        </template>
        <template v-else>
          <ul class="text-body-2 u-notes" data-testid="v1-verify-blocked">
            <li v-for="c in data.candidates" :key="c.recipeId + c.profileId">{{ c.modelId }} / {{ c.device }}: {{ [...c.issues, ...c.workerIssues].map((i) => text("fs.issue", i.split(":")[1] ?? i)).join(t("common.listSeparator")) }}</li>
            <li v-for="code in data.reasonCodes" :key="code">{{ text("v1.reason", code) }}</li>
            <li v-if="refusal">{{ text("fs.verifyBlocked", refusal) }}</li>
          </ul>
          <div class="u-row"><v-btn variant="text" data-testid="v1-verify-setup" @click="core.shell.navigate('setup')">{{ t("ui3.verify.openSetup") }}</v-btn></div>
        </template>
      </template>
      <ErrorAlert v-if="mine && state.plan.phase === 'error' && state.plan.error" :error="state.plan.error" :title="t('fs.plan.failed')" testid="v1-verify-plan-error" />

      <!-- the reviewed verification plan: what it changes, and an explicit start -->
      <div v-if="plan && !op" class="u-stack u-tight" data-testid="v1-verify-review">
        <ul v-if="plan.changes.some((c) => c.action !== 'reuse')" class="text-body-2 u-notes" data-testid="v1-verify-changes">
          <li v-for="(c, i) in plan.changes.filter((x) => x.action !== 'reuse')" :key="i">{{ t(`fs.change.${c.kind}.${c.action}` as MessageKey, { id: c.id }) }}</li>
        </ul>
        <v-alert v-if="plan.missingCredentials.length" type="warning" data-testid="v1-verify-credential">{{ t("fs.review.credentialMissing") }}</v-alert>
        <v-checkbox
          v-if="plan.requiredAgreements.length"
          :label="t('fs.choice.agreement')"
          :model-value="state.choice.agreementAccepted"
          hide-details
          data-testid="v1-verify-agreement"
          @update:model-value="(on: boolean | null) => setup.acceptVerificationAgreement(on === true)"
        />
        <div class="u-row">
          <v-btn color="primary" :disabled="!canStart" :loading="state.start.phase === 'pending'" data-testid="v1-verify-start" @click="setup.confirmAndStart()">{{ state.start.unknown ? t("v1.unknown.recheck") : t("ui3.verify.start") }}</v-btn>
          <v-btn variant="text" :disabled="state.start.phase === 'pending' || state.start.unknown" data-testid="v1-verify-cancel" @click="setup.discardPlan()">{{ t("fs.review.discard") }}</v-btn>
        </div>
        <ErrorAlert v-if="state.start.phase === 'error' && state.start.error" :error="state.start.error" :title="t('fs.review.startFailed')" testid="v1-verify-start-error" />
      </div>

      <!-- the verification operation (the same heavy slot and queue as every job) -->
      <div v-if="op" class="u-stack u-tight" data-testid="v1-verify-operation" :data-status="op.status">
        <p class="text-body-2" role="status">{{ text("fs.status", op.status) }}</p>
        <v-progress-linear v-if="running" indeterminate color="primary" />
        <div v-if="op.status === 'queued' && state.queue.dispatch === 'paused'" class="u-stack u-tight" data-testid="v1-verify-queue-paused">
          <p class="text-caption">{{ t("fs.op.queuePaused") }}</p>
          <div class="u-row"><v-btn variant="outlined" :loading="state.queue.phase === 'pending'" data-testid="v1-verify-queue-resume" @click="setup.resumeDispatch()">{{ t("fs.op.queueResume") }}</v-btn></div>
        </div>
        <v-alert v-if="op.error" type="error" data-testid="v1-verify-op-error">{{ text("fs.opError", op.error.code) }}</v-alert>
        <SetupFailureDetails v-if="op.error || op.recoveryRequired" :op="op" testid="v1-verify-failure" />
        <div class="u-row">
          <v-btn v-if="running" variant="text" :loading="state.action.phase === 'pending'" data-testid="v1-verify-op-cancel" @click="setup.act('cancel')">{{ t("fs.op.cancel") }}</v-btn>
          <v-btn v-if="['failed', 'cancelled'].includes(op.status)" variant="outlined" :loading="state.action.phase === 'pending'" data-testid="v1-verify-retry" @click="setup.act('retry')">{{ t("fs.op.retry") }}</v-btn>
        </div>
      </div>
    </template>
  </div>
</template>
