<script setup lang="ts">
import { mdiFileCheckOutline, mdiFileDocumentOutline, mdiFileAlertOutline, mdiRefresh } from "@mdi/js";
import { computed } from "vue";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import type { MessageKey } from "../../i18n";

/**
 * Read-only artifact view of one internal job (`GET /api/v1/jobs/{id}/artifacts`): format, size and
 * whether the bytes still match the record made at completion, as the prototype's output list
 * (`components/JobOutputs.vue`, #96). No file name and no path are shown (the API returns none).
 * Read on request only; nothing here writes, deletes, opens a viewer or launches another program.
 */
const props = defineProps<{ jobId: string; showExternalStatus?: boolean }>();
const core = useCore();
const board = core.v1!.board;
const state = useStore(board.store);
const { t } = useI18n();
const entry = computed(() => state.value.artifacts[props.jobId] ?? null);
const view = computed(() => entry.value?.view ?? null);
const ICON: Record<string, string> = { verified: mdiFileCheckOutline, changed: mdiFileAlertOutline, unverified: mdiFileDocumentOutline };
</script>

<template>
  <div class="u-stack" data-testid="v1-artifacts" :data-job="jobId" :data-state="view?.state ?? entry?.phase ?? 'idle'">
    <div class="u-row">
      <h3 class="text-body-medium font-weight-medium">{{ t("v1.artifacts.title") }}</h3>
      <v-btn variant="text" :prepend-icon="mdiRefresh" :loading="entry?.phase === 'pending'" data-testid="v1-artifacts-load" @click="board.loadArtifacts(jobId)">{{ t("v1.board.artifacts") }}</v-btn>
    </div>
    <ErrorAlert v-if="entry?.phase === 'error' && entry.error" :error="entry.error" testid="v1-artifacts-error" @retry="board.loadArtifacts(jobId)" />
    <template v-if="view">
      <p class="text-body-medium" data-testid="v1-artifacts-state">{{ t(`v1.artifacts.state.${view.state}` as MessageKey) }}</p>
      <ul v-if="view.items.length > 0" class="p-outputs" data-testid="v1-artifacts-items">
        <li v-for="item in view.items" :key="item.format" :data-format="item.format" :data-integrity="item.integrity">
          <v-icon :icon="ICON[item.integrity] ?? mdiFileDocumentOutline" size="small" :color="item.integrity === 'changed' ? 'warning' : undefined" aria-hidden="true" />
          <span>{{ t("v1.artifacts.item", { format: item.format.toUpperCase(), size: item.size, integrity: t(`v1.artifacts.integrity.${item.integrity}` as MessageKey) }) }}</span>
        </li>
      </ul>
      <v-alert v-if="view.unexpectedCount > 0" type="warning" variant="outlined" data-testid="v1-artifacts-unexpected">{{ t("v1.artifacts.unexpected", { count: view.unexpectedCount }) }}</v-alert>
      <p v-if="showExternalStatus && view.state === 'available' && view.items.some(item => item.integrity === 'verified')" class="text-body-small" data-testid="v1-artifacts-external-blocked">
        {{ t("results.externalBlocked") }}
      </p>
    </template>
  </div>
</template>
