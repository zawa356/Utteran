<script setup lang="ts">
import { mdiAlertCircleOutline, mdiAlertOutline, mdiCheckCircle, mdiCircleOutline, mdiMinusCircleOutline, mdiPauseCircleOutline, mdiProgressClock, mdiRecycle } from "@mdi/js";
import { computed } from "vue";
import type { StepProgressView } from "../../api/setup";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import SetupFailureDetails from "../settings/SetupFailureDetails.vue";
import OperationDetails from "./OperationDetails.vue";
import { useSetupText } from "./useSetupText";

/**
 * The durable B8 operation (prototype `WizardRun.vue`, UX-020/022/023/024): a heading that says
 * what is happening, "n/m steps done", one line per step (short name with its model, status only;
 * a reused step says so), an indeterminate bar on the running step only (no byte or time
 * measurement exists, so no % and no ETA). A paused shared queue is explained in setup terms with
 * the explicit resume action. UX-021: a true first installation is started by its Start alone
 * (decided by the server); when the server kept the queue paused (other work, a pause by the
 * person, recovery), the resume stays explicit and never runs anything implicitly. A failure names the step, the known
 * cause and the next action, with the #101 details (report on request, copy) and retry in the
 * footer. Internal ids, reasons and times are in the folded details.
 */
defineProps<{ firstRun?: boolean }>();
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t, code, stepName, stepStatus, stepTarget } = useSetupText();
const op = computed(() => state.value.operation!);
// #103 P2-1: after a reload the reviewed plan is gone; the operation's own plan is read for display.
const plan = computed(() => {
  void state.value;
  return setup.planFor(op.value);
});
const name = (s: StepProgressView) => stepName(s.kind, stepTarget(op.value, plan.value, s.stepId));
const ICON: Record<StepProgressView["status"], string> = {
  pending: mdiCircleOutline,
  running: mdiProgressClock,
  succeeded: mdiCheckCircle,
  failed: mdiAlertCircleOutline,
  interrupted: mdiPauseCircleOutline,
  skipped: mdiRecycle,
};
const COLOR: Partial<Record<StepProgressView["status"], string>> = { succeeded: "success", skipped: "success", failed: "error", interrupted: "warning", running: "primary" };
const icon = (s: StepProgressView) => (s.status === "skipped" && s.reasonCode !== "validated_reuse" ? mdiMinusCircleOutline : ICON[s.status]);
const done = computed(() => op.value.steps.filter((s) => s.status === "succeeded" || s.status === "skipped").length);
const failedStep = computed(() => {
  const id = op.value.error?.stepId ?? op.value.steps.find((s) => s.status === "failed" || s.status === "interrupted")?.stepId ?? null;
  return op.value.steps.find((s) => s.stepId === id) ?? null;
});
const title = computed(() => {
  const status = op.value.status;
  if (status === "failed") return failedStep.value ? t("fs.run.failedStep", { step: name(failedStep.value) }) : t("fs.run.title.failed");
  if (status === "interrupted" && failedStep.value) return t("fs.run.interruptedStep", { step: name(failedStep.value) });
  return code("fs.run.title", status, "fs.run.title.other");
});
/** The known cause: the classified step reason when there is one, else the operation's error. */
const cause = computed(() => {
  const reason = failedStep.value?.reasonCode;
  if (reason && reason !== "interrupted") return code("fs.stepReason", reason);
  return op.value.error ? code("fs.opError", op.value.error.code) : "";
});
const showDetails = computed(() => op.value.error !== null || op.value.recoveryRequired !== null || op.value.status === "interrupted");
const queued = computed(() => op.value.status === "queued");
</script>

<template>
  <div class="u-stack p-wizard__page" data-testid="fsetup-operation" :data-status="op.status">
    <div>
      <h2 class="p-wizard__title" role="status" data-testid="fsetup-op-status">{{ title }}</h2>
      <p class="text-body-medium" data-testid="wizard-run-count">{{ t("fs.run.count", { done, total: op.steps.length }) }}</p>
    </div>

    <div v-if="queued && state.queue.dispatch === 'paused'" class="p-notice" role="status" data-testid="fsetup-queue-paused">
      <span class="text-body-medium">{{ firstRun && state.queue.ahead === 0 ? t("fs.run.pausedFirst") : t("fs.run.paused") }}</span>
      <v-btn color="primary" variant="tonal" :loading="state.queue.phase === 'pending'" data-testid="fsetup-queue-resume" @click="setup.resumeDispatch()">{{ t("fs.run.resumeQueue") }}</v-btn>
    </div>
    <p v-else-if="queued && state.queue.ahead > 0" class="text-body-medium" data-testid="fsetup-queue-ahead">{{ t("fs.run.ahead", { n: state.queue.ahead }) }}</p>
    <ErrorAlert v-if="state.queue.phase === 'error' && state.queue.error" :error="state.queue.error" :title="t('fs.op.queueFailed')" testid="fsetup-queue-error" />
    <p v-if="op.waitingReason" class="p-reason text-body-medium" data-testid="fsetup-op-waiting">
      <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />{{ code("fs.wait", op.waitingReason) }}
    </p>

    <ol class="p-stages" data-testid="fsetup-op-steps">
      <li v-for="s in op.steps" :key="s.stepId" :class="`p-stages__item--${s.status}`" :data-step="s.kind" :data-status="s.status">
        <v-icon :icon="icon(s)" :color="COLOR[s.status]" size="small" aria-hidden="true" />
        <span class="p-stages__name">{{ name(s) }}</span>
        <span class="text-body-medium">{{ stepStatus(s) }}</span>
        <v-progress-linear v-if="s.status === 'running'" class="p-stages__bar" indeterminate color="primary" height="6" rounded :aria-label="name(s)" />
      </li>
    </ol>

    <div v-if="op.status === 'failed' || op.error" class="u-stack u-tight" role="alert" data-testid="fsetup-op-error">
      <p v-if="cause" class="text-body-medium">{{ cause }}</p>
      <p v-if="failedStep?.reasonCode !== 'smoke_gpu_selection'" class="text-body-medium">{{ t("fs.run.nextFailed") }}</p>
    </div>
    <p v-else-if="op.status === 'interrupted'" class="text-body-medium" data-testid="fsetup-op-interrupted">{{ t("fs.run.nextInterrupted") }}</p>
    <p v-else-if="op.status === 'cancelled'" class="text-body-medium">{{ t("fs.run.nextCancelled") }}</p>
    <p v-if="op.status === 'cancelling'" class="text-body-medium">{{ t("fs.op.cancelling") }}</p>
    <div v-if="op.recoveryRequired" class="p-notice" role="alert" data-testid="fsetup-op-recovery">
      <span class="text-body-medium">{{ t("fs.op.recovery") }}</span>
    </div>
    <SetupFailureDetails v-if="showDetails" :op="op" testid="fsetup-failure" :summary="false" />
    <ErrorAlert v-if="state.action.phase === 'error' && state.action.error" :error="state.action.error" :title="t('fs.op.actionFailed')" testid="fsetup-action-error" />
    <ErrorAlert v-if="state.operationError" :error="state.operationError" :title="t('fs.op.readFailed')" testid="fsetup-op-read-error" />
    <OperationDetails :op="op" />
  </div>
</template>
