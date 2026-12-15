<script setup lang="ts">
import { mdiDeleteOutline, mdiEyeOffOutline, mdiEyeOutline, mdiPlaylistPlus, mdiRefresh, mdiReplay } from "@mdi/js";
import JobStateChip from "../../components/job/JobStateChip.vue";
import { useCore } from "../../composables/core";
import { useCodeText } from "../../composables/v1";
import type { JobV1 } from "../../api/v1Resources";
import type { LogicalJob } from "../../domain/v1/logicalJobs";
import { canRerun } from "../../domain/v1/batchJobs";
import V1JobLog from "../transcribe/V1JobLog.vue";
import V1Artifacts from "../transcribe/V1Artifacts.vue";

/**
 * One finished logical job in Results & history (#96 port of the prototype's
 * `sections/ResultDetail.vue`). Actions: retry (B7: same snapshot, a new internal job of the same
 * logical job), run again with the current settings (a NEW logical job), re-export (E-C, no ASR),
 * hide/show (never deletes) and history deletion of one explicitly chosen internal job through the
 * guarded C2c dialog. Output files are never deleted from here (`artifact_deletion_disabled`); there
 * is no built-in viewer and no external launch.
 */
const props = defineProps<{ group: LogicalJob; label: string; history: boolean; hidden: boolean; busy: boolean }>();
const { board, deletion, rerun, reexport } = useCore().v1!;
const { t, status, reason } = useCodeText();

function plan(attempt: JobV1): void {
  if (props.busy || deletion.isOpen() || !board.canDelete(props.group)) return;
  void deletion.plan({ rootId: props.group.rootId, jobId: attempt.id, revision: attempt.revision, mode: "history" });
}
</script>

<template>
  <v-card class="pa-3 u-stack" data-testid="results-detail" :data-root="group.rootId" :data-job="group.latest.id">
    <div class="u-row">
      <h2 class="u-subheading p-ellipsis" :title="label">{{ label }}</h2>
      <JobStateChip :status="group.latest.status" :label="status(group.latest.status)" />
    </div>
    <dl class="p-dl text-body-medium">
      <dt>{{ t("results.root") }}</dt><dd>{{ group.rootId }}</dd>
      <dt>{{ t("results.model") }}</dt><dd>{{ group.latest.spec.modelId }}</dd>
      <dt>{{ t("results.profile") }}</dt><dd>{{ group.latest.spec.profileId }} · {{ group.latest.spec.backend }} · {{ group.latest.spec.device }} · {{ group.latest.spec.computeType }}</dd>
      <template v-if="group.latest.errorCode">
        <dt>{{ t("results.error") }}</dt><dd>{{ reason(group.latest.errorCode) }} <code>{{ group.latest.errorCode }}</code></dd>
      </template>
      <dt>{{ t("results.reason") }}</dt><dd>{{ reason(group.latest.reasonCode) }} <code>{{ group.latest.reasonCode }}</code></dd>
      <template v-if="group.rerunOfRootId">
        <dt>{{ t("results.rerunOf") }}</dt><dd>{{ group.rerunOfRootId }}</dd>
      </template>
    </dl>

    <div class="u-row" role="group" :aria-label="t('results.actions')">
      <template v-if="history && !hidden">
        <v-btn
          v-if="group.latest.status !== 'succeeded'" color="primary" variant="tonal" :prepend-icon="mdiReplay"
          :disabled="busy || !board.canRetry(group)" :title="t('results.retryHint')" data-testid="v1-board-retry" @click="board.retry(group.rootId)"
        >
          {{ t("v1.board.retry") }}
        </v-btn>
      </template>
      <template v-if="canRerun(group)">
        <v-btn variant="outlined" :prepend-icon="mdiPlaylistPlus" :disabled="busy" :title="t('results.rerunHint')" data-testid="result-rerun" @click="rerun.openRerun(group)">{{ t("results.rerun") }}</v-btn>
        <!-- E-C: a finished, succeeded job only; no ASR (the server decides availability). -->
        <v-btn
          v-if="group.latest.status === 'succeeded'" variant="tonal" :prepend-icon="mdiRefresh" :disabled="busy"
          data-testid="result-reexport" @click="reexport.open(group.latest.id)"
        >
          {{ t("ec.open") }}
        </v-btn>
      </template>
      <template v-if="history">
        <v-btn
          v-if="!hidden && board.store.get().visibilitySupported" variant="text" :prepend-icon="mdiEyeOffOutline"
          :disabled="busy || !board.canHide(group)" :title="t('results.hideHint')" data-testid="v1-board-hide" @click="board.setHidden(group.rootId, true)"
        >
          {{ t("v1.board.hide") }}
        </v-btn>
        <v-btn v-else-if="hidden" variant="text" :prepend-icon="mdiEyeOutline" :disabled="busy" data-testid="v1-board-show" @click="board.setHidden(group.rootId, false)">
          {{ t("v1.board.show") }}
        </v-btn>
      </template>
    </div>
    <p v-if="history && !hidden && group.latest.status !== 'succeeded'" class="text-body-small">{{ t("results.retryVsRerun") }}</p>

    <V1Artifacts :key="group.latest.id" :job-id="group.latest.id" show-external-status />

    <div class="u-stack">
      <h3 class="text-body-medium font-weight-medium">{{ t("results.attempts", { count: group.attempts.length }) }}</h3>
      <p v-if="group.branched" class="text-body-small">{{ t("v1.board.branched") }}</p>
      <p v-if="group.incomplete" class="text-body-small">{{ t("v1.board.incomplete") }}</p>
      <ul class="u-attempts text-body-medium">
        <li v-for="attempt in group.attempts" :key="attempt.id" data-testid="results-attempt" :data-job="attempt.id">
          <div class="u-attempt-head">
            <span class="p-break">{{ status(attempt.status) }} · {{ attempt.id }}</span>
            <v-btn
              v-if="history" variant="text" :prepend-icon="mdiDeleteOutline" :disabled="busy || !board.canDelete(group)"
              :aria-label="t('results.deleteAttempt', { id: attempt.id })" data-testid="v1-board-delete-history" @click="plan(attempt)"
            >
              {{ t("v1.board.deleteHistory") }}
            </v-btn>
          </div>
          <div class="text-body-small">{{ t("results.timestamps", { created: attempt.createdAt, updated: attempt.updatedAt }) }}</div>
          <div v-if="attempt.retryOf" class="text-body-small">{{ t("results.retryOf") }} {{ attempt.retryOf }}</div>
          <V1JobLog :job="attempt" />
          <div v-if="attempt.rerunOf" class="text-body-small">{{ t("results.rerunOf") }} {{ attempt.rerunOf }}</div>
        </li>
      </ul>
      <!-- Output files stay on disk: deleting them is refused on every platform (C2c). -->
      <p v-if="history" class="text-body-small" data-testid="v1-delete-refusal" data-refusal="artifact_deletion_disabled">
        {{ t("v1.delete.refusal.artifact_deletion_disabled") }}
      </p>
    </div>
  </v-card>
</template>

<style scoped>
.u-attempts {
  list-style: none;
  margin: 0;
  padding: 0;
}
.u-attempts > li {
  padding: 4px 0;
  border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.u-attempt-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
}
</style>
