<script setup lang="ts">
import { mdiAlertOutline, mdiCheckCircleOutline } from "@mdi/js";
import { computed } from "vue";
import type { ProfileKind } from "../../api/setup";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { isTerminal, readinessKey, verificationCandidate, verifyRefusal } from "../../domain/v1/setup";
import { useSetupText } from "./useSetupText";

/**
 * F-A readiness of the selected configuration (read-only: no inference, no token): one state line —
 * can transcription run now, or why not — with "Check again" as a secondary action and, when a
 * candidate can be verified, "Verify…" (plan → review → explicit start, never automatic). The
 * memory-unknown note stays short and visible (a short verification does not guarantee long files).
 * The answer is shown only for the Preset/Policy revisions it was computed for (PR #91 P3).
 */
const emit = defineEmits<{ verify: [] }>();
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const library = useStore(core.v1!.library.store);
const { t, code, profileName, memoryLabel } = useSetupText();
const selection = computed(() => (library.value.preset.item && library.value.policy.item ? true : false));
const readiness = computed(() =>
  state.value.readiness.key !== null && state.value.readiness.key === readinessKey(library.value.preset.item, library.value.policy.item) ? state.value.readiness.data : null,
);
const pending = computed(() => state.value.readiness.phase === "pending");
// #146 S3-07: the candidate the planned smoke verifies for the selected profile and settings.
const verifiable = computed(() =>
  readiness.value?.state === "not_ready" ? verificationCandidate(readiness.value.candidates, library.value.preset.item?.settings ?? null) : null,
);
const verifyBlocked = computed(() => verifyRefusal(library.value.preset.item?.settings ?? null));
const running = computed(() => state.value.operation !== null && !isTerminal(state.value.operation));
/** #103 re-review P2-1: no re-verification until the server confirmed whether an operation exists. */
const recoveryUnknown = computed(() => {
  void state.value;
  return setup.recoveryUnknown();
});
const issues = computed(() => {
  const r = readiness.value;
  if (!r || r.state === "ready") return [];
  // Memory issues name which memory (RAM / VRAM / unknown) from the candidate's device.
  const entries = [
    ...r.candidates.flatMap((c) => c.issues.map((i) => ({ kind: i.includes(":") ? i.split(":")[0] : "", code: i.split(":")[1] ?? i, device: c.device }))),
    ...r.reasonCodes.map((c) => ({ kind: c.startsWith("memory_") ? "memory" : "", code: c, device: r.selected?.device ?? null })),
  ];
  const text = entries.map((e) => {
    const base = code("fs.issue", e.code, "fs.code.other");
    return e.kind === "memory" ? t("fs.issue.withMemory", { kind: memoryLabel(e.device), text: base }) : base;
  });
  return [...new Set(text)];
});
const memoryWarning = computed(() => t("fs.ready.memoryWarning", { kind: memoryLabel(readiness.value?.selected?.device) }));
/**
 * #103 P2-2: the wizard opens first, so planning, a failed plan (with retry) and its review are shown
 * in one place; nothing starts until the person presses Start there.
 */
async function verify(): Promise<void> {
  const candidate = verifiable.value;
  if (!candidate || setup.recoveryUnknown()) return;
  emit("verify");
  await setup.prepareVerification(candidate.profileId as ProfileKind);
}
</script>

<template>
  <section class="u-stack u-tight" :aria-label="t('ui3.setup.readiness')" data-testid="fsetup-readiness">
    <p v-if="!selection" class="text-body-medium" data-testid="fsetup-ready-noselection">{{ t("fs.ready.noSelection") }}</p>
    <div v-else-if="pending" role="status" class="u-stack u-tight">
      <v-progress-linear indeterminate color="primary" :aria-label="t('fs.ready.checking')" />
      <span class="text-body-medium">{{ t("fs.ready.checking") }}</span>
    </div>
    <div v-else-if="readiness?.state === 'ready'" class="u-row" role="status" data-testid="fsetup-ready-yes">
      <v-icon :icon="mdiCheckCircleOutline" color="success" aria-hidden="true" />
      <span class="text-body-large">{{ t("fs.ready.yes") }}</span>
      <span v-if="readiness.selected" class="text-body-medium">{{ t("fs.ready.on", { profile: profileName(readiness.selected.profileId) }) }}</span>
    </div>
    <div v-else-if="readiness" class="u-stack u-tight" role="status" data-testid="fsetup-ready-no">
      <div class="u-row">
        <v-icon :icon="mdiAlertOutline" color="warning" aria-hidden="true" />
        <span class="text-body-large">{{ t("fs.ready.no") }}</span>
      </div>
      <ul class="p-bullets" data-testid="fsetup-ready-issues">
        <li v-for="i in issues" :key="i">{{ i }}</li>
      </ul>
    </div>
    <p v-else-if="state.readiness.phase !== 'error'" class="text-body-medium" data-testid="fsetup-ready-unknown">{{ t("fs.ready.notChecked") }}</p>
    <p v-if="readiness?.state === 'ready' && readiness.reasonCodes.includes('memory_unknown')" class="p-reason text-body-medium" data-testid="gsetup-memory-warning">
      <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />{{ memoryWarning }}
    </p>
    <ErrorAlert v-if="state.readiness.phase === 'error' && state.readiness.error" :error="state.readiness.error" :title="t('fs.ready.failed')" testid="fsetup-ready-error" />
    <div v-if="selection" class="u-row">
      <v-btn v-if="verifiable && !running" color="primary" variant="tonal" :disabled="verifyBlocked !== null || state.start.unknown || recoveryUnknown || state.plan.phase === 'pending'" data-testid="fsetup-verify" @click="verify">{{ t("fs.ready.verify") }}</v-btn>
      <v-btn variant="text" :disabled="pending" data-testid="fsetup-ready-check" @click="setup.checkReadiness()">{{ readiness ? t("fs.ready.check") : t("fs.ready.checkFirst") }}</v-btn>
    </div>
    <p v-if="verifiable && verifyBlocked" class="text-body-medium" data-testid="fsetup-verify-blocked">{{ code("fs.verifyBlocked", verifyBlocked) }}</p>
    <details v-if="readiness" class="u-more" data-testid="fsetup-ready-details">
      <summary>{{ t("fs.detail.routeTitle") }}</summary>
      <div>
        <dl class="p-dl text-body-medium">
          <template v-if="readiness.selected">
            <dt>{{ t("fs.detail.selected") }}</dt>
            <dd><code>{{ readiness.selected.recipeId }} · {{ readiness.selected.profileId }} · {{ readiness.selected.modelId }} · {{ readiness.selected.device }}</code></dd>
          </template>
          <template v-if="readiness.reasonCodes.length">
            <dt>{{ t("fs.detail.reasons") }}</dt>
            <dd><code>{{ readiness.reasonCodes.join(", ") }}</code></dd>
          </template>
          <template v-for="c in readiness.candidates" :key="c.recipeId + c.profileId">
            <dt>{{ t("fs.detail.candidate") }}</dt>
            <dd>
              <code>{{ c.recipeId }} · {{ c.profileId }} · {{ c.modelId }} · {{ c.device }} · {{ c.runnable }}<template v-if="c.verifiable"> · verifiable</template></code>
              <div v-if="c.issues.length || c.workerIssues.length" class="text-body-small"><code>{{ [...c.issues, ...c.workerIssues].join(", ") }}</code></div>
            </dd>
          </template>
        </dl>
      </div>
    </details>
  </section>
</template>
