<script setup lang="ts">
import { isV1 } from "../domain/v1/apiMode";
import { computed } from "vue";
import type { ApiError } from "../api/errors";
import { useCore, useI18n } from "../composables/core";
import { errorMessage } from "../i18n";

const props = defineProps<{ error: ApiError; title?: string; retryLabel?: string; onRetry?: () => unknown; testid?: string }>();

const { language, t } = useI18n();
// Legacy keeps its wording; the v1 shape names it an error code.
const codeKey = isV1(useCore().apiMode) ? "common.errorCode" : "common.details";
const message = computed(() => errorMessage(language.value, props.error));
const code = computed(() => props.error.code ?? (props.error.status !== null ? `HTTP ${props.error.status}` : props.error.kind));
</script>

<template>
  <v-alert type="error" :title="title" role="alert" :data-testid="testid ?? 'error-alert'">
    <div>{{ message }}</div>
    <div class="text-caption">{{ t(codeKey, { code }) }}</div>
    <div v-if="error.retryable && onRetry" class="mt-2">
      <v-btn variant="text" size="small" :data-testid="(testid ?? 'error-alert') + '-retry'" @click="onRetry()">
        {{ retryLabel ?? t("common.retry") }}
      </v-btn>
    </div>
  </v-alert>
</template>
