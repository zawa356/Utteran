<script setup lang="ts">
import { computed } from "vue";
import type { JobStatusV1 } from "../api/v1Resources";
import { useCodeText } from "../composables/v1";
import { jobStatusVisual } from "./statusVisual";

const props = defineProps<{ value: JobStatusV1 }>();
const { status } = useCodeText();
const appearance = computed(() => jobStatusVisual(props.value));
</script>

<template>
  <v-chip size="small" label variant="tonal" :prepend-icon="appearance.icon" :color="appearance.color" class="u-job-status">
    {{ status(value) }}
  </v-chip>
</template>

<style scoped>
.u-job-status {
  min-width: 0;
  max-width: 100%;
  height: auto;
  min-height: 24px;
  padding-block: 2px;
  white-space: normal;
}
.u-job-status :deep(.v-chip__content) {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
