<script setup lang="ts">
import { isV1 } from "../../domain/v1/apiMode";
import { watch } from "vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import TranscribeInput from "../transcribe/TranscribeInput.vue";
import TranscribeJob from "../transcribe/TranscribeJob.vue";
import TranscribeOptions from "../transcribe/TranscribeOptions.vue";
import WorksetBar from "../transcribe/WorksetBar.vue";
import NormalFileCard from "./NormalFileCard.vue";
import NormalRunCard from "./NormalRunCard.vue";
import NormalSettingsCard from "./NormalSettingsCard.vue";

/**
 * Normal mode: one file → settings → run, with the S2 environment panel below (same controllers as
 * Expert). In v1 mode (`--next-ui-v1`, S5-A) the screen follows the Design Freeze (#96): left = the
 * file (with its output folder) and the few everyday settings, right = check/submit, status and
 * result. The settings and the run use the v1 path only; the legacy shape stays unchanged.
 *
 * #100 UX-034 (refinement, layout B): the file and its output folder span the top; below, the
 * settings and the run sit side by side, so the start button and the result stay in view at the
 * standard window size. Below 880 px the order is file → settings → run in one column.
 */
const { t } = useI18n();
const core = useCore();
const v1 = isV1(core.apiMode);
const inputs = useStore(core.inputs.store);
const shell = useStore(core.shell.store);
// A file added in Normal takes over the settings of the file shown before it (iteration 4 #14).
if (v1) {
  watch(
    () => [inputs.value.primaryId, inputs.value.rows.map((r) => r.clientFileId).join("|")] as const,
    ([now], [before, beforeRows]) => {
      if (shell.value.mode !== "normal" || !now || !before || now === before) return;
      const known = new Set((beforeRows ?? "").split("|"));
      const added = inputs.value.rows.map((r) => r.clientFileId).filter((id) => !known.has(id));
      if (added.includes(now) && known.has(before)) core.inputs.inheritSettings(before, added);
    },
  );
}
</script>

<template>
  <section v-if="v1" class="p-home" aria-labelledby="transcribe-heading" data-testid="normal-workspace">
    <h1 id="transcribe-heading" class="p-sr-only">{{ t("transcribe.title") }}</h1>
    <WorksetBar compact class="mb-3" />
    <div class="u-split">
      <NormalFileCard class="u-split__file" />
      <NormalSettingsCard />
      <NormalRunCard />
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
.p-home {
  container-type: inline-size;
}
.u-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.u-split__file {
  grid-column: 1 / -1;
}
@container (max-width: 879px) {
  .u-split {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
