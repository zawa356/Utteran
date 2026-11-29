<script setup lang="ts">
import { computed } from "vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import TranscribeInput from "../transcribe/TranscribeInput.vue";
import TranscribeJob from "../transcribe/TranscribeJob.vue";
import TranscribeOptions from "../transcribe/TranscribeOptions.vue";
import V1Job from "../transcribe/V1Job.vue";
import V1OutputFolder from "../transcribe/V1OutputFolder.vue";
import V1RowOutput from "../transcribe/V1RowOutput.vue";
import WorksetBar from "../transcribe/WorksetBar.vue";
import NormalSettingsCard from "./NormalSettingsCard.vue";

/**
 * Normal mode: one file → settings → run, with the S2 environment panel below (same controllers as
 * Expert). In v1 mode (`--next-ui-v1`, S5-A) the screen follows the Design Freeze (#96): left = the
 * file (with its output folder) and the few everyday settings, right = check/submit, status and
 * result. The settings and the run use the v1 path only; the legacy shape stays unchanged.
 */
const { t } = useI18n();
const core = useCore();
const v1 = core.apiMode === "v1-dev";
const inputs = useStore(core.inputs.store);
/** The file on screen with its own output folder (else the common folder is shown and edited). */
const primaryCustom = computed(() => {
  const row = inputs.value.rows.find((r) => r.clientFileId === inputs.value.primaryId);
  return row && row.output.kind === "custom" ? row.clientFileId : null;
});
</script>

<template>
  <section v-if="v1" class="u-page u-normal-layout" aria-labelledby="transcribe-heading" data-testid="normal-workspace">
    <h1 id="transcribe-heading" class="u-sr-only">{{ t("transcribe.title") }}</h1>
    <WorksetBar compact class="u-workset-strip" />
    <div class="u-normal-grid">
      <div class="u-normal-col">
        <v-card class="u-fcard" tag="section" aria-labelledby="normal-file-heading" data-testid="normal-file">
          <div class="u-fcard__head"><h2 id="normal-file-heading" class="u-fcard__title">{{ t("ui3.normal.file") }}</h2></div>
          <TranscribeInput bare />
          <V1RowOutput v-if="primaryCustom" :ids="[primaryCustom]" />
          <V1OutputFolder v-else />
        </v-card>
        <NormalSettingsCard />
      </div>
      <v-card class="u-fcard" tag="section" aria-labelledby="normal-run-heading" data-testid="normal-run">
        <div class="u-fcard__head"><h2 id="normal-run-heading" class="u-fcard__title">{{ t("ui3.normal.run") }}</h2></div>
        <V1Job bare />
      </v-card>
    </div>
  </section>
  <section v-else class="u-page u-stack" aria-labelledby="transcribe-heading" data-testid="normal-workspace">
    <h1 id="transcribe-heading" class="u-heading">{{ t("transcribe.title") }}</h1>
    <v-alert type="info" density="compact" data-testid="transcribe-not-migrated">{{ t("transcribe.notMigrated") }}</v-alert>
    <v-card class="pa-3"><TranscribeInput /></v-card>
    <v-card class="pa-3"><TranscribeOptions /></v-card>
    <v-card class="pa-3"><TranscribeJob /></v-card>
    <v-card class="pa-3"><EnvironmentPanel /></v-card>
  </section>
</template>

<style scoped>
.u-normal-layout {
  max-width: 1180px;
  padding: 12px 20px 20px;
  container-type: inline-size;
}
.u-normal-grid {
  display: grid;
  align-items: start;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr);
}
.u-normal-col > * + * {
  margin-top: 16px;
}
.u-workset-strip {
  margin-bottom: 12px;
}
@container (min-width: 880px) {
  .u-normal-grid {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
}
</style>
