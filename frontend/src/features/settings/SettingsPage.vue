<script setup lang="ts">
import { isV1 } from "../../domain/v1/apiMode";
import { mdiCogOutline, mdiFileDocumentOutline, mdiKeyOutline, mdiStarOutline } from "@mdi/js";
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
import PresetLibrary from "./PresetLibrary.vue";
import SettingLine from "./SettingLine.vue";
import { ACCENT_SWATCH } from "../../styles/palette";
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
const v1 = isV1(apiMode);
const expert = computed(() => shellState.value.mode === "expert");
/**
 * #96 Design Freeze port (v1 only, prototype `sections/SettingsSection.vue`): Normal = one short page
 * (display, default folders, token, logs); Expert = the same plus categories, one at a time, and the
 * Preset library. The legacy `--next-ui` page keeps its own template unchanged.
 */
type Category = "general" | "token" | "logs" | "presets";
const category = ref<Category>("general");
const CATEGORY_ICON: Record<Category, string> = { general: mdiCogOutline, token: mdiKeyOutline, logs: mdiFileDocumentOutline, presets: mdiStarOutline };
const categories = computed(() => (Object.keys(CATEGORY_ICON) as Category[]).map((id) => ({ id, icon: CATEGORY_ICON[id], title: t(`ui3.settings.cat.${id}`) })));
const show = (part: Category) => (!expert.value ? part !== "presets" : category.value === part);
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
  defaultProfile: v1 ? "settings.profileV1" : "settings.profile",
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
  <section v-if="!v1" class="u-page u-stack" aria-labelledby="settings-heading" data-testid="settings-page">
    <h1 id="settings-heading" class="u-heading">{{ t("settings.title") }}</h1>
    <p class="text-body-2" data-testid="settings-slice">{{ t("settings.slice") }}</p>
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
    <form v-if="state.draft" class="u-stack" data-testid="settings-form" @submit.prevent="settings.save()">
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
        </v-card-text>
      </v-card>
      <v-card :title="t('settings.defaults')" :subtitle="t('settings.defaultsHint')" class="u-card">
        <v-card-text class="u-stack">
          <v-select
            :label="t('settings.profile')"
            :items="profiles"
            :model-value="state.draft.defaultProfile ?? NONE"
            :disabled="busy"
            :hint="t('settings.profileHint')"
            persistent-hint
            class="u-w-md"
            data-testid="settings-profile"
            @update:model-value="onProfile"
          />
          <FolderField field="defaultInputDir" :label="t('settings.inputDir')" testid="settings-input-dir" />
          <FolderField field="defaultOutputDir" :label="t('settings.outputDir')" testid="settings-output-dir" />
          <p class="text-body-2">{{ t("settings.folderHint") }}</p>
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
    <TokenCard />
    <LogCard />
    <SetupCard />
  </section>

  <!-- v1 (`--next-ui-v1`): the Design Freeze settings page (#96). -->
  <section v-else class="u-page p-page-wide u-stack" aria-labelledby="settings-heading" data-testid="settings-page" :data-variant="expert ? 'expert' : 'normal'">
    <h1 id="settings-heading" class="u-heading">{{ t("settings.title") }}</h1>
    <div :class="expert ? 'p-settings' : ''">
      <v-list v-if="expert" nav :aria-label="t('ui3.settings.categories')" data-testid="settings-categories">
        <v-list-item
          v-for="c in categories"
          :key="c.id"
          :prepend-icon="c.icon"
          :title="c.title"
          :active="c.id === category"
          color="primary"
          :aria-current="c.id === category ? 'page' : undefined"
          :data-testid="`settings-cat-${c.id}`"
          @click="category = c.id"
        />
      </v-list>

      <div class="p-settings__body" :class="{ 'p-settings__body--wide': expert && category === 'presets' }" :data-testid="`settings-body-${expert ? category : 'normal'}`">
        <template v-if="show('general')">
          <h2 v-if="expert" class="u-subheading">{{ t("ui3.settings.cat.general") }}</h2>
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
          <!-- The accent is a display preference of this window: it applies at once (no save). -->
          <div class="p-setlines">
            <SettingLine id="accent" :label="t('settings.accent')">
              <template #default="{ labelledby }">
                <v-btn-toggle :model-value="shellState.accent" mandatory divided variant="outlined" color="primary" :aria-labelledby="labelledby" data-testid="settings-accent" @update:model-value="(value: Accent) => shell.setAccent(value)">
                  <v-btn v-for="a in accents" :key="a.value" :value="a.value" :aria-pressed="shellState.accent === a.value" :data-testid="`settings-accent-${a.value}`">
                    <span class="p-swatch" :style="{ background: ACCENT_SWATCH[a.value] }" aria-hidden="true"></span>{{ a.title }}
                  </v-btn>
                </v-btn-toggle>
              </template>
            </SettingLine>
          </div>
          <form v-if="state.draft" class="u-stack" data-testid="settings-form" @submit.prevent="settings.save()">
            <div class="p-setlines">
              <SettingLine id="theme" :label="t('settings.theme')">
                <template #default="{ labelledby }">
                  <v-select :items="themes" :model-value="state.draft.theme" :disabled="busy" :aria-labelledby="labelledby" hide-details class="p-setline__select" data-testid="settings-theme" @update:model-value="(v: Theme) => settings.edit({ theme: v })" />
                </template>
              </SettingLine>
              <SettingLine id="language" :label="t('settings.language')">
                <template #default="{ labelledby }">
                  <v-select :items="languages" :model-value="state.draft.language" :disabled="busy" :aria-labelledby="labelledby" hide-details class="p-setline__select" data-testid="settings-language" @update:model-value="(v: Language) => settings.edit({ language: v })" />
                </template>
              </SettingLine>
              <SettingLine id="output" :label="t('settings.outputDir')">
                <template #default="{ labelledby }">
                  <FolderField field="defaultOutputDir" :label="t('settings.outputDir')" :labelledby="labelledby" testid="settings-output-dir" />
                </template>
              </SettingLine>
              <SettingLine id="input" :label="t('settings.inputDir')">
                <template #default="{ labelledby }">
                  <FolderField field="defaultInputDir" :label="t('settings.inputDir')" :labelledby="labelledby" testid="settings-input-dir" />
                </template>
              </SettingLine>
              <SettingLine v-if="expert" id="profile" :label="t('settings.profileV1')">
                <template #default="{ labelledby }">
                  <v-select :items="profiles" :model-value="state.draft.defaultProfile ?? NONE" :disabled="busy" :aria-labelledby="labelledby" :hint="t('ui3.settings.profileHint')" persistent-hint class="p-setline__select" data-testid="settings-profile" @update:model-value="onProfile" />
                </template>
              </SettingLine>
            </div>
            <p v-if="state.saved?.portable" class="text-body-small" data-testid="settings-portable">{{ t("settings.portable") }}</p>
            <div class="u-row">
              <v-btn type="submit" color="primary" :loading="saving" :disabled="!canSave" data-testid="settings-save">
                {{ t("settings.save") }}
              </v-btn>
              <v-btn variant="text" :disabled="!dirty || busy" data-testid="settings-revert" @click="settings.revert()">
                {{ t("settings.revert") }}
              </v-btn>
              <span role="status" aria-live="polite" class="text-body-medium" data-testid="settings-status">
                <template v-if="saving">{{ t("settings.saving") }}</template>
                <template v-else-if="state.reconcile.phase === 'pending'">{{ t("settings.reconciling") }}</template>
                <template v-else-if="state.save.phase === 'success' && !dirty">{{ t("settings.saved") }}</template>
                <template v-else-if="dirty">{{ t("settings.unsaved") }}</template>
              </span>
            </div>
            <v-alert v-if="unconfirmed" type="warning" variant="outlined" role="alert" :title="t('settings.saveUnknown')" data-testid="settings-save-unknown">
              <p>{{ t("settings.saveUnknownBody") }}</p>
              <p class="mt-1" data-testid="settings-save-unknown-fields">{{ t("settings.sentFields", { fields: sentFields }) }}</p>
              <v-btn class="ml-n2" variant="text" color="primary" :loading="state.reconcile.phase === 'pending'" data-testid="settings-reconcile" @click="settings.reconcile()">
                {{ t("settings.reconcile") }}
              </v-btn>
            </v-alert>
            <div
              v-if="state.reconciled && !unconfirmed"
              class="p-feedback"
              role="status"
              data-testid="settings-reconciled"
              :data-result="state.reconciled.mismatched.length ? 'mismatch' : 'match'"
            >
              <div>
                <p v-if="state.reconciled.matched.length" data-testid="settings-reconciled-matched">
                  {{ t("settings.reconciledMatched", { fields: fieldList(state.reconciled.matched) }) }}
                </p>
                <p v-if="state.reconciled.mismatched.length" class="text-warning" data-testid="settings-reconciled-mismatched">
                  {{ t("settings.reconciledMismatched", { fields: fieldList(state.reconciled.mismatched) }) }}
                </p>
              </div>
            </div>
            <ErrorAlert v-if="saveError && !unconfirmed" :error="saveError" :title="t('settings.saveFailed')" testid="settings-save-error" @retry="settings.save()" />
            <ErrorAlert
              v-if="state.reconcile.phase === 'error' && state.reconcile.error"
              :error="state.reconcile.error"
              :title="t('common.loadFailed')"
              testid="settings-reconcile-error"
              @retry="settings.reconcile()"
            />
          </form>
        </template>
        <TokenCard v-if="show('token')" />
        <LogCard v-if="show('logs')" />
        <template v-if="show('presets')">
          <h2 class="u-subheading">{{ t("ui3.settings.cat.presets") }}</h2>
          <PresetLibrary />
        </template>
      </div>
    </div>
  </section>
</template>
