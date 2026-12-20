<script setup lang="ts">
import { mdiInformationOutline, mdiMagnify, mdiRefresh } from "@mdi/js";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import type { JobV1 } from "../../api/v1Resources";
import { fileName } from "../../api/legacyJobs";
import ErrorAlert from "../../components/ErrorAlert.vue";
import JobStateChip from "../../components/job/JobStateChip.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useCodeText } from "../../composables/v1";
import type { LogicalJob } from "../../domain/v1/logicalJobs";
import type { MessageKey } from "../../i18n";
import ResultDetail from "./ResultDetail.vue";

/**
 * Results & history (bundle D3, Expert), laid out as the Design Freeze prototype
 * (`sections/ResultsSection.vue`, #96): two views over the same finished logical jobs, independent of
 * the queue. Results = succeeded rows; History = every finished row (filter, sort, hidden rows).
 * Hiding never deletes; history deletion goes through the guarded C2c dialog; files are never deleted.
 */
const { v1, inputs } = useCore();
const { board, job, deletion, queueGate } = v1!;
const state = useStore(board.store);
const inputState = useStore(inputs.store);
const gate = useStore(queueGate.store);
const deletionState = useStore(deletion.store);
const { t, status, reason } = useCodeText();

let release: (() => void) | undefined;
onMounted(() => { release = board.retainWatch(); });
onUnmounted(() => {
  release?.();
  closeUnsentPlan();
});

const tab = ref<"results" | "history">("results");
const selected = ref<string | null>(null);
const filter = ref("all");
const sort = ref<"newest" | "oldest">("newest");
const query = ref("");
/** The Results view has its own search (the History search keeps its text across tab changes). */
const resultsQuery = ref("");
const composing = ref(false);
const reload = ref<{ $el: HTMLElement } | null>(null);
const refreshing = ref(false);
const filters = computed(() => ["all", "succeeded", "failed", "cancelled", "interrupted"].map(value => ({
  value, title: value === "all" ? t("results.all") : status(value),
})));
const sorts = computed(() => (["newest", "oldest"] as const).map(value => ({
  value, title: t(`results.${value}`),
})));
const names = computed(() => new Map(inputState.value.rows.map(row => [job.fileIdFor(row.clientFileId), fileName(row.inputPath)])));
const basename = (item: JobV1) => names.value.get(item.clientFileId) ?? null;
const label = (item: JobV1) => basename(item) ?? t("results.unknownFile");

const hidden = computed(() => tab.value === "history" && state.value.showHidden && state.value.visibilitySupported);
const source = computed(() => tab.value === "results"
  ? state.value.history.filter(group => group.open.length === 0 && group.latest.status === "succeeded")
  : hidden.value ? state.value.hidden : state.value.history);
const matches = (group: LogicalJob, needle: string) => !needle || group.rootId.toLowerCase().includes(needle) || group.attempts.some(attempt =>
  attempt.id.toLowerCase().includes(needle) || basename(attempt)?.toLowerCase().includes(needle) === true);
const rows = computed(() => {
  const needle = (tab.value === "results" ? resultsQuery.value : query.value).trim().toLowerCase();
  const items = source.value.filter(group => (tab.value === "results" || filter.value === "all" || group.latest.status === filter.value) && matches(group, needle));
  return [...items].sort((a, b) => {
    const delta = Date.parse(b.latest.createdAt) - Date.parse(a.latest.createdAt);
    return tab.value === "history" && sort.value === "oldest" ? -delta : delta;
  });
});
const loading = computed(() => refreshing.value || state.value.phase === "idle" || state.value.phase === "pending");
const detail = computed(() => state.value.phase === "done" && !loading.value
  ? rows.value.find(group => group.rootId === selected.value) ?? null : null);
const busy = computed(() => gate.value.owner !== null || deletionState.value.phase !== "idle");
const listId = computed(() => tab.value === "results" ? "results-table-results" : hidden.value ? "v1-board-hidden" : "v1-board-history");

function closeUnsentPlan(): void {
  if (["planning", "planned", "plan_error"].includes(deletion.store.get().phase)) deletion.close();
}

watch([tab, hidden], () => { selected.value = null; composing.value = false; closeUnsentPlan(); });
watch([rows, () => state.value.phase], async ([items, phase]) => {
  if (selected.value === null || (phase !== "error" && items.some(row => row.rootId === selected.value))) return;
  const restoreFocus = document.activeElement?.closest("[data-testid='results-detail'], [data-testid='results-table']");
  selected.value = null;
  closeUnsentPlan();
  if (restoreFocus) {
    await nextTick();
    reload.value?.$el.focus();
  }
});

async function read(showHidden?: boolean): Promise<void> {
  if (refreshing.value) return;
  refreshing.value = true;
  try {
    if (showHidden === undefined) await board.refresh();
    else await board.setShowHidden(showHidden);
  } finally {
    refreshing.value = false;
  }
}
</script>

<template>
  <section class="u-page p-page-wide u-stack results-page" aria-labelledby="results-heading" data-testid="section-results" :data-tab="tab" :data-phase="state.phase">
    <h1 id="results-heading" class="u-heading">{{ t("section.results") }}</h1>
    <v-btn-toggle v-model="tab" mandatory divided variant="outlined" color="primary" class="align-self-start" :aria-label="t('results.tabs')" data-testid="results-tabs">
      <v-btn value="results" :aria-pressed="tab === 'results'" data-testid="results-tab-results">{{ t("results.tab.results") }}</v-btn>
      <v-btn value="history" :aria-pressed="tab === 'history'" data-testid="results-tab-history">{{ t("results.tab.history") }}</v-btn>
    </v-btn-toggle>
    <div class="p-filterbar">
      <template v-if="tab === 'history'">
        <v-text-field
          :model-value="query" :label="t('results.search')" :prepend-inner-icon="mdiMagnify"
          hide-details clearable class="p-filterbar__search" data-testid="history-search"
          @update:model-value="value => { if (!composing) query = value ?? ''; }"
          @compositionstart="composing = true"
          @compositionend="(event: CompositionEvent) => { composing = false; query = (event.target as HTMLInputElement).value; }"
        />
        <v-select v-model="filter" :items="filters" :label="t('results.status')" hide-details class="p-filterbar__select" data-testid="history-filter" />
        <v-select v-model="sort" :items="sorts" :label="t('results.sort')" hide-details class="p-filterbar__select" data-testid="history-sort" />
        <v-switch
          v-if="state.visibilitySupported" :model-value="hidden" :label="t('results.hiddenOnly')"
          color="primary" hide-details :disabled="refreshing" class="flex-grow-0" data-testid="v1-board-show-hidden"
          @update:model-value="value => read(value === true)"
        />
      </template>
      <v-text-field
        v-else
        :model-value="resultsQuery" :label="t('results.search')" :prepend-inner-icon="mdiMagnify"
        hide-details clearable class="p-filterbar__search" data-testid="results-search"
        @update:model-value="value => { if (!composing) resultsQuery = value ?? ''; }"
        @compositionstart="composing = true"
        @compositionend="(event: CompositionEvent) => { composing = false; resultsQuery = (event.target as HTMLInputElement).value; }"
      />
      <v-spacer />
      <v-btn ref="reload" variant="text" :prepend-icon="mdiRefresh" :loading="refreshing" data-testid="v1-board-refresh" @click="read()">{{ t("v1.board.refresh") }}</v-btn>
    </div>

    <div
      v-if="state.action && (state.action.phase === 'pending' || state.action.phase === 'done')" class="p-feedback u-action-line" role="status"
      data-testid="v1-board-action" :data-kind="state.action.kind" :data-action-phase="state.action.phase"
    >
      <v-icon :icon="mdiInformationOutline" size="small" aria-hidden="true" />
      <span>{{ t(`v1.board.action.${state.action.phase}` as MessageKey) }}</span>
      <v-btn v-if="state.action.phase === 'done'" variant="text" color="primary" density="compact" data-testid="v1-board-action-close" @click="board.dismissAction()">{{ t("v1.board.action.close") }}</v-btn>
    </div>
    <v-alert
      v-else-if="state.action" type="warning" variant="outlined" role="status"
      data-testid="v1-board-action" :data-kind="state.action.kind" :data-action-phase="state.action.phase"
    >
      {{ t(`v1.board.action.${state.action.phase}` as MessageKey) }}
      <span v-if="state.action.error?.code">({{ reason(state.action.error.code) }} <code>{{ state.action.error.code }}</code>)</span>
      <div class="u-row">
        <v-btn v-if="state.action.phase === 'unknown'" class="ml-n2" variant="text" color="primary" data-testid="v1-board-recheck" @click="board.recheck()">{{ t("v1.unknown.recheck") }}</v-btn>
        <v-btn v-else class="ml-n2" variant="text" data-testid="v1-board-action-close" @click="board.dismissAction()">{{ t("v1.board.action.close") }}</v-btn>
      </div>
    </v-alert>

    <div v-if="loading" role="status" aria-live="polite">
      <v-skeleton-loader type="list-item-two-line@3" />
      <span class="text-body-medium">{{ t("results.loading") }}</span>
    </div>
    <ErrorAlert v-else-if="state.error" :error="state.error" testid="v1-board-error" :data-error-kind="state.error.kind" @retry="read()" />
    <div v-else class="results-columns">
      <v-card :data-testid="listId">
        <v-table density="compact" class="p-table results-table" data-testid="results-table">
          <thead>
            <tr>
              <th scope="col">{{ t("results.col.name") }}</th>
              <th v-if="tab === 'history'" scope="col" class="p-col-state">{{ t("results.status") }}</th>
              <th v-else scope="col" class="u-col-files">{{ t("results.col.files") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="rows.length === 0">
              <td colspan="2" class="text-body-medium" role="status" data-testid="results-empty">{{ t(source.length ? "results.noMatch" : hidden ? "v1.board.emptyHidden" : tab === "history" ? "v1.board.emptyHistory" : "results.empty") }}</td>
            </tr>
            <tr
              v-for="group in rows" :key="group.rootId" :class="{ 'p-row--selected': selected === group.rootId }"
              data-testid="v1-board-row" :data-root="group.rootId" :data-job="group.latest.id" :data-status="group.latest.status" :data-attempts="group.attempts.length"
              @click="selected = group.rootId"
            >
              <td>
                <!-- A native button: keyboard selection (Enter/Space) and an explicit pressed state. -->
                <button type="button" class="results-select" :aria-pressed="selected === group.rootId" data-testid="results-select" @click.stop="selected = group.rootId">
                  <span class="p-ellipsis p-line" :title="label(group.latest)" data-testid="v1-board-row-title">{{ label(group.latest) }}</span>
                  <span class="p-ellipsis p-line text-body-medium" :title="group.latest.id">{{ group.latest.id }} · {{ group.latest.spec.modelId }}</span>
                </button>
              </td>
              <td v-if="tab === 'history'"><JobStateChip :status="group.latest.status" :label="status(group.latest.status)" /></td>
              <td v-else class="text-body-medium">{{ group.latest.artifactCount ?? "—" }}</td>
            </tr>
          </tbody>
        </v-table>
      </v-card>
      <ResultDetail v-if="detail" :group="detail" :label="label(detail.latest)" :history="tab === 'history'" :hidden="hidden" :busy="busy" />
      <p v-else-if="rows.length" class="p-feedback" data-testid="result-select-hint">
        <v-icon :icon="mdiInformationOutline" size="small" aria-hidden="true" /><span>{{ t("results.select") }}</span>
      </p>
    </div>
  </section>
</template>

<style scoped>
.results-page { container-type: inline-size; }
/* Side by side down to a narrow page (the D3A layout contract), stacked below 630 px of content. */
.results-columns { display: grid; align-items: start; gap: var(--u-gap, 16px); grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
@container (max-width: 630px) { .results-columns { grid-template-columns: minmax(0, 1fr); } }
.u-action-line { align-items: center; }
.results-table th.u-col-files { width: 72px; }
.results-table tbody tr:hover { background: rgba(var(--v-theme-on-surface), 0.04); }
.results-table td { padding-block: 4px; }
.results-select {
  display: block;
  width: 100%;
  min-width: 0;
  padding: 4px 0;
  text-align: start;
  color: inherit;
  font: inherit;
  background: none;
  border: 0;
  cursor: pointer;
}
.results-select:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 2px;
  border-radius: 2px;
}
</style>
