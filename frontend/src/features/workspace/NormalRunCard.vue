<script setup lang="ts">
import { useI18n } from "../../composables/core";
import V1Job from "../transcribe/V1Job.vue";

/**
 * Design Freeze Normal "文字起こし" card (prototype `normal/NormalRunCard.vue`): start → progress →
 * result of the one file. The run itself (one-click start with its explicit review / stale /
 * expired / unknown / refusal branches, verification, cancel, result, folded job details and the
 * queue records) is the shared v1 start path; the job state chip is shown once, with the file name.
 */
const { t } = useI18n();
</script>

<template>
  <v-card class="p-card" tag="section" aria-labelledby="normal-run-heading" data-testid="normal-run">
    <div class="p-card__head"><h2 id="normal-run-heading" class="p-card__title">{{ t("ui3.normal.run") }}</h2></div>
    <V1Job bare />
  </v-card>
</template>
