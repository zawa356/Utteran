<script setup lang="ts">
import { mdiAlertOutline, mdiInformationOutline, mdiMagnify, mdiPause, mdiPlay, mdiRefresh } from "@mdi/js";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { fileName } from "../../api/legacyJobs";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useCodeText } from "../../composables/v1";
import type { MessageKey } from "../../i18n";
import QueueDetail from "./QueueDetail.vue";
import { buildQueueRows, QUEUE_FILTERS, QUEUE_SORTS, type QueueFilter, type QueueSort, reconcileSelection, viewRows } from "./queueRows";
import QueueTable from "./QueueTable.vue";

/**
 * Bundle D2-A (`--next-ui-v1`, Expert): the queue page, laid out as the Design Freeze prototype
 * (`sections/QueueSection.vue`, #96). It reads the one board controller
 * (`core.v1.board`; no other client, list or cache) and shows its queue as a table plus the
 * selected logical job's detail. Search, filter and sort are display-only and local; they never
 * change B7's order and never send anything. Operations use the shared board and app mutation gate.
 */
const core = useCore();
const board = core.v1!.board;
const job = core.v1!.job;
const s = useStore(board.store);
const inputs = useStore(core.inputs.store);
const gate = useStore(core.v1!.queueGate.store);
const busy = computed(() => { void gate.value; return board.actionOpen(); });
const dispatchReason = computed(() => { void [s.value, gate.value]; return board.queueReason(); });
const { t, reason } = useCodeText();

// One lease on the board's polling while this page is shown (Expert ③ holds its own; one timer).
let release: (() => void) | null = null;
onMounted(() => (release = board.retainWatch()));
onUnmounted(() => release?.());

// Basenames known in this session only (the API carries no path; nothing is asked of the server).
const names = computed(() => new Map(inputs.value.rows.map((row) => [job.fileIdFor(row.clientFileId), fileName(row.inputPath)])));
const all = computed(() => {
  void s.value;
  return buildQueueRows(
    s.value.queue,
    (group) => board.current(group),
    (jobId) => board.placeOf(jobId),
    (clientFileId) => names.value.get(clientFileId) ?? null,
  );
});

// Display state of this page only (not persisted, not shared).
const draft = ref("");
const query = ref("");
const composing = ref(false);
const filter = ref<QueueFilter>("all");
const sort = ref<QueueSort>("queue");
function onSearch(value: string | null): void {
  draft.value = value ?? "";
  // While an IME composes, nothing is applied (the text is not final yet).
  if (!composing.value) query.value = draft.value;
}
function onCompositionEnd(): void {
  composing.value = false;
  query.value = draft.value;
}
const filters = computed(() => QUEUE_FILTERS.map((value) => ({ value, title: t(`queue.filter.${value}`) })));
const sorts = computed(() => QUEUE_SORTS.map((value) => ({ value, title: t(`queue.sort.${value}`) })));
const shown = computed(() => viewRows(all.value, { query: query.value, filter: filter.value, sort: sort.value }));

// Selection by logical job (root id). The detail always shows the row object of the latest read.
const selected = ref<string | null>(null);
const lost = ref(false);
watch(
  () => [s.value.phase, all.value] as const,
  ([phase, rows]) => {
    const next = reconcileSelection(selected.value, phase, rows);
    if (next.lost) lost.value = true;
    selected.value = next.selected;
  },
);
function select(rootId: string): void {
  selected.value = rootId;
  lost.value = false;
}
// Nothing from an earlier answer is shown while the board is not in a completed read.
const detailRow = computed(() => (s.value.phase === "done" ? (all.value.find((row) => row.rootId === selected.value) ?? null) : null));
const filteredOut = computed(() => detailRow.value !== null && !shown.value.some((row) => row.rootId === detailRow.value!.rootId));

const loading = computed(() => s.value.phase === "idle" || s.value.phase === "pending");
const detailName = computed(() => detailRow.value?.name ?? null);
const paused = computed(() => s.value.phase === "done" && s.value.queueView?.dispatch === "paused");
const openAction = computed(() => (s.value.action?.phase === "pending" || s.value.action?.phase === "unknown" ? s.value.action.phase : null));
</script>

<template>
  <section class="u-page p-page-wide u-stack" aria-labelledby="queue-heading" data-testid="section-queue" :data-phase="s.phase" :data-count="all.length" :data-shown="shown.length">
    <h1 id="queue-heading" class="u-heading">{{ t("section.queue") }}</h1>

    <!-- Notices only while something needs attention (prototype JobStatusNotice). -->
    <v-alert v-if="openAction" type="warning" variant="outlined" role="status" data-testid="queue-action-open" :data-action-phase="openAction">
      {{ t(openAction === "unknown" ? "queue.action.unknown" : "queue.action.pending") }}
      <div><v-btn class="ml-n2" variant="text" color="primary" data-testid="queue-open-transcribe" @click="core.shell.navigate('transcribe')">{{ t("queue.openTranscribe") }}</v-btn></div>
    </v-alert>
    <div v-if="s.action && (s.action.phase === 'pending' || s.action.phase === 'done')" class="p-feedback" role="status" data-testid="queue-write-state" :data-kind="s.action.kind" :data-action-phase="s.action.phase">
      <v-icon :icon="mdiInformationOutline" size="small" aria-hidden="true" />
      <span>{{ t(`queue.write.${s.action.phase}` as MessageKey) }}</span>
    </div>
    <v-alert v-else-if="s.action" type="warning" variant="outlined" role="status" data-testid="queue-write-state" :data-kind="s.action.kind" :data-action-phase="s.action.phase">
      {{ t(`queue.write.${s.action.phase}` as MessageKey) }}
      <span v-if="s.action.error?.code" class="p-break"> ({{ reason(s.action.error.code) }} <code>{{ s.action.error.code }}</code>)</span>
      <div v-if="s.action.phase === 'unknown'"><v-btn class="ml-n2" variant="text" color="primary" data-testid="queue-recheck" @click="board.recheck()">{{ t("v1.unknown.recheck") }}</v-btn></div>
    </v-alert>
    <v-alert v-if="busy && !openAction" type="warning" variant="outlined" role="status" data-testid="queue-foreign-write">
      {{ t("queue.disabled.busy") }}
      <div><v-btn class="ml-n2" variant="text" color="primary" @click="core.shell.navigate('transcribe')">{{ t("queue.openTranscribe") }}</v-btn></div>
    </v-alert>

    <div class="p-filterbar" role="search">
      <v-text-field
        :model-value="draft"
        :label="t('queue.search')"
        :prepend-inner-icon="mdiMagnify"
        clearable
        hide-details
        class="p-filterbar__search"
        data-testid="queue-search"
        @update:model-value="onSearch"
        @compositionstart="composing = true"
        @compositionend="onCompositionEnd"
      />
      <v-select v-model="filter" :items="filters" :label="t('queue.filterLabel')" hide-details class="p-filterbar__select" data-testid="queue-filter" />
      <v-select v-model="sort" :items="sorts" :label="t('queue.sortLabel')" hide-details class="p-filterbar__select" data-testid="queue-sort" />
      <v-spacer />
      <v-btn
        variant="tonal"
        :prepend-icon="s.queueView?.dispatch === 'paused' ? mdiPlay : mdiPause"
        :disabled="dispatchReason !== null"
        data-testid="queue-dispatch"
        @click="board.setDispatch(s.queueView!.dispatch === 'paused' ? 'running' : 'paused')"
      >
        {{ t(s.queueView?.dispatch === "paused" ? "queue.resume" : "queue.pause") }}
      </v-btn>
      <v-btn variant="text" :prepend-icon="mdiRefresh" :disabled="loading && s.phase === 'pending'" data-testid="queue-reload" @click="board.refresh()">{{ t("queue.reload") }}</v-btn>
    </div>
    <p v-if="dispatchReason && s.phase === 'done'" class="text-body-small" data-testid="queue-dispatch-reason">{{ t(`queue.disabled.${dispatchReason}` as MessageKey) }}</p>
    <div v-if="paused" class="p-feedback" role="status" data-testid="queue-dispatch-paused">
      <v-icon :icon="mdiPause" size="small" color="warning" aria-hidden="true" />
      <span data-testid="queue-pause-semantics">{{ t("queue.pausedLine") }}</span>
    </div>
    <p v-if="s.phase === 'done' && all.length > 0" class="text-body-medium" role="status" data-testid="queue-count">
      {{ t("queue.count", { shown: shown.length, total: all.length }) }}<template v-if="sort !== 'queue'"> · <span data-testid="queue-sort-note">{{ t("queue.sortNote") }}</span></template>
    </p>

    <div v-if="s.phase === 'error' && s.error" data-testid="queue-error" :data-error-kind="s.error.kind" :data-error-code="s.error.code ?? undefined">
      <ErrorAlert :error="s.error" :title="t('queue.errorTitle')" :retry-label="t('queue.reload')" testid="queue-error-alert" @retry="board.refresh()" />
    </div>
    <div v-else-if="loading" role="status" aria-live="polite" data-testid="queue-loading">
      <v-skeleton-loader type="list-item-two-line@3" />
      <span class="text-body-medium">{{ t("queue.loading") }}</span>
    </div>
    <div v-else class="p-two-col">
      <div>
        <p v-if="all.length === 0" class="p-feedback" data-testid="queue-empty">
          <v-icon :icon="mdiInformationOutline" size="small" aria-hidden="true" /><span>{{ t("queue.empty") }}</span>
        </p>
        <p v-else-if="shown.length === 0" class="p-feedback" data-testid="queue-no-match">
          <v-icon :icon="mdiAlertOutline" size="small" aria-hidden="true" /><span>{{ t("queue.noMatch", { count: all.length }) }}</span>
        </p>
        <v-card v-else>
          <QueueTable :rows="shown" :selected="selected" @select="select" />
        </v-card>
      </div>
      <QueueDetail :row="detailRow" :name="detailName" :lost="lost" :filtered="filteredOut" :display="{ query: draft, sort, filter }" />
    </div>
  </section>
</template>
