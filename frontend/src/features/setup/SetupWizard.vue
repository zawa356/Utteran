<script setup lang="ts">
import { mdiArrowLeft, mdiArrowRight, mdiPlay } from "@mdi/js";
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { cudaChoiceRequired, goesHomeAfterDone, isTerminal } from "../../domain/v1/setup";
import type { MessageKey } from "../../i18n";
import { bootSetup } from "./bootSetup";
import { useSetupText } from "./useSetupText";
import WizardDone from "./WizardDone.vue";
import WizardEnvironment from "./WizardEnvironment.vue";
import WizardFeatures from "./WizardFeatures.vue";
import WizardReview from "./WizardReview.vue";
import WizardRun from "./WizardRun.vue";
import RecoveryError from "./RecoveryError.vue";
import WizardWelcome from "./WizardWelcome.vue";

/**
 * #96 Design Freeze port of the prototype's SetupWizard frame (`preview/wizard/SetupWizard.vue`):
 * head (title + quiet step position), one page per step, and a footer that keeps its buttons in the
 * same places on every page (close on the left; back and next/start on the right) and stays at the
 * bottom of the wizard area (sticky) at small heights.
 *
 * The step follows the real SetupController (束F, B8): an operation shows run/done; a plan is
 * reviewed only after it was created; a start whose outcome is unknown stays on the review; a
 * re-verification (`mode === "verify"`) is its review only. Nothing runs before the person presses
 * Start on the reviewed plan (approval + start = `confirmAndStart`).
 *
 * `firstRun` (UX-013): the wizard is the whole window; "Later" (`wizard-close`) leaves it at any
 * step except Done without discarding anything (a plan or an operation stays on the server and is
 * shown again on the Setup page). On the Setup page the left button closes the wizard and returns to
 * the overview (a reviewed plan is discarded, a finished result dismissed). Done → "Done" (primary,
 * bottom right) closes it; it never exits the app.
 */
const props = defineProps<{ firstRun?: boolean }>();
const emit = defineEmits<{ close: []; finished: [] }>();
const core = useCore();
if (!core.v1) throw new Error("v1 core is not active");
const setup = core.v1.setup;
const state = useStore(setup.store);
const library = useStore(core.v1.library.store);
const { t } = useSetupText();

type Step = "welcome" | "environment" | "features" | "review" | "run" | "done";
type EditStep = "welcome" | "environment" | "features" | "review";
const steps = computed<EditStep[]>(() => (props.firstRun ? ["welcome", "environment", "features", "review"] : ["environment", "features", "review"]));
const op = computed(() => state.value.operation);
const verifying = computed(() => state.value.mode === "verify");
const initial = (): EditStep => (state.value.plan.plan || state.value.start.unknown ? "review" : steps.value[0]!);
const uiStep = ref<EditStep>(initial());
const current = computed<Step>(() => {
  const o = op.value;
  const reviewed = state.value.plan.plan;
  // #103 P2-2: a re-verification planned from a finished result (Done) or the Setup page shows its
  // own review — pending, failed (with retry) or ready — until its operation exists.
  const planning = state.value.plan.phase === "pending" || state.value.plan.phase === "error" || state.value.start.unknown;
  if (verifying.value && (!o || isTerminal(o)) && ((reviewed && (!o || o.planId !== reviewed.id)) || (!reviewed && planning))) return "review";
  if (o) return o.status === "succeeded" ? "done" : "run";
  if (verifying.value) return "review";
  if (uiStep.value === "review") return state.value.plan.plan || state.value.start.unknown ? "review" : "features";
  return uiStep.value;
});
const index = computed(() => steps.value.indexOf(current.value as EditStep));
// A start whose outcome is unknown stays on the review until it is re-checked (never dropped).
watch(() => state.value.start.unknown, (unknown) => {
  if (unknown) uiStep.value = "review";
});
// After a finished result is dismissed the wizard starts again from the beginning.
watch(op, (now, before) => {
  if (before && !now && !verifying.value) uiStep.value = steps.value[0]!;
});

const configured = computed(() => library.value.presets.items.length > 0 || library.value.policies.items.length > 0);
const title = computed(() => {
  if (verifying.value) return t("ui3.setup.titleVerify");
  return props.firstRun || !configured.value ? t("ui3.setup.title") : t("ui3.setup.titleAdd");
});
const position = computed(() => {
  if (current.value === "run") return t("ui3.setup.position.run");
  if (current.value === "done") return t("ui3.setup.position.done");
  if (verifying.value) return t("ui3.setup.step.review");
  return t("ui3.setup.stepOf", { n: index.value + 1, total: steps.value.length, name: t(`ui3.setup.step.${current.value}` as MessageKey) });
});

const startUnknown = computed(() => state.value.start.unknown);
/**
 * First run: until the controller's first recovery answered, an unfinished operation may still be
 * on the server — a neutral loading state, no welcome and no "Later" (owner review of F-04).
 */
/**
 * #103 P2-1 (and re-review): until the server confirmed whether an operation exists — first read,
 * re-check, or a failed read — no new setup is offered. Pending: a neutral loading line; failed: the
 * error and "Check again". First run hides "Later" only while the read is pending (owner review of
 * F-04); after a failed read, leaving stays possible.
 */
const recoveryUnknown = computed(() => {
  void state.value;
  return setup.recoveryUnknown() && state.value.plan.plan === null && !state.value.start.unknown;
});
const recoveryFailed = computed(() => recoveryUnknown.value && state.value.recovery.phase === "error");
const recovering = computed(() => recoveryUnknown.value && !recoveryFailed.value);
const editStep = computed(() => current.value === "welcome" || current.value === "environment" || current.value === "features");
const running = computed(() => op.value !== null && !isTerminal(op.value));
const acting = computed(() => state.value.action.phase === "pending");
const canStart = computed(() => {
  const plan = state.value.plan.plan;
  return plan !== null && plan.missingCredentials.length === 0 && (plan.requiredAgreements.length === 0 || state.value.choice.agreementAccepted) && state.value.start.phase !== "pending";
});

/** #126: several NVIDIA GPUs and none chosen yet: the environment step cannot be left forward. */
const gpuMissing = computed(() => state.value.mode !== "verify" && cudaChoiceRequired(state.value.choice, state.value.diagnostics.data) && !state.value.choice.cudaDevice);
/**
 * #127 P2-1: a verification stopped because the GPU was not chosen or not provable (e.g. a first
 * run whose CUDA runtime did not exist yet when the GPUs were detected). A retry would run the
 * same plan again, so the way forward is: detect again, choose the GPU, review a new plan.
 */
const gpuReselect = computed(() => op.value?.status === "failed" && op.value.steps.some((s) => s.status === "failed" && s.reasonCode === "smoke_gpu_selection"));
async function reselectGpu(): Promise<void> {
  if (!gpuReselect.value || setup.startUnknown()) return;
  setup.dismissResult();
  await nextTick();
  uiStep.value = "environment";
  await setup.redetect(true);
}
function next(): void {
  if (current.value === "environment" && gpuMissing.value) return;
  if (current.value === "welcome") uiStep.value = "environment";
  else if (current.value === "environment") uiStep.value = "features";
}
function back(): void {
  if (setup.startUnknown()) return;
  if (current.value === "features") uiStep.value = "environment";
  else if (current.value === "environment" && props.firstRun) uiStep.value = "welcome";
}
async function makePlan(): Promise<void> {
  if (await setup.createPlan()) uiStep.value = "review";
}
/** Back from the review: the plan is discarded (a new one is made from the edited choice). */
async function discard(): Promise<void> {
  // #103 re-review P2-2: never while a plan is being created (its late answer would land elsewhere).
  if (state.value.plan.phase === "pending" || state.value.start.phase === "pending" || setup.startUnknown()) return;
  const wasVerify = verifying.value;
  await setup.discardPlan();
  if (wasVerify) {
    setup.setMode("standard");
    uiStep.value = steps.value[0]!;
    // Review P3-2: after a first-run success (defaults exist) Back leaves to the normal shell.
    if (!props.firstRun || configured.value) emit("close");
  } else uiStep.value = "features";
}
/** The left footer button. First run: leave, keep everything. Setup page: back to the overview. */
async function close(): Promise<void> {
  if (!props.firstRun) {
    if (state.value.plan.plan && !setup.startUnknown() && state.value.start.phase !== "pending") {
      const wasVerify = verifying.value;
      await setup.discardPlan();
      if (wasVerify) setup.setMode("standard");
    }
    if (isTerminal(op.value)) setup.dismissResult();
  }
  emit("close");
}
function finish(): void {
  // UX-028: "Done" exists only after a succeeded operation; a re-verification (verify) keeps its own destination.
  const succeeded = goesHomeAfterDone(op.value, state.value.mode);
  setup.dismissResult();
  if (succeeded) emit("finished");
  emit("close");
}
const closeDisabled = computed(() => !props.firstRun && (running.value || state.value.start.phase === "pending" || state.value.plan.phase === "pending"));

onMounted(() => {
  // The Setup page boots the controller itself; the first-run window does it here.
  if (props.firstRun) bootSetup(core);
});
</script>

<template>
  <section class="p-wizard" aria-labelledby="wizard-heading" data-testid="fsetup" :data-step="current" :data-entry="firstRun ? 'first_run' : verifying ? 'verify' : 'add'">
    <header class="p-wizard__head">
      <h1 id="wizard-heading" class="u-heading">{{ title }}</h1>
      <span class="text-body-medium" data-testid="fsetup-step-label">{{ position }}</span>
    </header>
    <div class="p-wizard__body">
      <div v-if="recovering && editStep" role="status" class="u-stack u-tight p-wizard__page" data-testid="fsetup-recovering">
        <v-progress-linear indeterminate color="primary" :aria-label="t('ui3.setup.recovering')" />
        <span class="text-body-medium">{{ t("ui3.setup.recovering") }}</span>
      </div>
      <RecoveryError v-else-if="recoveryFailed && editStep" />
      <WizardWelcome v-else-if="current === 'welcome'" />
      <WizardEnvironment v-else-if="current === 'environment'" />
      <WizardFeatures v-else-if="current === 'features'" />
      <WizardReview v-else-if="current === 'review'" @fix="discard" />
      <WizardRun v-else-if="current === 'run'" :first-run="firstRun" />
      <WizardDone v-else :first-run="firstRun" />
    </div>
    <footer v-if="!(firstRun && recovering && editStep)" class="p-wizard__foot" data-testid="fsetup-footer">
      <template v-if="current !== 'done'">
        <v-btn v-if="firstRun && !running" variant="text" :disabled="state.start.phase === 'pending' || startUnknown || state.plan.phase === 'pending'" data-testid="wizard-close" @click="close">{{ t("ui3.firstRun.later") }}</v-btn>
        <v-btn v-else-if="!running" variant="text" :disabled="closeDisabled" data-testid="wizard-close" @click="close">{{ t("common.close") }}</v-btn>
      </template>
      <v-spacer />
      <template v-if="!recoveryUnknown && editStep">
        <v-btn v-if="index > 0" variant="outlined" :prepend-icon="mdiArrowLeft" :disabled="startUnknown" data-testid="fsetup-back" @click="back">{{ t("ui3.setup.back") }}</v-btn>
        <v-btn v-if="current !== 'features'" color="primary" :append-icon="mdiArrowRight" :disabled="current === 'environment' && gpuMissing" data-testid="fsetup-next" @click="next">{{ t("ui3.setup.next") }}</v-btn>
        <v-btn
          v-else
          color="primary"
          :append-icon="mdiArrowRight"
          :loading="state.plan.phase === 'pending'"
          :disabled="state.plan.phase === 'pending' || startUnknown || gpuMissing"
          data-testid="fsetup-plan"
          @click="makePlan"
        >
          {{ t("ui3.setup.toReview") }}
        </v-btn>
      </template>
      <template v-else-if="current === 'review'">
        <v-btn variant="outlined" :prepend-icon="mdiArrowLeft" :disabled="state.start.phase === 'pending' || startUnknown || state.plan.phase === 'pending'" data-testid="fsetup-discard" @click="discard">{{ t("ui3.setup.back") }}</v-btn>
        <v-btn color="primary" :prepend-icon="mdiPlay" :disabled="!canStart" :loading="state.start.phase === 'pending'" data-testid="fsetup-start" @click="setup.confirmAndStart({ firstRun })">{{ t("fs.review.start") }}</v-btn>
      </template>
      <template v-else-if="current === 'run' && op">
        <v-btn v-if="['queued', 'running', 'waiting_user', 'interrupted'].includes(op.status)" variant="outlined" :loading="acting" data-testid="fsetup-cancel" @click="setup.act('cancel')">{{ t("fs.op.cancel") }}</v-btn>
        <v-btn v-if="['waiting_user', 'interrupted'].includes(op.status)" color="primary" :loading="acting" data-testid="fsetup-resume" @click="setup.act('resume')">{{ t("fs.op.resume") }}</v-btn>
        <v-btn v-if="gpuReselect" color="primary" :disabled="acting" data-testid="fsetup-gpu-reselect" @click="reselectGpu">{{ t("fs.gpu.reselect") }}</v-btn>
        <v-btn v-else-if="['failed', 'cancelled'].includes(op.status)" color="primary" :loading="acting" data-testid="fsetup-retry" @click="setup.act('retry')">{{ t("fs.op.retry") }}</v-btn>
      </template>
      <v-btn v-else-if="current === 'done'" color="primary" :loading="state.defaults.phase === 'pending'" data-testid="wizard-done" @click="finish">{{ t("ui3.setup.finish") }}</v-btn>
    </footer>
  </section>
</template>
