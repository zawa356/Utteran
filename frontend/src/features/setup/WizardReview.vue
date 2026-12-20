<script setup lang="ts">
import { computed } from "vue";
import type { SetupPlan } from "../../api/setup";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useSetupText } from "./useSetupText";

/**
 * Review (prototype `WizardReview.vue`, B8 read-only plan; UX-014/015/016/017): ONE table of what
 * the plan will do (what is new, checked, reused or kept), the download size as far as the plan
 * knows it, and — only when the plan needs them — the token and the terms. The internal plan (ids,
 * hash, steps with their targets, the raw changes) is in the folded "Details" for debugging.
 * Nothing runs before Start (approval of exactly this plan's hash, then the operation).
 */
const emit = defineEmits<{ fix: [] }>();
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const token = useStore(core.token.store);
const { t, known, profileName, assetName, stepName, bytes } = useSetupText();
const plan = computed(() => state.value.plan.plan);
const verifying = computed(() => state.value.mode === "verify");
const choice = computed(() => state.value.choice);

type Change = SetupPlan["changes"][number];
function itemName(c: Change): string {
  if (c.kind === "profile") return t("fs.item.profile", { profile: profileName(c.id) });
  if (c.kind === "native") return t("fs.item.native", { variant: c.id });
  if (c.kind === "ir") return t("fs.item.ir", { model: assetName(c.id) });
  if (c.kind === "model") {
    if (c.id.startsWith("pyannote:") || c.id.startsWith("whisper-cpp-vad:")) return assetName(c.id);
    return t("fs.item.model", { model: assetName(c.id) });
  }
  return c.id;
}
function actionName(c: Change): string {
  const action = c.kind === "model" && c.action === "create" ? "download" : c.action;
  const key = known(`fs.action.${action}`);
  return key ? t(key) : c.action;
}
const kept = computed(() => (plan.value ? plan.value.preserved.filter((p) => p !== plan.value?.profileKind) : []));
// #8 H7: a pinned prebuilt whisper.cpp is fetched with a known size and needs no build tools.
const nativePrebuilt = computed(() => plan.value?.changes.some((c) => c.kind === "native" && c.reason === "native_prebuilt") === true);
const localNativeBuild = computed(() => plan.value?.steps.some((s) => s.kind === "native_build") === true && !nativePrebuilt.value);
const sizeUnknownReason = computed(() => plan.value?.steps.some((s) => s.kind === "venv_sync") === true || localNativeBuild.value);
const download = computed(() => {
  const p = plan.value;
  if (!p) return "";
  if (p.estimate.downloadBytes === null) return sizeUnknownReason.value ? t("fs.review.sizeUnknownRuntime") : t("fs.review.sizeUnknown");
  if (p.estimate.downloadBytes === 0) return t("fs.review.sizeNone");
  return t("fs.review.sizeApprox", { size: bytes(p.estimate.downloadBytes) });
});
const needsCredential = computed(() => (plan.value?.missingCredentials.length ?? 0) > 0);
const needsTerms = computed(() => (plan.value?.requiredAgreements.length ?? 0) > 0);
const native = localNativeBuild;
const tokenPresent = computed(() => token.value.status?.configured === true);
</script>

<template>
  <div class="u-stack p-wizard__page" data-testid="fsetup-review-step">
    <h2 class="p-wizard__title">{{ verifying ? t("ui3.setup.titleVerify") : t("ui3.setup.step.review") }}</h2>
    <div v-if="state.plan.phase === 'pending'" role="status" class="u-stack u-tight" data-testid="fsetup-plan-pending">
      <v-progress-linear indeterminate color="primary" :aria-label="t('fs.plan.creating')" />
      <span class="text-body-medium">{{ t("fs.plan.creating") }}</span>
    </div>
    <ErrorAlert v-if="state.plan.phase === 'error' && state.plan.error" :error="state.plan.error" :title="t('fs.plan.failed')" testid="fsetup-plan-error" />
    <!-- #103 P2-2: a failed (or unknown) verification plan stays here with an explicit retry. -->
    <div v-if="verifying && !plan && state.plan.phase === 'error'" class="u-row">
      <v-btn variant="tonal" color="primary" :disabled="state.plan.phase !== 'error'" data-testid="fsetup-plan-retry" @click="setup.createPlan()">{{ t("common.retry") }}</v-btn>
    </div>
    <section v-if="plan" class="u-stack" :aria-label="t('ui3.setup.step.review')" data-testid="fsetup-review">
      <p v-if="verifying" class="text-body-medium" data-testid="fsetup-verify-review">{{ t("fs.verify.review", { model: assetName(plan.verification?.modelRef), profile: profileName(plan.profileKind) }) }}</p>
      <v-table density="compact" class="p-plan" data-testid="fsetup-changes">
        <thead>
          <tr>
            <th>{{ t("fs.review.colItem") }}</th>
            <th>{{ t("fs.review.colAction") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(c, i) in plan.changes" :key="i" :data-kind="c.kind" :data-action="c.action">
            <td>{{ itemName(c) }}</td>
            <td>{{ actionName(c) }}</td>
          </tr>
          <tr v-for="p in kept" :key="`kept-${p}`" class="p-plan__kept" data-testid="fsetup-preserved">
            <td>{{ t("fs.item.profile", { profile: profileName(p) }) }}</td>
            <td>{{ t("fs.action.keep") }}</td>
          </tr>
          <tr class="font-weight-medium">
            <td>{{ t("fs.review.download") }}</td>
            <td data-testid="fsetup-estimate">{{ download }}</td>
          </tr>
        </tbody>
      </v-table>
      <p v-if="native" class="text-body-small" data-testid="fsetup-native-tools">{{ t("fs.review.nativeTools") }}</p>
      <p v-if="plan.verification?.cudaDevice" class="text-body-medium" data-testid="fsetup-review-gpu">{{ t("fs.review.gpu", { name: plan.verification.cudaDevice.name }) }}</p>

      <div v-if="needsCredential || needsTerms">
        <dl class="p-dl text-body-medium" data-testid="fsetup-requirements">
          <template v-if="needsCredential || plan.diarizationEnabled">
            <dt>{{ t("fs.review.token") }}</dt>
            <dd v-if="needsCredential" data-testid="fsetup-credential-missing">{{ t("fs.review.tokenMissing") }}</dd>
            <dd v-else>{{ tokenPresent ? t("fs.review.tokenPresent") : t("fs.review.tokenNotNeeded") }}</dd>
          </template>
          <template v-if="needsTerms">
            <dt>{{ t("fs.review.terms") }}</dt>
            <dd v-if="!choice.agreementAccepted" data-testid="fsetup-agreement-missing">{{ t("fs.review.termsMissing") }}</dd>
            <dd v-else>{{ t("fs.review.termsAccepted") }}</dd>
          </template>
        </dl>
      </div>
      <v-checkbox
        v-if="verifying && needsTerms"
        :label="t('fs.choice.agreement')"
        :model-value="choice.agreementAccepted"
        color="primary"
        hide-details
        data-testid="fsetup-verify-agreement"
        @update:model-value="(on: boolean | null) => setup.acceptVerificationAgreement(on === true)"
      />
      <v-btn
        v-else-if="!verifying && (needsCredential || (needsTerms && !choice.agreementAccepted))"
        variant="outlined"
        class="align-self-start"
        :disabled="state.start.phase === 'pending' || state.start.unknown"
        data-testid="wizard-fix-requirements"
        @click="emit('fix')"
      >
        {{ t("fs.review.fixRequirements") }}
      </v-btn>
      <ErrorAlert v-if="state.start.phase === 'error' && state.start.error" :error="state.start.error" :title="t('fs.review.startFailed')" testid="fsetup-start-error" />

      <details class="u-more" data-testid="fsetup-plan-details">
        <summary>{{ t("fs.detail.planTitle") }}</summary>
        <div>
          <dl class="p-dl text-body-medium">
            <dt>{{ t("fs.detail.plan") }}</dt>
            <dd><code>{{ plan.id }}</code> · r{{ plan.revision }} · {{ plan.state }}</dd>
            <dt>{{ t("fs.detail.profile") }}</dt>
            <dd>{{ plan.profileKind }}</dd>
            <dt>{{ t("fs.detail.models") }}</dt>
            <dd><code>{{ plan.modelRefs.join(", ") }}</code></dd>
            <template v-if="plan.verification">
              <dt>{{ t("fs.detail.verification") }}</dt>
              <dd><code>{{ plan.verification.recipeId }} · {{ plan.verification.modelRef }} · {{ plan.verification.settingsSha256.slice(0, 16) }}</code></dd>
            </template>
            <dt>{{ t("fs.detail.hash") }}</dt>
            <dd><code class="u-break">{{ plan.planHash }}</code></dd>
            <dt>{{ t("fs.detail.expires") }}</dt>
            <dd>{{ plan.expiresAt }}</dd>
            <template v-if="plan.requiredAgreements.length || plan.missingCredentials.length">
              <dt>{{ t("fs.detail.requirements") }}</dt>
              <dd><code>{{ [...plan.requiredAgreements, ...plan.missingCredentials].join(", ") }}</code></dd>
            </template>
          </dl>
          <p class="text-body-medium font-weight-medium mt-2">{{ t("ui3.setup.steps") }}</p>
          <ol class="text-body-medium u-setup-steps" data-testid="fsetup-steps">
            <li v-for="s in plan.steps" :key="s.id">{{ stepName(s.kind, s.target) }} <code>{{ s.id }} · {{ s.kind }}<template v-if="s.target"> · {{ s.target }}</template></code></li>
          </ol>
          <p class="text-body-medium font-weight-medium mt-2">{{ t("fs.detail.changes") }}</p>
          <ul class="text-body-medium u-setup-steps" data-testid="fsetup-changes-raw">
            <li v-for="(c, i) in plan.changes" :key="i"><code>{{ c.kind }} · {{ c.id }} · {{ c.action }} · {{ c.reason }}</code></li>
          </ul>
        </div>
      </details>
    </section>
  </div>
</template>

<style scoped>
.u-setup-steps {
  margin: 4px 0 0;
  padding-left: 1.4em;
  overflow-wrap: anywhere;
}
</style>
