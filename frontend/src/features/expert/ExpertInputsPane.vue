<script setup lang="ts">
import {
  mdiAlertCircleOutline, mdiAlertOutline, mdiCheckCircleOutline, mdiCircleOutline, mdiClockOutline, mdiDeleteOutline,
  mdiFilePlusOutline, mdiHelpCircleOutline, mdiProgressUpload, mdiSelectAll, mdiSelectRemove,
} from "@mdi/js";
import { computed, nextTick, ref } from "vue";
import { fileName } from "../../api/legacyJobs";
import { useI18n } from "../../composables/core";
import { useTranscription } from "../../composables/transcription";
import { type InputRow, isLocked, OVERRIDE_FIELDS, type RowStatus } from "../../domain/inputCollection";
import { MAX_JOB_PATH_LENGTH } from "../../domain/paths";
import type { MessageKey } from "../../i18n";
import { useInputAdd } from "../workspace/useInputAdd";
import PaneHeading from "./PaneHeading.vue";

/**
 * Expert ① (prototype `expert/InputsPane.vue` + `components/InputTable.vue`): add files and choose
 * which ones ② and ③ act on. Explorer-like rows: click = select only this row, Ctrl/⌘+click or the
 * checkbox = add/remove, arrow keys, Home and End move, Space toggles, Enter selects only this row.
 * "Remove" only takes rows off this list (display) — no server job is cancelled and no output or
 * history is deleted; rows that are queued, being sent, accepted or unknown cannot be removed.
 */
// The v1 start path checks each file (B5/B7); the legacy per-row evaluation is not shown here.
const { core, list, statusOf } = useTranscription();
const add = useInputAdd();
const { t } = useI18n();

const rows = computed(() => list.value.rows);
const selectedCount = computed(() => rows.value.filter((r) => r.selected).length);
const removable = computed(() => rows.value.filter((r) => r.selected && !isLocked(statusOf(r.clientFileId))).length);
const queuedSelected = computed(() => rows.value.filter((r) => r.selected && statusOf(r.clientFileId) === "queued").length);
const rejectedSelected = computed(() => rows.value.filter((r) => r.selected && statusOf(r.clientFileId) === "rejected"));
const confirming = ref(false);

const nameOf = (row: InputRow) => fileName(row.inputPath) ?? "?";
function formatOf(row: InputRow): string {
  const m = /\.([A-Za-z0-9]{1,8})$/.exec(nameOf(row));
  return m ? m[1]!.toUpperCase() : "—";
}
/** Items this row sets itself (fields, further leaves, glossary, its own output folder). */
function overrideCount(row: InputRow): number {
  const o = row.overrides;
  return OVERRIDE_FIELDS.filter((f) => o[f] !== undefined).length + Object.keys(o.leaves ?? {}).length + (o.glossary ? 1 : 0) + (row.output.kind === "custom" ? 1 : 0);
}
const ICONS: Record<RowStatus, { icon: string; tone: string }> = {
  not_submitted: { icon: mdiCircleOutline, tone: "" },
  queued: { icon: mdiClockOutline, tone: "info" },
  pending: { icon: mdiProgressUpload, tone: "info" },
  accepted: { icon: mdiCheckCircleOutline, tone: "primary" },
  rejected: { icon: mdiAlertCircleOutline, tone: "error" },
  unknown: { icon: mdiHelpCircleOutline, tone: "warning" },
};
function state(row: InputRow): { icon: string; tone: string; text: string; status: RowStatus } {
  const status = statusOf(row.clientFileId);
  if (status === "not_submitted" && (row.availability === "missing" || row.availability === "not_file")) {
    return { icon: mdiAlertOutline, tone: "error", text: t(row.availability === "missing" ? "eb.row.missing" : "eb.row.notFile"), status };
  }
  return { ...ICONS[status], text: t(`tx.row.status.${status}` as MessageKey), status };
}
function rowTitle(row: InputRow): string {
  const job = core.inputs.recordOf(row)?.jobId;
  return job ? `${row.inputPath}\n${t("tx.job.id", { id: job })}` : row.inputPath;
}

// ---- explorer selection (keyboard: one tab stop, grid pattern)
const rowEls = ref<HTMLElement[]>([]);
const cursor = ref(0);
function selectOnly(row: InputRow) {
  core.inputs.clearSelection();
  core.inputs.toggle(row.clientFileId, true);
  core.inputs.setPrimary(row.clientFileId);
}
function toggle(row: InputRow) {
  core.inputs.toggle(row.clientFileId, !row.selected);
}
async function focusRow(index: number) {
  cursor.value = Math.max(0, Math.min(index, rows.value.length - 1));
  await nextTick();
  rowEls.value[cursor.value]?.focus();
}
function onKey(e: KeyboardEvent, index: number, row: InputRow) {
  if (e.isComposing) return;
  if (e.key === "ArrowDown") void focusRow(index + 1);
  else if (e.key === "ArrowUp") void focusRow(index - 1);
  else if (e.key === "Home") void focusRow(0);
  else if (e.key === "End") void focusRow(rows.value.length - 1);
  else if (e.key === " ") toggle(row);
  else if (e.key === "Enter") selectOnly(row);
  else return;
  e.preventDefault();
}
function onClick(e: MouseEvent, index: number, row: InputRow) {
  cursor.value = index;
  if (e.ctrlKey || e.metaKey) toggle(row);
  else selectOnly(row);
}
function removeSelected() {
  core.inputs.removeSelected();
  confirming.value = false;
}
function resetRefused() {
  for (const row of rejectedSelected.value) core.inputs.resetRefusal(row.clientFileId);
}
</script>

<template>
  <div class="p-pane__body" data-testid="tx-list" @dragover="add.refuseBrowserDrop" @drop="add.refuseBrowserDrop">
    <PaneHeading id="pane-inputs-heading" :step="1" :title="t('expert.paneInputs')" :meta="t('ui3.inspector.selectedShort', { count: selectedCount })" />
    <div class="p-add" role="group" :aria-label="t('tx.input.addGroup')">
      <v-btn color="primary" variant="tonal" :prepend-icon="mdiFilePlusOutline" class="p-add__btn" :loading="list.picking" :disabled="list.picking || add.full.value" data-testid="tx-input-pick" @click="add.pick()">{{ t("tx.input.addFile") }}</v-btn>
    </div>
    <div class="u-pane-path">
      <v-text-field
        :label="t('tx.input.pathLabel')"
        :model-value="list.typed"
        :maxlength="MAX_JOB_PATH_LENGTH + 1"
        :error-messages="add.typedProblem.value"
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
    <p v-if="add.full.value" class="text-body-small" data-testid="tx-input-limit">{{ t("tx.input.limit", { max: add.max }) }}</p>
    <v-alert v-if="add.notice.value" :type="add.notice.value.type" role="status" data-testid="tx-list-notice">{{ add.notice.value.text }}</v-alert>
    <v-alert v-if="add.pickError.value" type="info" role="status" data-testid="tx-input-pick-error">{{ add.pickError.value }}</v-alert>

    <div class="p-selbar">
      <span class="text-body-medium" data-testid="tx-list-count">{{ t("tx.list.total", { count: rows.length }) }}</span>
      <v-spacer />
      <v-btn variant="text" :icon="mdiSelectAll" :disabled="rows.length === 0" :aria-label="t('tx.list.selectAll')" :title="t('tx.list.selectAll')" data-testid="tx-list-select-all" @click="core.inputs.selectAll()" />
      <v-btn variant="text" :icon="mdiSelectRemove" :disabled="selectedCount === 0" :aria-label="t('tx.list.selectNone')" :title="t('tx.list.selectNone')" data-testid="tx-list-select-none" @click="core.inputs.clearSelection()" />
      <v-btn variant="text" :icon="mdiDeleteOutline" :disabled="removable === 0" :aria-label="t('tx.list.remove', { count: removable })" :title="t('tx.list.remove', { count: removable })" data-testid="tx-list-remove" @click="confirming = true" />
    </div>
    <p v-if="queuedSelected > 0" class="text-body-small" role="status" data-testid="tx-list-queued-note">{{ t("tx.list.queuedNote", { count: queuedSelected }) }}</p>
    <div v-if="rejectedSelected.length > 0" class="p-feedback" data-testid="tx-list-rejected">
      <v-icon :icon="mdiAlertCircleOutline" color="error" size="small" aria-hidden="true" />
      <span>{{ t("tx.list.rejectedNote", { count: rejectedSelected.length }) }}</span>
      <v-btn variant="text" color="primary" class="ml-auto" data-testid="tx-list-reset" @click="resetRefused">{{ t("tx.list.resetRefusal") }}</v-btn>
    </div>

    <v-alert v-if="rows.length === 0" type="info" variant="outlined" data-testid="tx-list-empty">{{ t("tx.list.empty") }}</v-alert>
    <div v-else class="p-explorer-wrap">
      <p id="u-inputs-help" class="p-sr-only">{{ t("tx.list.tableHelp") }}</p>
      <table class="p-explorer" role="grid" aria-multiselectable="true" :aria-label="t('tx.list.title')" aria-describedby="u-inputs-help" :aria-rowcount="rows.length + 1" data-testid="tx-list-rows">
        <thead>
          <tr>
            <th class="p-explorer__check" scope="col"><span class="p-sr-only">{{ t("tx.list.colSelect") }}</span></th>
            <th scope="col">{{ t("tx.list.colName") }}</th>
            <th class="p-explorer__fmt" scope="col">{{ t("tx.list.colFormat") }}</th>
            <th class="p-explorer__state" scope="col" :title="t('tx.list.colStatus')"><span class="p-explorer__state-text">{{ t("tx.list.colStatus") }}</span></th>
            <th class="p-explorer__ovr" scope="col" :title="t('tx.list.colOverrideLong')"><span class="p-explorer__state-text">{{ t("tx.list.colOverride") }}</span></th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(row, index) in rows"
            :key="row.clientFileId"
            :ref="(el) => (rowEls[index] = el as HTMLElement)"
            :tabindex="index === Math.min(cursor, rows.length - 1) ? 0 : -1"
            :aria-selected="row.selected"
            :class="{ 'p-explorer__row--selected': row.selected, 'u-row--primary': row.clientFileId === list.primaryId }"
            data-testid="tx-list-row"
            :data-name="nameOf(row)"
            :data-status="state(row).status"
            @click="(e: MouseEvent) => onClick(e, index, row)"
            @keydown="(e: KeyboardEvent) => onKey(e, index, row)"
            @focus="cursor = index"
          >
            <td class="p-explorer__check">
              <v-checkbox-btn
                :model-value="row.selected"
                tabindex="-1"
                color="primary"
                :aria-label="t('tx.list.selectRow', { name: nameOf(row) })"
                data-testid="tx-list-check"
                @click.stop
                @update:model-value="(on: boolean | null) => core.inputs.toggle(row.clientFileId, on === true)"
              />
            </td>
            <td class="p-explorer__name"><span class="p-ellipsis" :title="rowTitle(row)">{{ nameOf(row) }}</span></td>
            <td class="p-explorer__fmt">{{ formatOf(row) }}</td>
            <td class="p-explorer__state" :class="state(row).tone ? `text-${state(row).tone}` : ''" :title="state(row).text" data-testid="tx-list-state">
              <v-icon :icon="state(row).icon" size="small" aria-hidden="true" />
              <span class="p-ellipsis p-explorer__state-text">{{ state(row).text }}</span>
            </td>
            <td class="p-explorer__ovr">
              <span v-if="overrideCount(row) > 0" class="p-ovr" :title="t('tx.list.overrides', { count: overrideCount(row) })" data-testid="tx-list-overridden">{{ overrideCount(row) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <v-dialog v-model="confirming" max-width="440" data-testid="tx-list-remove-dialog">
      <v-card variant="elevated" :title="t('tx.list.removeTitle')" data-testid="tx-list-remove-confirm">
        <v-card-text>{{ t("tx.list.removeConfirm", { count: removable }) }}</v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" data-testid="tx-list-remove-no" @click="confirming = false">{{ t("common.cancel") }}</v-btn>
          <v-btn color="error" variant="tonal" data-testid="tx-list-remove-yes" @click="removeSelected">{{ t("tx.list.removeYes") }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.u-pane-path {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 6px;
}
.u-pane-path > .v-btn {
  margin-top: 2px;
}
/* The row Normal shows (the list's primary row): a bold name, separate from the selection. */
.u-row--primary .p-explorer__name {
  font-weight: 600;
}
.p-explorer__name {
  cursor: default;
}
</style>
