<script setup lang="ts">
import { isV1 } from "../../domain/v1/apiMode";
import { mdiAlertOutline } from "@mdi/js";
import { computed } from "vue";
import { useDisplay } from "vuetify";
import LegacyLink from "../../components/LegacyLink.vue";
import NotMigrated from "../../components/NotMigrated.vue";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { type Mode, previewNoticeKey, type SectionId } from "../../domain/shell";
import ExpertWorkspace from "../expert/ExpertWorkspace.vue";
import SettingsPage from "../settings/SettingsPage.vue";
import SetupPage from "../setup/SetupPage.vue";
import SetupWizard from "../setup/SetupWizard.vue";
import NormalWorkspace from "../workspace/NormalWorkspace.vue";
import ModelsPage from "../models/ModelsPage.vue";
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
const narrowBar = computed(() => isV1(apiMode) && display.width.value < 540);
const notice = previewNoticeKey(apiMode);
const state = useStore(shell.store);
const { t } = useI18n();

// Where each un-migrated area is planned (queue: bundle D2 — v1 has the D2-A page, legacy keeps this notice; results: D3).
const STAGE: Partial<Record<SectionId, string>> = { results: "UI-3 D3", models: "UI-3 S4", queue: "UI-3 D2", setup: "UI-3 S4 / S5" };
const currentTitle = computed(() => t(`section.${state.value.section}`));

/*
 * #96 Design Freeze port (v1 only): the prototype's shell (PreviewShell.vue). While the data root
 * has never been set up (FirstRunController, from the real Preset/Policy lists) the setup wizard is
 * the whole window: no page navigation, no mode switch, Tools/Help only (UX-013). No link to the old
 * screens in the v1 shape (UX-027); the legacy `--next-ui` shape below is unchanged.
 */
const core = useCore();
const firstRunState = core.v1 ? useStore(core.v1.firstRun.store) : null;
const firstRunPhase = computed(() => firstRunState?.value.phase ?? "normal");
const firstRun = computed(() => firstRunPhase.value === "wizard");
const deciding = computed(() => firstRunPhase.value === "pending");
const expertFill = computed(() => state.value.mode === "expert" && state.value.section === "transcribe" && !firstRun.value);
function closeFirstRun(): void {
  core.v1?.firstRun.finish();
  shell.navigate("transcribe");
}
</script>

<template>
  <!-- v1 (`--next-ui-v1`): the Design Freeze shell (#96 port). -->
  <v-layout v-if="isV1(apiMode)" class="fill-height" :data-mode="state.mode" :data-first-run="firstRunPhase">
    <v-app-bar density="compact" :height="narrowBar && !firstRun ? 96 : 52" :class="{ 'u-narrow-bar': narrowBar && !firstRun }" flat border="b" data-testid="app-bar">
      <div class="p-brand u-brand" data-testid="brand">
        <img :src="iconUrl" width="22" height="22" alt="" class="p-appicon u-appicon" data-testid="app-icon" />
        <span>{{ t("app.title") }}</span>
      </div>
      <AppMenu :first-run="firstRun || deciding" />
      <template v-if="state.mode === 'normal' && !firstRun && !deciding">
        <span class="p-appbar-sep u-appbar-sep" aria-hidden="true"></span>
        <NormalTopNav />
      </template>
      <v-spacer />
      <v-btn-toggle
        v-if="!firstRun && !deciding"
        :model-value="state.mode"
        mandatory
        density="compact"
        variant="outlined"
        divided
        color="primary"
        :aria-label="t('mode.label')"
        class="mr-2 u-no-shrink u-shell-mode"
        data-testid="mode-toggle"
        @update:model-value="(m: Mode) => shell.setMode(m)"
      >
        <v-btn value="normal" :aria-pressed="state.mode === 'normal'" data-testid="mode-normal">{{ t("mode.normal") }}</v-btn>
        <v-btn value="expert" :aria-pressed="state.mode === 'expert'" data-testid="mode-expert">{{ t("mode.expert") }}</v-btn>
      </v-btn-toggle>
    </v-app-bar>
    <ExpertSidebar v-if="state.mode === 'expert' && !firstRun && !deciding" />
    <v-main>
      <div class="p-main">
        <!-- The one development notice (a quiet line, like the prototype banner). -->
        <div v-if="notice" class="p-banner" role="note" data-testid="preview-notice" :data-notice="notice">
          <v-icon :icon="mdiAlertOutline" size="small" color="warning" aria-hidden="true" />
          <span>{{ t(notice) }}</span>
        </div>
        <div class="p-content" :class="{ 'p-content--fill': expertFill }" data-testid="content" :data-section="firstRun ? 'first-run' : state.section">
          <v-progress-linear v-if="deciding" indeterminate color="primary" :aria-label="t('ui3.firstRun.checking')" data-testid="first-run-pending" />
          <SetupWizard v-else-if="firstRun" first-run @close="closeFirstRun" />
          <template v-else>
            <KeepAlive>
              <component :is="state.mode === 'expert' ? ExpertWorkspace : NormalWorkspace" v-if="state.section === 'transcribe'" :key="state.mode" />
            </KeepAlive>
            <SettingsPage v-if="state.section === 'settings'" />
            <QueuePage v-else-if="state.section === 'queue'" />
            <ResultsPage v-else-if="state.section === 'results'" />
            <ModelsPage v-else-if="state.section === 'models'" />
            <SetupPage v-else-if="state.section === 'setup'" />
          </template>
        </div>
      </div>
      <RerunDialog />
      <ReexportDialog />
      <V1DeleteDialog />
    </v-main>
  </v-layout>
  <!-- Legacy `--next-ui` shape: unchanged. -->
  <v-layout v-else class="fill-height" :data-mode="state.mode">
    <v-app-bar density="compact" flat border="b" data-testid="app-bar">
      <div class="u-brand">
        <span class="u-subheading">{{ t("app.title") }}</span>
        <v-chip size="x-small" label class="ml-2" color="warning" variant="outlined" data-testid="preview-chip">{{ t("app.preview") }}</v-chip>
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
    <v-main data-testid="content" :data-section="state.section">
      <v-alert v-if="notice" type="warning" density="compact" class="ma-2" data-testid="preview-notice" :data-notice="notice">{{ t(notice) }}</v-alert>
      <KeepAlive :include="[]">
        <component
          :is="state.mode === 'expert' ? ExpertWorkspace : NormalWorkspace"
          v-if="state.section === 'transcribe'"
          :key="state.mode"
        />
      </KeepAlive>
      <SettingsPage v-if="state.section === 'settings'" />
      <!-- Queue, results and setup pages exist only in the v1 shape; legacy keeps the notice. -->
      <section v-else-if="state.section !== 'transcribe'" class="u-page u-stack" :data-testid="`section-${state.section}`">
        <h1 class="u-heading">{{ currentTitle }}</h1>
        <NotMigrated :section="currentTitle" :stage="STAGE[state.section]" />
      </section>
    </v-main>
  </v-layout>
</template>

<style scoped>
.u-appicon {
  display: block;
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
.u-narrow-bar .u-appbar-sep,
.u-narrow-bar :deep(.v-spacer) { display: none; }
</style>
