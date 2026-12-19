<script setup lang="ts">
import { useI18n } from "../../composables/core";
import V1Batch from "../transcribe/V1Batch.vue";
import V1Job from "../transcribe/V1Job.vue";
import V1JobBoard from "../transcribe/V1JobBoard.vue";
import PaneHeading from "./PaneHeading.vue";

/**
 * Expert ③ (prototype `expert/QueuePane.vue`): top = start the selected files as one atomic B7 batch
 * (explicit review on warnings, verification when needed); bottom = the short queue and the way to
 * the Queue page. Single-job tracking and re-checking stay available behind a fold.
 */
const { t } = useI18n();
</script>

<template>
  <div class="p-pane__body p-pane__body--split">
    <PaneHeading id="pane-queue-heading" :step="3" :title="t('expert.paneQueue')" />
    <div class="p-split">
      <div class="u-stack" data-testid="submit-area">
        <V1Batch />
      </div>
      <V1JobBoard class="p-split__bottom" />
      <details class="u-more" data-testid="v1-single-tools">
        <summary data-testid="v1-single-tools-toggle">{{ t("expert.singleTools") }}</summary>
        <div class="pt-2"><V1Job /></div>
      </details>
    </div>
  </div>
</template>
