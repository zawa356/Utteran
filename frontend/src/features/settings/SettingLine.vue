<script setup lang="ts">
/**
 * One app-setting line (#96 port of the prototype's `settings/SettingLine.vue`, owner memo #25): a
 * label column and the control with a fixed gap; the label moves above the control when narrow.
 */
defineProps<{ label: string; id: string }>();
</script>

<template>
  <div class="p-setline" :data-testid="`setline-${id}`">
    <span :id="`setline-label-${id}`" class="p-setline__label text-body-medium font-weight-medium">{{ label }}</span>
    <div class="p-setline__control"><slot :labelledby="`setline-label-${id}`" /></div>
  </div>
</template>
