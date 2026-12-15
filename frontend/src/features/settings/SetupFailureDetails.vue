<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { SetupOperation } from "../../api/setup";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { reportKey } from "../../domain/v1/setup";
import { causeKeys, reportText } from "../../domain/v1/setupReport";
import type { MessageKey } from "../../i18n";
import { ja } from "../../i18n/ja";

/**
 * #101: why a setup attempt failed, for SetupWizard and V1Verify. The short line (failed step)
 * comes from the operation itself; the rest is the private report, loaded only when the person
 * opens "Details" (GET, read only) for a selected attempt of this operation. Copy
 * puts only the redacted report text on the clipboard. Nothing is shown on success.
 */
/** `summary: false` when the caller already names the failed step in its own heading (Setup run). */
const props = withDefaults(defineProps<{ op: SetupOperation; testid: string; summary?: boolean }>(), { summary: true });
const core = useCore();
if (!core.v1) throw new Error("v1 core is not active");
const setup = core.v1.setup;
const state = useStore(setup.store);
const { t } = useI18n();
const known = (key: string): MessageKey | null => (key in ja ? (key as MessageKey) : null);
const label = (prefix: string, code: string | null | undefined) => (code ? t(known(`${prefix}.${code}`) ?? "fs.code.other", { code }) : "");

const key = computed(() => reportKey(props.op));
const report = computed(() => (state.value.report.key === key.value ? state.value.report : null));
const data = computed(() => (report.value?.phase === "done" ? report.value.data : null));
const logOpen = ref<"idle" | "pending" | "failed" | "done">("idle");
const openedFile = ref<string | null>(null);
watch(() => [data.value?.operationId, data.value?.attemptId], () => {
  logOpen.value = "idle";
  openedFile.value = null;
});

async function openLog(): Promise<void> {
  const current = data.value;
  if (!current?.attemptId) return;
  logOpen.value = "pending";
  try {
    const file = await setup.openLogFolder(current.operationId, current.attemptId);
    if (data.value === current) {
      openedFile.value = file;
      logOpen.value = "done";
    }
  } catch {
    if (data.value === current) logOpen.value = "failed";
  }
}

function selectAttempt(event: Event): void {
  const target = event.target;
  if (target instanceof HTMLSelectElement) void setup.loadReport(target.value);
}

const failure = computed(() => data.value?.failure ?? null);
const failedStep = computed(() => {
  const id = props.op.error?.stepId ?? props.op.steps.find((s) => s.status === "failed" || s.status === "interrupted")?.stepId ?? null;
  return props.op.steps.find((s) => s.stepId === id) ?? null;
});
const causes = computed(() => causeKeys(data.value));
const cause = computed(() => t(known(causes.value.cause) ?? "fs.cause.unknown"));
const hint = computed(() => t(known(causes.value.hint) ?? "fs.hint.default"));
const text = computed(() => (data.value ? reportText(data.value) : ""));
const exit = computed(() => {
  const f = failure.value;
  if (!f) return "";
  if (f.exitCode !== null) return String(f.exitCode);
  return t(({ not_observed: "fs.diag.exitNotObserved", not_launched: "fs.diag.exitNotLaunched", not_applicable: "fs.diag.exitNotApplicable", exited: "fs.diag.exitNotApplicable" } as const)[f.exitObserved]);
});
const execution = computed(() => {
  const e = data.value?.execution;
  if (!e) return "";
  return ["engine", "variant", "device", "compute_type", "model_id", "diarization_device", "observed_encoder", "observed_decoder"]
    .filter((k) => e[k] !== null && e[k] !== undefined)
    .map((k) => `${k}=${String(e[k])}`)
    .join(", ");
});

const panel = ref<number[]>([]);
const copy = ref<"idle" | "done" | "failed">("idle");
watch(key, () => {
  panel.value = [];
  copy.value = "idle";
});
watch(panel, (open) => {
  if (open.length && (!report.value || report.value.phase === "idle")) void setup.loadReport();
});

async function copyText(): Promise<void> {
  try {
    await navigator.clipboard.writeText(text.value);
    copy.value = "done";
  } catch {
    copy.value = "failed";
  }
}
</script>

<template>
  <div class="u-stack u-tight" :data-testid="testid">
    <p v-if="summary" class="text-body-2" :data-testid="`${testid}-summary`">
      {{ failedStep ? t("fs.diag.summary", { step: label("fs.step", failedStep.kind) }) : t("fs.diag.summaryUnknown") }}
    </p>
    <v-expansion-panels v-model="panel" multiple variant="accordion">
      <v-expansion-panel :value="0" :data-testid="`${testid}-panel`">
        <v-expansion-panel-title :data-testid="`${testid}-open`">{{ t("fs.diag.details") }}</v-expansion-panel-title>
        <v-expansion-panel-text>
          <p v-if="report?.phase === 'pending'" class="text-body-2" role="status">{{ t("fs.diag.loading") }}</p>
          <ErrorAlert
            v-else-if="report?.phase === 'error' && report.error"
            :error="report.error"
            :title="t('fs.diag.loadFailed')"
            :testid="`${testid}-error`"
            :on-retry="() => setup.loadReport()"
          />
          <template v-else-if="data">
            <label v-if="data.attempts.length > 1" class="u-row text-body-2">
              {{ t("fs.diag.attempt") }}
              <select :value="data.attemptId" :data-testid="`${testid}-select-attempt`" @change="selectAttempt">
                <option v-for="attempt in data.attempts" :key="attempt.id" :value="attempt.id">#{{ attempt.number }}</option>
              </select>
            </label>
            <p v-if="!failure" class="text-body-2" :data-testid="`${testid}-none`">{{ t("fs.diag.none") }}</p>
            <template v-else>
              <dl class="text-body-2 u-stack u-tight" :data-testid="`${testid}-body`">
                <div>
                  <dt class="font-weight-medium">{{ t("fs.diag.cause") }}</dt>
                  <dd :data-testid="`${testid}-cause`">{{ cause }}</dd>
                </div>
                <div v-if="failure.stage">
                  <dt class="font-weight-medium">{{ t("fs.diag.stage") }}</dt>
                  <dd :data-testid="`${testid}-stage`">{{ label("fs.stage", failure.stage) }}</dd>
                </div>
                <div>
                  <dt class="font-weight-medium">{{ t("fs.diag.remedy") }}</dt>
                  <dd :data-testid="`${testid}-hint`">{{ hint }}</dd>
                </div>
              </dl>
              <p class="text-subtitle-2 mt-2">{{ t("fs.diag.errorDetails") }}</p>
              <dl class="text-body-2 u-stack u-tight" :data-testid="`${testid}-fields`">
                <div v-if="failure.stepId"><dt>{{ t("fs.diag.step") }}</dt><dd>{{ label("fs.step", failure.stepKind) }} ({{ failure.stepId }})</dd></div>
                <div v-if="data.attemptNumber !== null"><dt>{{ t("fs.diag.attempt") }}</dt><dd :data-testid="`${testid}-attempt`">{{ t("fs.diag.attemptValue", { n: data.attemptNumber, id: data.attemptId ?? "" }) }}</dd></div>
                <div v-if="failure.childOutcome"><dt>{{ t("fs.diag.outcome") }}</dt><dd :data-testid="`${testid}-outcome`"><code>{{ failure.childOutcome }}</code></dd></div>
                <div><dt>{{ t("fs.diag.exit") }}</dt><dd :data-testid="`${testid}-exit`">{{ exit }}</dd></div>
                <div v-if="failure.exceptionTypes.length"><dt>{{ t("fs.diag.exception") }}</dt><dd><code>{{ failure.exceptionTypes.join(", ") }}</code></dd></div>
                <div v-if="failure.detail"><dt>{{ t("fs.diag.message") }}</dt><dd :data-testid="`${testid}-detail`"><code>{{ failure.detail }}</code></dd></div>
                <div v-if="execution"><dt>{{ t("fs.diag.execution") }}</dt><dd :data-testid="`${testid}-execution`"><code>{{ execution }}</code></dd></div>
                <div v-if="data.durationMs !== null"><dt>{{ t("fs.diag.duration") }}</dt><dd>{{ t("fs.diag.durationValue", { s: (data.durationMs / 1000).toFixed(1) }) }}</dd></div>
                <div v-if="failure.outputSummary.length">
                  <dt>{{ t("fs.diag.output") }}</dt>
                  <dd><pre class="text-caption u-pre" :data-testid="`${testid}-output`">{{ failure.outputSummary.join("\n") }}</pre></dd>
                </div>
              </dl>
            </template>
            <p class="text-subtitle-2 mt-2">{{ t("fs.diag.log") }}</p>
            <p class="text-body-2" :data-testid="`${testid}-log`">
              <template v-if="data.log.file">{{ t("fs.diag.logFile", { file: openedFile ?? data.log.file }) }}</template>
              <template v-if="data.log.state !== 'available'"> {{ t(`fs.diag.log.${data.log.state}` as MessageKey) }}</template>
              <template v-if="data.log.writeFailures"> {{ t("fs.diag.writeFailures", { n: data.log.writeFailures }) }}</template>
            </p>
            <p v-if="data.attemptId && data.log.file" class="text-caption u-pre">{{ t("log.findAttempt", { id: data.attemptId }) }}</p>
            <div class="u-row">
              <v-btn
                v-if="data.log.file && data.attemptId" variant="outlined" :loading="logOpen === 'pending'"
                :data-testid="`${testid}-log-open`" @click="openLog"
              >
                {{ t("log.open") }}
              </v-btn>
              <v-btn variant="outlined" :data-testid="`${testid}-copy`" @click="copyText()">{{ t("fs.diag.copy") }}</v-btn>
              <span v-if="copy === 'done'" class="text-caption" role="status" :data-testid="`${testid}-copied`">{{ t("fs.diag.copied") }}</span>
            </div>
            <p v-if="logOpen === 'failed'" class="text-caption" role="alert">{{ t("log.attemptOpenFailed") }}</p>
            <p v-else-if="logOpen === 'done'" class="text-caption" role="status">{{ t("log.opened") }}</p>
            <p class="text-caption">{{ t("fs.diag.copyNote") }}</p>
            <template v-if="copy === 'failed'">
              <p class="text-caption" role="alert">{{ t("fs.diag.copyFailed") }}</p>
              <pre class="text-caption u-pre" :data-testid="`${testid}-text`">{{ text }}</pre>
            </template>
          </template>
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>
  </div>
</template>

<style scoped>
.u-pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 16rem;
  overflow: auto;
}
dt {
  font-weight: 500;
}
dd {
  margin: 0 0 0.25rem;
  overflow-wrap: anywhere;
}
</style>
