<script setup lang="ts">
import { computed, ref } from "vue";
import { type DefaultProfile, EDITABLE_FIELDS, type EditableField, type Language, PROFILES, type Theme } from "../../api/legacy";
import ErrorAlert from "../../components/ErrorAlert.vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import type { Accent } from "../../domain/shell";
import { folderTooLong, isDirty } from "../../domain/settings";
import type { MessageKey } from "../../i18n";
import FolderField from "./FolderField.vue";
import LogCard from "./LogCard.vue";
import SetupCard from "./SetupCard.vue";
import TokenCard from "./TokenCard.vue";

/**
 * UI-3 S1: GUI settings through legacy GET/PATCH /api/settings (shared with the legacy GUI),
 * native folder choosers via HostBridge, token status/register/delete, log state, and a link to
 * the legacy setup wizard. Theme/language apply only after the server confirmed them.
 */
const { settings, shell, apiMode } = useCore();
const shellState = useStore(shell.store);
const state = useStore(settings.store);
const { t } = useI18n();
const v1 = apiMode === "v1-dev";
const expert = computed(() => shellState.value.mode === "expert");
/** #96 (v1 Expert): one category at a time; Normal and legacy show every part. */
const tab = ref<"general" | "token" | "logs">("general");
const show = (part: "general" | "token" | "logs") => !v1 || !expert.value || tab.value === part;
const themes = computed(() =>
  (["system", "light", "dark"] as const).map((value) => ({ value, title: t(`settings.theme.${value}`) })),
);
const accents = computed(() => (["blue", "green"] as const).map((value) => ({ value, title: t(`settings.accent.${value}`) })));
const languages = computed(() => (["ja", "en"] as const).map((value) => ({ value, title: t(`settings.language.${value}`) })));
// null = "not specified" (a real value). Vuetify cannot use null as an item value, so map it.
const NONE = "__none__";
const profiles = computed(() => [
  { value: NONE, title: t("settings.profile.none") },
  ...PROFILES.map((value) => ({ value, title: t(`settings.profile.${value}`) })),
]);
const dirty = computed(() => isDirty(state.value));
const saving = computed(() => state.value.save.phase === "pending");
const busy = computed(() => saving.value || state.value.reconcile.phase === "pending");
const saveError = computed(() => (state.value.save.phase === "error" ? state.value.save.error : null));
// A lost PATCH must be re-checked (GET) before another save, so it is never hidden or resent.
const unconfirmed = computed(() => state.value.unconfirmedSave);
const canSave = computed(
  () => dirty.value && !busy.value && unconfirmed.value === null && state.value.picking === null && !folderTooLong(state.value.draft),
);
const FIELD_LABEL: Record<EditableField, MessageKey> = {
  theme: "settings.theme",
  language: "settings.language",
  defaultProfile: "settings.profile",
  defaultInputDir: "settings.inputDir",
  defaultOutputDir: "settings.outputDir",
};
const fieldList = (fields: readonly EditableField[]) => fields.map((f) => t(FIELD_LABEL[f])).join(t("common.listSeparator"));
const sentFields = computed(() => (unconfirmed.value ? fieldList(EDITABLE_FIELDS.filter((f) => f in unconfirmed.value!.patch)) : ""));

function onProfile(value: string): void {
  settings.edit({ defaultProfile: value === NONE ? null : (value as DefaultProfile) });
}
</script>

<template>
  <section class="u-page u-stack" aria-labelledby="settings-heading" data-testid="settings-page">
    <h1 id="settings-heading" class="u-heading">{{ t("settings.title") }}</h1>
    <p v-if="!v1" class="text-body-2" data-testid="settings-slice">{{ t("settings.slice") }}</p>
    <!-- #96 (v1): Expert shows the settings by category (iteration 3 #14); Normal shows them in one short page. -->
    <v-tabs v-if="v1 && expert" v-model="tab" density="compact" color="primary" data-testid="settings-tabs">
      <v-tab value="general" data-testid="settings-tab-general">{{ t("ui3.settings.general") }}</v-tab>
      <v-tab value="token" data-testid="settings-tab-token">{{ t("ui3.settings.token") }}</v-tab>
      <v-tab value="logs" data-testid="settings-tab-logs">{{ t("ui3.settings.logs") }}</v-tab>
    </v-tabs>
    <div v-if="state.load.phase === 'pending' && !state.draft" role="status" data-testid="settings-loading">
      <v-progress-linear indeterminate color="primary" />{{ t("settings.loading") }}
    </div>
    <ErrorAlert
      v-if="state.load.phase === 'error' && state.load.error && !state.draft"
      :error="state.load.error"
      :title="t('common.loadFailed')"
      testid="settings-load-error"
      @retry="settings.load()"
    />
    <form v-if="state.draft && show('general')" class="u-stack" data-testid="settings-form" @submit.prevent="settings.save()">
      <v-card :title="t('settings.display')" class="u-card">
        <v-card-text class="u-grid">
          <v-select
            :label="t('settings.theme')"
            :items="themes"
            :model-value="state.draft.theme"
            :disabled="busy"
            data-testid="settings-theme"
            @update:model-value="(v: Theme) => settings.edit({ theme: v })"
          />
          <v-select
            :label="t('settings.language')"
            :items="languages"
            :model-value="state.draft.language"
            :disabled="busy"
            data-testid="settings-language"
            @update:model-value="(v: Language) => settings.edit({ language: v })"
          />
          <v-select
            v-if="apiMode === 'v1-dev'"
            :label="t('settings.accent')"
            :items="accents"
            :model-value="shellState.accent"
            data-testid="settings-accent"
            @update:model-value="(value: Accent) => shell.setAccent(value)"
          />
        </v-card-text>
      </v-card>
      <v-card :title="t('settings.defaults')" :subtitle="v1 ? undefined : t('settings.defaultsHint')" class="u-card">
        <v-card-text class="u-stack">
          <v-select
            :label="t('settings.profile')"
            :items="profiles"
            :model-value="state.draft.defaultProfile ?? NONE"
            :disabled="busy"
            :hint="v1 ? undefined : t('settings.profileHint')"
            :persistent-hint="!v1"
            class="u-w-md"
            data-testid="settings-profile"
            @update:model-value="onProfile"
          />
          <FolderField field="defaultInputDir" :label="t('settings.inputDir')" testid="settings-input-dir" />
          <FolderField field="defaultOutputDir" :label="t('settings.outputDir')" testid="settings-output-dir" />
          <p v-if="!v1" class="text-body-2">{{ t("settings.folderHint") }}</p>
          <v-alert v-if="state.saved?.portable" type="info" data-testid="settings-portable">{{ t("settings.portable") }}</v-alert>
        </v-card-text>
      </v-card>
      <div class="u-row">
        <v-btn type="submit" color="primary" :loading="saving" :disabled="!canSave" data-testid="settings-save">
          {{ t("settings.save") }}
        </v-btn>
        <v-btn variant="text" :disabled="!dirty || busy" data-testid="settings-revert" @click="settings.revert()">
          {{ t("settings.revert") }}
        </v-btn>
        <span role="status" aria-live="polite" class="text-body-2" data-testid="settings-status">
          <template v-if="saving">{{ t("settings.saving") }}</template>
          <template v-else-if="state.reconcile.phase === 'pending'">{{ t("settings.reconciling") }}</template>
          <template v-else-if="state.save.phase === 'success' && !dirty">{{ t("settings.saved") }}</template>
          <template v-else-if="dirty">{{ t("settings.unsaved") }}</template>
        </span>
      </div>
      <v-alert v-if="unconfirmed" type="warning" role="alert" :title="t('settings.saveUnknown')" data-testid="settings-save-unknown">
        <p>{{ t("settings.saveUnknownBody") }}</p>
        <p class="mt-1" data-testid="settings-save-unknown-fields">{{ t("settings.sentFields", { fields: sentFields }) }}</p>
        <template #append>
          <v-btn variant="text" :loading="state.reconcile.phase === 'pending'" data-testid="settings-reconcile" @click="settings.reconcile()">
            {{ t("settings.reconcile") }}
          </v-btn>
        </template>
      </v-alert>
      <v-alert
        v-if="state.reconciled && !unconfirmed"
        :type="state.reconciled.mismatched.length ? 'warning' : 'info'"
        role="status"
        data-testid="settings-reconciled"
        :data-result="state.reconciled.mismatched.length ? 'mismatch' : 'match'"
      >
        <p v-if="state.reconciled.matched.length" data-testid="settings-reconciled-matched">
          {{ t("settings.reconciledMatched", { fields: fieldList(state.reconciled.matched) }) }}
        </p>
        <p v-if="state.reconciled.mismatched.length" data-testid="settings-reconciled-mismatched">
          {{ t("settings.reconciledMismatched", { fields: fieldList(state.reconciled.mismatched) }) }}
        </p>
      </v-alert>
      <ErrorAlert
        v-if="saveError && !unconfirmed"
        :error="saveError"
        :title="t('settings.saveFailed')"
        testid="settings-save-error"
        @retry="settings.save()"
      />
      <ErrorAlert
        v-if="state.reconcile.phase === 'error' && state.reconcile.error"
        :error="state.reconcile.error"
        :title="t('common.loadFailed')"
        testid="settings-reconcile-error"
        @retry="settings.reconcile()"
      />
    </form>
    <TokenCard v-if="show('token')" />
    <LogCard v-if="show('logs')" />
    <SetupCard v-if="!v1" />
  </section>
</template>
