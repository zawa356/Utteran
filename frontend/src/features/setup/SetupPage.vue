<script setup lang="ts">
import { mdiRadar, mdiWrenchOutline } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { bootSetup } from "./bootSetup";
import ConfigCard from "./ConfigCard.vue";
import MachineCard from "./MachineCard.vue";
import RecoveryError from "./RecoveryError.vue";
import SetupLogHistory from "./SetupLogHistory.vue";
import SetupWizard from "./SetupWizard.vue";
import { useSetupText } from "./useSetupText";

/**
 * The Setup page (prototype `sections/SetupSection.vue`, non-first-run): the environment overview
 * from real data — the selected configuration with its readiness (F-A) and this PC (F-B
 * diagnostics) — with "Re-detect" (refreshes the diagnostics only) and "Set up…" (opens the wizard
 * in place of the page). The wizard is also shown, without asking, while the controller has
 * something to show: a plan under review, a start whose outcome is unknown, or an operation (a
 * reload recovers it from the server). Closing the wizard returns to this overview.
 */
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const { t } = useSetupText();
const manual = ref(false);
const active = computed(() => state.value.operation !== null || state.value.plan.plan !== null || state.value.plan.phase === "pending" || state.value.start.unknown);
const open = computed(() => manual.value || active.value);
const diag = computed(() => state.value.diagnostics.data);
/** #103 P2-1: the server's setup state is unknown (recovery failed): show it, offer no new setup. */
const recoveryUnknown = computed(() => {
  void state.value;
  return setup.recoveryUnknown();
});
const detecting = computed(() => state.value.diagnostics.phase === "pending" || diag.value?.phase === "running");

function openWizard(): void {
  manual.value = true;
}
function redetect(): void {
  void setup.redetect(!diag.value || diag.value.phase === "idle" ? false : true);
}
onMounted(() => bootSetup(core));
// Opening the page writes nothing: readiness (a read-only POST) is asked only on "Check".
</script>

<template>
  <div class="u-setup-page" data-testid="section-setup">
    <SetupWizard v-if="open" @close="manual = false" @finished="core.shell.navigate('transcribe')" />
    <section v-else class="u-page p-page-wide u-stack" aria-labelledby="setup-heading" data-testid="setup-page">
      <div class="u-row">
        <h1 id="setup-heading" class="u-heading">{{ t("section.setup") }}</h1>
        <v-spacer />
        <v-btn variant="tonal" :prepend-icon="mdiRadar" :loading="detecting" :disabled="detecting" data-testid="setup-redetect" @click="redetect">{{ t("fs.diag.redetect") }}</v-btn>
        <v-btn variant="tonal" color="primary" :prepend-icon="mdiWrenchOutline" :disabled="recoveryUnknown" data-testid="env-setup" @click="openWizard">{{ t("ui3.setup.open") }}</v-btn>
      </div>
      <RecoveryError v-if="recoveryUnknown && state.recovery.phase === 'error'" />
      <div class="p-profiles" data-testid="env-profiles">
        <ConfigCard @setup="openWizard" @verify="openWizard" />
        <MachineCard />
      </div>
      <SetupLogHistory />
    </section>
  </div>
</template>

<style scoped>
.u-setup-page {
  min-height: 100%;
}
</style>
