<script setup lang="ts">
import { mdiArrowRight, mdiInformationOutline, mdiRefresh } from "@mdi/js";
import { computed, onActivated, onDeactivated, onMounted, onUnmounted } from "vue";
import { fileName } from "../../api/legacyJobs";
import ErrorAlert from "../../components/ErrorAlert.vue";
import JobStateChip from "../../components/job/JobStateChip.vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useCodeText } from "../../composables/v1";
import type { LogicalJob } from "../../domain/v1/logicalJobs";
import type { MessageKey } from "../../i18n";

/** Compact queue summary for Expert transcription. */
const core = useCore();
const board = core.v1!.board;
const job = core.v1!.job;
const s = useStore(board.store);
const inputs = useStore(core.inputs.store);
const summary = computed(() => s.value.queue.slice(0, 5));
const { t, status, reason } = useCodeText();

// Share the board timer with the queue and results pages.
let release: (() => void) | null = null;
function retain() {
  release ??= board.retainWatch();
}
function stop() {
  release?.();
  release = null;
}
onMounted(retain);
onActivated(retain);
onDeactivated(stop);
onUnmounted(stop);

// File names are known only for rows of this page (the API carries no path).
const names = computed(() => new Map(inputs.value.rows.map((row) => [job.fileIdFor(row.clientFileId), fileName(row.inputPath) ?? "?"])));
const label = (g: LogicalJob) => names.value.get(g.latest.clientFileId) ?? t("v1.board.unknownFile");
// The job a row shows: for an unfinished row the unfinished job B7 runs first, never just "the newest".
const shown = (g: LogicalJob) => {
  void s.value;
  return board.current(g);
};
/** B7's own place for the shown job; without one the row claims no place in the order. */
function place(g: LogicalJob): string {
  const p = board.placeOf(shown(g).id);
  if (p === null) return t("v1.board.place.unknown");
  if (p.active) return t("v1.board.place.active");
  const base = p.position === null ? t("v1.board.place.unknown") : t("v1.board.place.waiting", { position: p.position });
  return p.held ? `${base} · ${t("v1.board.place.held")}` : base;
}
</script>

<template>
  <!-- #96: the prototype's short queue (expert/QueuePane.vue, `.p-mini`) on the real board. -->
  <section class="u-stack" aria-labelledby="v1-board-heading" data-testid="v1-board" :data-phase="s.phase">
    <div class="u-row">
      <h3 id="v1-board-heading" class="text-body-large font-weight-medium">{{ t("v1.board.title") }}</h3>
      <span v-if="s.phase === 'done'" class="text-body-medium">{{ t("ui3.queue.count", { count: s.queue.length }) }}</span>
      <v-spacer />
      <v-btn variant="text" :icon="mdiRefresh" :loading="s.phase === 'pending'" :aria-label="t('v1.board.refresh')" :title="t('v1.board.refresh')" data-testid="v1-board-refresh" @click="board.refresh()" />
    </div>
    <ErrorAlert v-if="s.phase === 'error' && s.error" :error="s.error" testid="v1-board-error" @retry="board.refresh()" />

    <div
      v-if="s.action && (s.action.phase === 'pending' || s.action.phase === 'done')" class="p-feedback" role="status"
      data-testid="v1-board-action" :data-kind="s.action.kind" :data-action-phase="s.action.phase"
    >
      <v-icon :icon="mdiInformationOutline" size="small" aria-hidden="true" />
      <span>{{ t(`v1.board.action.${s.action.phase}` as MessageKey) }}</span>
      <v-btn v-if="s.action.phase === 'done'" variant="text" color="primary" density="compact" data-testid="v1-board-action-close" @click="board.dismissAction()">{{ t("v1.board.action.close") }}</v-btn>
    </div>
    <v-alert v-else-if="s.action" type="warning" variant="outlined" role="status" data-testid="v1-board-action" :data-kind="s.action.kind" :data-action-phase="s.action.phase">
      {{ t(`v1.board.action.${s.action.phase}` as MessageKey) }}
      <span v-if="s.action.error?.code" class="text-body-small"> ({{ reason(s.action.error.code) }} <code>{{ s.action.error.code }}</code>)</span>
      <div>
        <v-btn v-if="s.action.phase === 'unknown'" class="ml-n2" variant="text" color="primary" data-testid="v1-board-recheck" @click="board.recheck()">{{ t("v1.unknown.recheck") }}</v-btn>
        <v-btn v-else class="ml-n2" variant="text" data-testid="v1-board-action-close" @click="board.dismissAction()">{{ t("v1.board.action.close") }}</v-btn>
      </div>
    </v-alert>

    <div data-testid="v1-board-queue" :data-count="s.queue.length">
      <p v-if="s.phase === 'idle' || s.phase === 'pending'" role="status" class="text-body-medium">{{ t("queue.loading") }}</p>
      <p v-if="s.phase === 'done' && s.queue.length === 0" class="text-body-medium">{{ t("v1.board.emptyQueue") }}</p>
      <ul v-if="s.queue.length > 0" class="p-mini">
        <li
          v-for="g in summary"
          :key="g.rootId"
          data-testid="v1-board-row"
          :data-root="g.rootId"
          :data-job="shown(g).id"
          :data-status="shown(g).status"
          :data-attempts="g.attempts.length"
          :data-open="g.open.length"
        >
          <span class="p-mini__name" data-testid="v1-board-row-title">
            <span class="p-ellipsis p-line" :title="label(g)">{{ label(g) }}</span>
            <span class="p-ellipsis p-line text-body-medium" :title="shown(g).id">{{ shown(g).id }} · {{ shown(g).spec.modelId }}</span>
          </span>
          <JobStateChip :status="shown(g).status" :label="status(shown(g).status)" />
          <span aria-hidden="true"></span>
          <div class="p-mini__sub">
            <span data-testid="v1-board-row-place">{{ place(g) }}</span>
            <span v-if="g.attempts.length > 1"> · {{ t("queue.attempts", { count: g.attempts.length }) }}</span>
            <div v-if="shown(g).errorCode" class="text-error" data-testid="v1-board-row-error">{{ reason(shown(g).errorCode!) }}</div>
            <div v-if="shown(g).blockReason" data-testid="v1-board-row-block">{{ reason(shown(g).blockReason!) }}</div>
            <!-- A branched chain: every unfinished internal job is listed (it is cancelled by its own id on the queue page). -->
            <div v-if="g.open.length > 1" class="text-warning" data-testid="v1-board-row-branches">
              {{ t("v1.board.branches", { count: g.open.length }) }}
              <ul class="p-bullets">
                <li v-for="branch in g.open" :key="branch.id" class="p-break" data-testid="v1-board-branch" :data-job="branch.id" :data-status="branch.status">
                  {{ status(branch.status) }} · {{ branch.id }}
                </li>
              </ul>
            </div>
            <div v-else-if="g.branched" data-testid="v1-board-row-branched">{{ t("v1.board.branched") }}</div>
            <div v-if="g.rerunOfRootId" class="p-break">{{ t("v1.board.rerunOf", { id: g.rerunOfRootId }) }}</div>
            <div v-if="g.incomplete" data-testid="v1-board-row-incomplete">{{ t("v1.board.incomplete") }}</div>
          </div>
        </li>
      </ul>
    </div>
    <div class="p-links">
      <v-btn variant="text" color="primary" :append-icon="mdiArrowRight" data-testid="v1-board-open-queue" @click="core.shell.navigate('queue')">
        {{ summary.length < s.queue.length ? t("v1.board.openMore", { count: s.queue.length - summary.length }) : t("section.queue") }}
      </v-btn>
      <v-btn variant="text" color="primary" :append-icon="mdiArrowRight" data-testid="v1-board-open-results" @click="core.shell.navigate('results')">{{ t("results.open") }}</v-btn>
    </div>
  </section>
</template>
