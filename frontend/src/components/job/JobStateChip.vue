<script setup lang="ts">
import {
  mdiAlertCircleOutline, mdiCancel, mdiCheckCircleOutline, mdiClockOutline, mdiInformationOutline,
  mdiPauseCircleOutline, mdiPlayCircleOutline, mdiStopCircleOutline,
} from "@mdi/js";
import { computed } from "vue";
import type { JobStatusV1 } from "../../api/v1Resources";

/**
 * #96 port of the prototype's `components/JobStateChip.vue`: state = icon + label (+ colour as a
 * third cue). Presentational only: the caller passes the B7 status and its translated label.
 */
const props = defineProps<{ status: JobStatusV1 | string; label: string }>();
const VIEW: Record<string, { color?: string; icon: string }> = {
  queued: { icon: mdiClockOutline },
  held: { icon: mdiPauseCircleOutline, color: "warning" },
  blocked: { icon: mdiAlertCircleOutline, color: "error" },
  running: { icon: mdiPlayCircleOutline, color: "primary" },
  waiting_user: { icon: mdiInformationOutline, color: "warning" },
  cancelling: { icon: mdiStopCircleOutline, color: "warning" },
  succeeded: { icon: mdiCheckCircleOutline, color: "success" },
  failed: { icon: mdiAlertCircleOutline, color: "error" },
  cancelled: { icon: mdiCancel, color: "secondary" },
  interrupted: { icon: mdiPauseCircleOutline, color: "warning" },
};
const view = computed(() => VIEW[props.status] ?? { icon: mdiInformationOutline });
</script>

<template>
  <v-chip size="small" label :color="view.color" variant="tonal" :prepend-icon="view.icon" class="u-job-state" :data-testid="`job-state-${status}`">{{ label }}</v-chip>
</template>

<style scoped>
/* Long English labels wrap inside narrow table cells instead of pushing the cell out. */
.u-job-state {
  max-width: 100%;
  height: auto;
  min-height: 24px;
  padding-block: 2px;
  white-space: normal;
}
.u-job-state :deep(.v-chip__content) {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
