<script setup lang="ts">
import { mdiArrowDown, mdiArrowUp, mdiClose, mdiPause, mdiPlay } from "@mdi/js";
import { computed, useId } from "vue";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useCodeText } from "../../composables/v1";
import type { MessageKey } from "../../i18n";
import type { QueueViewOptions } from "./queueRows";

/**
 * Bundle D2-B queue operations of one explicitly chosen internal job, laid out as the prototype's
 * job-detail action row (`components/JobDetail.vue`). Every write goes through the shared board
 * (revision CAS, idempotency key, app mutation gate); a disabled button names its reason below.
 */
const props = defineProps<{ rootId: string; jobId?: string; display: QueueViewOptions }>();
const noteId = `queue-note-${useId()}`;
const v1 = useCore().v1!;
const board = v1.board;
const s = useStore(board.store);
const gate = useStore(v1.queueGate.store);
const { t } = useCodeText();
const holdReason = computed(() => { void [s.value, gate.value]; return board.holdReason(props.rootId, props.jobId); });
const held = computed(() => s.value.queueView?.items.find(i => i.resourceKind === "job" && i.resourceId === props.jobId)?.held === true);
const moves = computed(() => {
  void [s.value, gate.value];
  return ([-1, 1] as const).map(direction => ({ direction, reason: board.moveReason(props.rootId, props.jobId, direction, props.display) }));
});
const cancelReason = computed(() => {
  void [s.value, gate.value];
  if (board.actionOpen()) return "busy";
  if (s.value.phase !== "done") return "unread";
  const group = s.value.queue.find(g => g.rootId === props.rootId);
  if (!props.jobId) return "branch";
  if (!group || !board.canCancel(group, props.jobId)) return "waiting";
  return null;
});
/** Disabled reasons grouped by reason: "上へ・下へ: …" instead of the same sentence twice. */
const reasons = computed(() => {
  const items = [
    { reason: holdReason.value, action: t(held.value ? "queue.unhold" : "queue.hold"), testid: "queue-hold-reason" },
    ...moves.value.map(m => ({ reason: m.reason, action: t(m.direction === -1 ? "queue.up" : "queue.down"), testid: m.direction === -1 ? "queue-up-reason" : "queue-down-reason" })),
    { reason: cancelReason.value, action: t("v1.board.cancel"), testid: "queue-cancel-reason" },
  ];
  const groups = new Map<string, { actions: string[]; testid: string }>();
  for (const item of items) {
    if (!item.reason) continue;
    const group = groups.get(item.reason);
    if (group) group.actions.push(item.action);
    else groups.set(item.reason, { actions: [item.action], testid: item.testid });
  }
  return [...groups].map(([reason, group]) => ({
    testid: group.testid,
    text: t("queue.reasonFor", { action: group.actions.join(t("common.listSeparator")), reason: t(`queue.disabled.${reason}` as MessageKey) }),
  }));
});
</script>

<template>
  <div class="u-stack" data-testid="queue-controls" :data-job="jobId">
    <div class="u-row" role="group" :aria-label="t('queue.controls')">
      <v-btn variant="outlined" :prepend-icon="held ? mdiPlay : mdiPause" :disabled="holdReason !== null" :aria-describedby="noteId" data-testid="queue-hold" @click="board.setHeld(rootId, jobId!, !held)">
        {{ t(held ? "queue.unhold" : "queue.hold") }}
      </v-btn>
      <v-btn
        v-for="move in moves"
        :key="move.direction"
        variant="text"
        :prepend-icon="move.direction === -1 ? mdiArrowUp : mdiArrowDown"
        :disabled="move.reason !== null"
        :data-testid="move.direction === -1 ? 'queue-up' : 'queue-down'"
        @click="board.move(rootId, jobId!, move.direction, display)"
      >
        {{ t(move.direction === -1 ? "queue.up" : "queue.down") }}
      </v-btn>
      <v-btn variant="outlined" :prepend-icon="mdiClose" :disabled="cancelReason !== null" :aria-describedby="noteId" data-testid="queue-cancel" @click="board.cancel(rootId, jobId)">
        {{ t("v1.board.cancel") }}
      </v-btn>
    </div>
    <!-- Review P3-3: the meaning of hold/cancel stays visible (small), not a hover-only title. -->
    <p :id="noteId" class="text-body-small u-queue-note" data-testid="queue-semantics">{{ t("queue.holdSemantics") }} {{ t("queue.cancelSemantics") }}</p>
    <!-- Why a button is unavailable: one short line each, next to the buttons (R-19, UX-019). -->
    <ul v-if="reasons.length > 0" class="p-bullets text-body-medium u-queue-reasons" data-testid="queue-reasons">
      <li v-for="r in reasons" :key="r.testid" :data-testid="r.testid">{{ r.text }}</li>
    </ul>
  </div>
</template>

<style scoped>
.u-queue-note {
  margin: 0;
  color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity));
}
.u-queue-reasons li {
  min-height: 0;
  color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity));
}
</style>
