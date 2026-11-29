<script setup lang="ts">
import { computed } from "vue";
import { useDisplay } from "vuetify";
import LegacyLink from "../../components/LegacyLink.vue";
import NotMigrated from "../../components/NotMigrated.vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { type Mode, previewNoticeKey, type SectionId } from "../../domain/shell";
import ExpertWorkspace from "../expert/ExpertWorkspace.vue";
import SettingsPage from "../settings/SettingsPage.vue";
import SetupWizard from "../settings/SetupWizard.vue";
import NormalWorkspace from "../workspace/NormalWorkspace.vue";
import QueuePage from "../queue/QueuePage.vue";
import ReexportDialog from "../results/ReexportDialog.vue";
import RerunDialog from "../results/RerunDialog.vue";
import ResultsPage from "../results/ResultsPage.vue";
import V1DeleteDialog from "../transcribe/V1DeleteDialog.vue";
import iconUrl from "../../assets/utteran.svg";
import AppMenu from "./AppMenu.vue";
import ExpertSidebar from "./ExpertSidebar.vue";
import NormalTopNav from "./NormalTopNav.vue";

/**
 * The one application shell (bundle D1, Design Freeze): Normal = three destinations in the app bar
 * and no sidebar; Expert = the six-destination management sidebar. The mode changes only the
 * navigation and the page layout; every page reads the same AppCore controllers, so a switch
 * never submits, cancels, deletes or saves anything.
 */
const { shell, apiMode } = useCore();
// Server-rendered API mode only (S5-A): the legacy text stays as it is for `--next-ui`.
const display = useDisplay();
const narrowBar = computed(() => apiMode === "v1-dev" && display.width.value < 540);
const notice = previewNoticeKey(apiMode);
const state = useStore(shell.store);
const { t } = useI18n();

// Where each un-migrated area is planned (queue: bundle D2 — v1 has the D2-A page, legacy keeps this notice; results: D3).
const STAGE: Partial<Record<SectionId, string>> = { results: "UI-3 D3", models: "UI-3 S4", queue: "UI-3 D2", setup: "UI-3 S4 / S5" };
const currentTitle = computed(() => t(`section.${state.value.section}`));
</script>

<template>
  <v-layout class="fill-height" :data-mode="state.mode">
    <v-app-bar density="compact" :height="narrowBar ? 96 : apiMode === 'v1-dev' ? 52 : undefined" :class="{ 'u-narrow-bar': narrowBar }" flat border="b" data-testid="app-bar">
      <div class="u-brand">
        <img v-if="apiMode === 'v1-dev'" :src="iconUrl" width="22" height="22" alt="" class="u-appicon" data-testid="app-icon" />
        <span class="u-subheading">{{ t("app.title") }}</span>
        <!-- v1 (#96): the development notice below the bar is the one place that says so. -->
        <v-chip v-if="apiMode !== 'v1-dev'" size="x-small" label class="ml-2" color="warning" variant="outlined" data-testid="preview-chip">{{ t("app.preview") }}</v-chip>
        <AppMenu v-if="apiMode === 'v1-dev'" class="ml-2" />
      </div>
      <template v-if="state.mode === 'normal'">
        <span class="u-appbar-sep" aria-hidden="true"></span>
        <NormalTopNav />
      </template>
      <v-spacer />
      <v-btn-toggle
        :model-value="state.mode"
        mandatory
        density="compact"
        variant="outlined"
        divided
        :color="apiMode === 'v1-dev' ? 'primary' : undefined"
        :aria-label="t('mode.label')"
        class="mr-2 u-no-shrink u-shell-mode"
        data-testid="mode-toggle"
        @update:model-value="(m: Mode) => shell.setMode(m)"
      >
        <v-btn value="normal" size="small" data-testid="mode-normal">{{ t("mode.normal") }}</v-btn>
        <v-btn value="expert" size="small" data-testid="mode-expert">{{ t("mode.expert") }}</v-btn>
      </v-btn-toggle>
      <LegacyLink :label="t('app.openLegacy')" size="small" testid="open-legacy" class="mr-2 u-no-shrink u-shell-legacy" />
    </v-app-bar>
    <ExpertSidebar v-if="state.mode === 'expert'" />
    <v-main
      :class="{ 'u-expert-main': apiMode === 'v1-dev' && state.mode === 'expert' && state.section === 'transcribe' }"
      data-testid="content" :data-section="state.section"
    >
      <v-alert type="warning" density="compact" class="ma-2" :class="{ 'u-dev-notice': apiMode === 'v1-dev' }" data-testid="preview-notice" :data-notice="notice">{{ t(notice) }}</v-alert>
      <KeepAlive :include="apiMode === 'v1-dev' ? undefined : []">
        <component
          :is="state.mode === 'expert' ? ExpertWorkspace : NormalWorkspace"
          v-if="state.section === 'transcribe'"
          :key="state.mode"
        />
      </KeepAlive>
      <SettingsPage v-if="state.section === 'settings'" />
      <!-- D2-A: the queue page exists only in the v1 shape (`--next-ui-v1`); legacy keeps the notice. -->
      <QueuePage v-else-if="state.section === 'queue' && apiMode === 'v1-dev'" />
      <ResultsPage v-else-if="state.section === 'results' && apiMode === 'v1-dev'" />
      <!-- 束F: the setup page exists only in the v1 shape; legacy keeps the notice. -->
      <section v-else-if="state.section === 'setup' && apiMode === 'v1-dev'" class="u-page u-stack" data-testid="section-setup">
        <h1 class="u-sr-only">{{ currentTitle }}</h1>
        <SetupWizard />
      </section>
      <section v-else-if="state.section !== 'transcribe'" class="u-page u-stack" :data-testid="`section-${state.section}`">
        <h1 class="u-heading">{{ currentTitle }}</h1>
        <NotMigrated :section="currentTitle" :stage="STAGE[state.section]" />
      </section>
      <RerunDialog v-if="apiMode === 'v1-dev'" />
      <ReexportDialog v-if="apiMode === 'v1-dev'" />
      <V1DeleteDialog v-if="apiMode === 'v1-dev'" />
    </v-main>
  </v-layout>
</template>

<style scoped>
.u-expert-main {
  display: flex;
  flex-direction: column;
  height: 100dvh;
}
.u-expert-main > .v-alert {
  flex: none;
}
.u-dev-notice {
  font-size: 0.82rem;
  line-height: 1.35;
}
.u-appicon {
  display: block;
  margin-inline-end: 6px;
}
.u-narrow-bar :deep(.v-toolbar__content) {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-rows: auto auto;
  align-content: center;
  row-gap: 3px;
}
.u-narrow-bar .u-brand { grid-area: 1 / 1; padding-inline-start: 8px; flex-wrap: wrap; }
.u-narrow-bar .u-shell-mode { grid-area: 1 / 2; justify-self: end; }
.u-narrow-bar :deep(.u-topnav) { grid-area: 2 / 1; padding-inline-start: 4px; }
.u-narrow-bar :deep(.u-shell-legacy) { grid-area: 2 / 2; justify-self: end; }
.u-narrow-bar .u-appbar-sep,
.u-narrow-bar :deep(.v-spacer) { display: none; }
</style>
