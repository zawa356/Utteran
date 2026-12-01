<script setup lang="ts">
import { mdiAlertOutline, mdiCheckCircleOutline, mdiMinusCircleOutline } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { isUnconfirmed, tokenInputValid, tokenView } from "../../domain/token";
import { errorMessage, type MessageKey } from "../../i18n";

/**
 * UX-012: the Hugging Face token inside the setup — the existing token path (`core.token`, the same
 * controller as the Settings page's TokenCard). The typed value lives only in this component and is
 * cleared before the request is sent; it is never shown, stored or logged. The line shows the
 * server's current presence; an unconfirmed register/delete is said so and re-read on request.
 * The token never replaces the model terms: the agreement stays a separate checkbox (UX-011).
 */
const emit = defineEmits<{ skip: [] }>();
const { token } = useCore();
const state = useStore(token.store);
const { language, t } = useI18n();
const value = ref("");
const view = computed(() => tokenView(state.value));
const pending = computed(() => state.value.action.phase === "pending");
const present = computed(() => view.value === "configured");
const actionError = computed(() => {
  const error = state.value.action.phase === "error" ? state.value.action.error : null;
  return error && isUnconfirmed(error) === null ? error : null;
});
const status = computed(() => {
  if (pending.value) return t("token.registering");
  switch (view.value) {
    case "configured":
      return t("fs.token.present");
    case "missing":
      return t("fs.token.missing");
    case "unavailable":
      return t("token.unavailable");
    case "unknown":
      return t("token.unknown");
    case "load_error":
      return t("token.loadFailed");
    default:
      return t("token.loading");
  }
});
onMounted(() => {
  if (state.value.load.phase === "idle") void token.load();
});
async function register(): Promise<void> {
  const entered = value.value;
  if (!tokenInputValid(entered) || pending.value) return;
  value.value = ""; // cleared before the request: the field never keeps a value that was sent
  await token.set(entered);
}
</script>

<template>
  <div class="u-stack u-tight" data-testid="fsetup-token" :data-view="view">
    <div class="u-row">
      <v-icon :icon="present ? mdiCheckCircleOutline : mdiMinusCircleOutline" :color="present ? 'success' : undefined" size="small" aria-hidden="true" />
      <span role="status" aria-live="polite" class="text-body-medium" data-testid="fsetup-token-state">{{ status }}</span>
    </div>
    <div v-if="state.unconfirmed && !pending" class="p-reason text-body-medium" role="alert" data-testid="fsetup-token-unconfirmed">
      <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />
      <span>{{ t(`token.unconfirmed.${state.unconfirmed.kind}.${state.unconfirmed.reason}` as MessageKey) }}</span>
      <v-btn variant="text" color="primary" :loading="state.load.phase === 'pending'" data-testid="fsetup-token-recheck" @click="token.load()">{{ t("token.recheck") }}</v-btn>
    </div>
    <p v-if="actionError" class="p-reason text-body-medium" role="alert" data-testid="fsetup-token-error">
      <v-icon :icon="mdiAlertOutline" size="small" color="error" aria-hidden="true" />{{ t("token.actionFailed") }} {{ errorMessage(language, actionError) }}
    </p>
    <form v-if="!present" class="u-setup-token" autocomplete="off" @submit.prevent="register">
      <v-text-field
        v-model="value"
        type="password"
        :label="t('token.input')"
        autocomplete="new-password"
        spellcheck="false"
        autocapitalize="off"
        hide-details
        :disabled="pending"
        class="u-setup-token__input"
        data-testid="fsetup-token-input"
      />
      <v-btn type="submit" color="primary" variant="tonal" :loading="pending" :disabled="pending || !tokenInputValid(value)" data-testid="fsetup-token-register">{{ t("token.register") }}</v-btn>
      <v-btn variant="text" data-testid="fsetup-token-skip" @click="emit('skip')">{{ t("fs.token.skip") }}</v-btn>
    </form>
    <p v-if="!present" class="text-body-small">{{ t("fs.token.hint") }}</p>
  </div>
</template>

<style scoped>
.u-setup-token {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.u-setup-token__input {
  flex: 1 1 240px;
  max-width: 360px;
}
</style>
