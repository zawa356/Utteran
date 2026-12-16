<script setup lang="ts">
import { mdiFileMusicOutline, mdiFilePlusOutline, mdiFileReplaceOutline } from "@mdi/js";
import { computed, nextTick, ref, watch } from "vue";
import { fileName } from "../../api/legacyJobs";
import { useI18n } from "../../composables/core";
import { useTranscription } from "../../composables/transcription";
import { useStore } from "../../composables/useStore";
import { countItems } from "../../domain/batchSubmission";
import { isLocked, MAX_INPUTS } from "../../domain/inputCollection";
import { MAX_JOB_PATH_LENGTH } from "../../domain/paths";
import type { MessageKey } from "../../i18n";
import RowStatusChip from "../transcribe/RowStatusChip.vue";
import V1RowOutput from "../transcribe/V1RowOutput.vue";
import { useInputAdd } from "./useInputAdd";

/**
 * Design Freeze Normal "ファイル" card (prototype `normal/NormalFileCard.vue`): the ONE file Normal
 * works on — the list's primary row — with its output folder. "別のファイルにする…" opens the OS
 * dialog and adds the file (rows prepared in Expert stay untouched); a typed absolute path and a
 * native drop add files too. Several rows (from Expert) can be switched with the compact select.
 *
 * #100 UX-034 (refinement): the file name leads; the full path is one muted line (full text on
 * hover). Typing a path is behind "パスを指定" and opens by itself when the OS dialog is not
 * available or failed, or when a typed value is pending, so it is never out of reach.
 */
const { core, list, batch, primary, primaryStatus, statusOf } = useTranscription();
const add = useInputAdd();
const { t } = useI18n();

const rows = computed(() => list.value.rows);
const choices = computed(() => rows.value.map((r) => ({ title: fileName(r.inputPath) ?? "?", subtitle: t(`tx.row.status.${statusOf(r.clientFileId)}` as MessageKey), value: r.clientFileId })));
const name = computed(() => (primary.value ? (fileName(primary.value.inputPath) ?? "?") : ""));
const missing = computed(() => primary.value?.availability === "missing" || primary.value?.availability === "not_file");
const batchRun = computed(() => batch.value.run);
// Until the saved workset has been restored, the empty-file prompt would flash; show a quiet bar instead.
const worksets = core.v1 ? useStore(core.v1.worksets.store) : null;
const restoring = computed(() => !!worksets && (worksets.value.phase === "idle" || worksets.value.phase === "loading"));
const typingOpen = ref(false);
// A successful add empties the typed value: the field folds away again (it reopens on request).
watch(() => rows.value.length, (now, before) => {
  if (now > before && list.value.typed === "") typingOpen.value = false;
});
const typing = computed(() => typingOpen.value || list.value.typed !== "" || add.pickError.value !== null);
const pathField = ref<{ focus: () => void } | null>(null);
async function openTyping() {
  typingOpen.value = !typing.value;
  if (typingOpen.value) {
    await nextTick();
    pathField.value?.focus();
  }
}
const batchCounts = computed(() => (batchRun.value && (batchRun.value.phase === "running" || batchRun.value.phase === "stopping") ? countItems(batchRun.value.items) : null));
</script>

<template>
  <v-card class="p-card u-filecard" tag="section" aria-labelledby="normal-file-heading" data-testid="normal-file" @dragover="add.refuseBrowserDrop" @drop="add.refuseBrowserDrop">
    <div class="p-card__head"><h2 id="normal-file-heading" class="p-card__title">{{ t("ui3.normal.file") }}</h2></div>
    <div class="u-filegrid">
      <section class="u-stack" aria-labelledby="tx-input-heading" data-testid="tx-input">
        <h3 id="tx-input-heading" class="p-sr-only">{{ t("tx.input.title") }}</h3>
        <v-progress-linear v-if="!primary && restoring" indeterminate color="primary" height="2" :aria-label="t('eb.label')" data-testid="normal-restoring" />
        <div v-else-if="!primary" class="p-dropzone" data-testid="normal-empty">
          <v-icon :icon="mdiFilePlusOutline" size="large" aria-hidden="true" />
          <p class="text-body-large" data-testid="tx-input-none">{{ t("tx.input.emptyHint") }}</p>
          <div class="u-row u-center">
            <v-btn color="primary" :prepend-icon="mdiFilePlusOutline" :loading="list.picking" :disabled="list.picking || add.full.value" data-testid="tx-input-pick" @click="add.pick()">{{ t("tx.input.choose") }}</v-btn>
            <v-btn variant="text" :active="typing" :aria-expanded="typing" data-testid="tx-input-path-toggle" @click="openTyping">{{ t("ui3.normal.typePath") }}</v-btn>
          </div>
          <p class="text-body-small" data-testid="tx-drop-hint">{{ t("tx.input.dropHintV1") }}</p>
        </div>
        <template v-else>
          <div class="p-filebox" data-testid="tx-input-primary">
            <v-icon :icon="mdiFileMusicOutline" aria-hidden="true" />
            <div class="p-filebox__text">
              <div class="u-row u-name">
                <span class="text-body-large font-weight-medium p-ellipsis" :title="name" data-testid="tx-input-name">{{ name }}</span>
                <RowStatusChip v-if="primaryStatus !== 'not_submitted'" :status="primaryStatus" testid="tx-input-status" />
                <v-chip v-if="missing" color="error" variant="outlined" size="small" data-testid="tx-input-missing">{{ t(primary.availability === "missing" ? "eb.row.missing" : "eb.row.notFile") }}</v-chip>
              </div>
              <div class="text-body-small p-ellipsis u-muted" :title="primary.inputPath" data-testid="tx-input-current">{{ primary.inputPath }}</div>
            </div>
          </div>
          <v-select
            v-if="rows.length > 1"
            :label="t('tx.input.current')"
            :items="choices"
            item-props
            density="compact"
            hide-details
            :model-value="primary.clientFileId"
            data-testid="tx-input-choose"
            @update:model-value="(v: string) => core.inputs.setPrimary(v)"
          />
          <div class="u-row">
            <v-btn variant="outlined" :prepend-icon="mdiFileReplaceOutline" :loading="list.picking" :disabled="list.picking || add.full.value" data-testid="tx-input-pick" @click="add.pick()">{{ t("tx.input.chooseOther") }}</v-btn>
            <v-btn variant="text" :active="typing" :aria-expanded="typing" data-testid="tx-input-path-toggle" @click="openTyping">{{ t("ui3.normal.typePath") }}</v-btn>
            <v-btn variant="text" :disabled="isLocked(primaryStatus)" data-testid="tx-input-clear" @click="core.inputs.remove([primary.clientFileId])">{{ t("tx.input.clearOne") }}</v-btn>
          </div>
        </template>
        <!-- A typed absolute path: the secondary way, on request (or by itself when the OS dialog is unavailable). -->
        <div v-if="typing" class="u-file-path">
          <v-text-field
            ref="pathField"
            :label="t('tx.input.pathLabel')"
            :model-value="list.typed"
            :maxlength="MAX_JOB_PATH_LENGTH + 1"
            :error-messages="add.typedProblem.value"
            density="compact"
            hide-details="auto"
            autocomplete="off"
            spellcheck="false"
            data-testid="tx-input-path"
            @update:model-value="add.setTyped"
            @keydown.enter="add.addTyped"
          />
          <v-btn variant="tonal" :disabled="!add.canAddTyped.value" data-testid="tx-input-add-typed" @click="add.addTyped()">{{ t("tx.input.add") }}</v-btn>
        </div>
        <p v-if="list.picking" role="status" class="text-body-medium">{{ t("tx.input.picking") }}</p>
        <p v-if="add.full.value" class="text-body-small" data-testid="tx-input-limit">{{ t("tx.input.limit", { max: MAX_INPUTS }) }}</p>
        <v-alert v-if="add.notice.value" :type="add.notice.value.type" role="status" data-testid="tx-list-notice">{{ add.notice.value.text }}</v-alert>
        <v-alert v-if="add.pickError.value" type="info" role="status" data-testid="tx-input-pick-error">{{ add.pickError.value }}</v-alert>
        <p v-if="batchCounts" class="text-body-medium" role="status" data-testid="tx-input-batch">{{ t("tx.input.batchRunning", { accepted: batchCounts.accepted, total: batchRun!.items.length }) }}</p>
      </section>
      <V1RowOutput v-if="primary" :ids="[primary.clientFileId]" />
    </div>
  </v-card>
</template>

<style scoped>
/* The typed path and its "Add" button on one line (they wrap only when the card is very narrow). */
.u-file-path {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 8px;
}
.u-file-path > .v-btn {
  margin-top: 2px;
}
/* Wide card: the file on the left, its output folder on the right; one column when narrow. */
.u-filecard {
  container-type: inline-size;
}
.u-filegrid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px 24px;
}
@container (min-width: 760px) {
  .u-filegrid {
    grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
    align-items: start;
  }
}
.u-center {
  justify-content: center;
}
.u-name {
  flex-wrap: nowrap;
  min-width: 0;
}
.u-muted {
  opacity: 0.75;
}
</style>
