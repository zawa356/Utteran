<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import JobStateChip from "../../components/job/JobStateChip.vue";
import { useCodeText } from "../../composables/v1";
import { isHeld, placeOfRow, type QueueRow } from "./queueRows";

/**
 * Bundle D2-A, #96 Design Freeze port of the prototype's queue table (`sections/QueueSection.vue`):
 * one row per logical job (key = root id). The first column shows B7's own place (running /
 * waiting N / unknown), never the row's index on screen. The stage column says "not provided":
 * B7 publishes no stage or progress. Rows select on click, Enter or Space; the arrow keys move the
 * focus (roving tabindex). Selecting only changes what is shown. Reordering stays in the detail
 * (it needs one explicitly chosen internal job and the unfiltered B7 order).
 */
const props = defineProps<{ rows: readonly QueueRow[]; selected: string | null }>();
const emit = defineEmits<{ select: [rootId: string] }>();
const { t, status } = useCodeText();

const body = ref<HTMLElement | null>(null);
const focused = ref<string | null>(null);
// Roving tabindex: one row is in the tab order (the focused one, else the selected one, else the first).
const tabRoot = computed(() => {
  const present = (root: string | null) => root !== null && props.rows.some((row) => row.rootId === root);
  if (present(focused.value)) return focused.value;
  if (present(props.selected)) return props.selected;
  return props.rows[0]?.rootId ?? null;
});

function move(index: number, delta: number): void {
  const next = props.rows[Math.min(props.rows.length - 1, Math.max(0, index + delta))];
  if (!next) return;
  focused.value = next.rootId;
  void nextTick(() => body.value?.querySelector<HTMLElement>(`tr[data-root="${next.rootId}"]`)?.focus());
}

function placeText(row: QueueRow): string {
  const place = placeOfRow(row);
  if (place.kind === "active") return t("queue.place.active");
  if (place.kind === "waiting") return t("queue.place.waiting", { position: place.position! });
  return t("queue.place.unknown");
}
</script>

<template>
  <v-table density="compact" class="p-table u-queue-table" role="grid" :aria-label="t('queue.tableLabel')" aria-readonly="true" data-testid="queue-table">
    <thead>
      <tr>
        <th scope="col" class="p-col-order">{{ t("queue.col.order") }}</th>
        <th scope="col">{{ t("queue.col.name") }}</th>
        <th scope="col" class="p-col-state">{{ t("queue.col.status") }}</th>
        <th scope="col" class="u-col-stage">{{ t("queue.col.stage") }}</th>
      </tr>
    </thead>
    <tbody ref="body">
      <tr
        v-for="(row, index) in rows"
        :key="row.rootId"
        :class="{ 'p-row--selected': row.rootId === selected }"
        :tabindex="row.rootId === tabRoot ? 0 : -1"
        :aria-selected="row.rootId === selected ? 'true' : 'false'"
        data-testid="queue-row"
        :data-root="row.rootId"
        :data-job="row.current.id"
        :data-status="row.current.status"
        :data-place="placeOfRow(row).kind"
        :data-position="placeOfRow(row).position ?? undefined"
        :data-held="isHeld(row) ? 'true' : 'false'"
        :data-attempts="row.group.attempts.length"
        @click="emit('select', row.rootId)"
        @focus="focused = row.rootId"
        @keydown.enter.prevent="emit('select', row.rootId)"
        @keydown.space.prevent="emit('select', row.rootId)"
        @keydown.down.prevent="move(index, 1)"
        @keydown.up.prevent="move(index, -1)"
        @keydown.home.prevent="move(index, -rows.length)"
        @keydown.end.prevent="move(index, rows.length)"
      >
        <td class="text-body-medium" data-testid="queue-row-place">
          <span class="p-line">{{ placeText(row) }}</span>
          <span v-if="isHeld(row)" class="p-line text-body-small text-warning">{{ t("queue.place.held") }}</span>
        </td>
        <td>
          <span class="p-ellipsis p-line" :class="{ 'text-medium-emphasis': row.name === null }" :title="row.name ?? undefined" data-testid="queue-row-name">{{ row.name ?? t("queue.unknownName") }}</span>
          <span class="p-ellipsis p-line text-body-medium" :title="row.current.id">{{ t("queue.rowMeta", { id: row.current.id, model: row.current.spec.modelId, profile: row.current.spec.profileId }) }}</span>
          <span v-if="row.group.attempts.length > 1 || row.group.open.length > 1" class="p-ellipsis p-line text-body-small">
            {{ t("queue.attempts", { count: row.group.attempts.length }) }}<span v-if="row.group.open.length > 1" class="text-warning"> · {{ t("queue.branchCount", { count: row.group.open.length }) }}</span>
          </span>
        </td>
        <td data-testid="queue-row-status"><JobStateChip :status="row.current.status" :label="status(row.current.status)" /></td>
        <td class="text-body-medium text-medium-emphasis" data-testid="queue-row-stage">{{ t("queue.stageUnavailable") }}</td>
      </tr>
    </tbody>
  </v-table>
</template>

<style scoped>
/* Scoped: the shared `.p-table` has no hover / focus rule for selectable rows (the prototype's
   `.p-explorer` rows have them). Selection itself is `.p-row--selected` (tint + left bar). */
.u-queue-table tbody tr:hover {
  background: rgba(var(--v-theme-on-surface), 0.04);
}
.u-queue-table tbody tr:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: -2px;
}
.u-queue-table td {
  padding-block: 6px;
  vertical-align: middle;
}
.u-queue-table th.u-col-stage {
  width: 96px;
}
</style>
