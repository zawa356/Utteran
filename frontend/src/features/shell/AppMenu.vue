<script setup lang="ts">
import { mdiCheck, mdiMenu } from "@mdi/js";
import { computed, ref } from "vue";
import { useDisplay } from "vuetify";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { TOPNAV_FOLD_WIDTH } from "../../domain/shell";
import AboutDialog from "../settings/AboutDialog.vue";
import LogCard from "../settings/LogCard.vue";

/**
 * The application menu of the Design Freeze (iteration 3 memo #12, #96), v1 shape only. It offers
 * ONLY actions the product really has: adding files (host picker), the view mode, pane reset, the
 * setup page (with its environment diagnostics), the real log folder (LogCard), settings and an
 * About box. Repair/reset tools and a diagnostics export have no safe product contract yet.
 * A menu bar when wide, one menu button when narrow (the app bar never scrolls sideways).
 */
/** First run (#96 UX-013): the wizard is the window, so only Tools (logs) and Help stay. */
const props = defineProps<{ firstRun?: boolean }>();
const core = useCore();
const { shell } = core;
const state = useStore(shell.store);
const inputs = useStore(core.inputs.store);
const { t } = useI18n();
const display = useDisplay();
const logsOpen = ref(false);
const aboutOpen = ref(false);
const asBar = computed(() => display.width.value >= TOPNAV_FOLD_WIDTH);
const expert = computed(() => state.value.mode === "expert");

type Action = "addFile" | "modeNormal" | "modeExpert" | "resetPanes" | "setup" | "diagnostics" | "logs" | "settings" | "about";
interface Item { action: Action; title: string; checked?: boolean; disabled?: boolean }
interface Group { id: "file" | "view" | "tools" | "help"; title: string; items: Item[] }

const groups = computed<Group[]>(() => {
  const view: Item[] = [
    { action: "modeNormal", title: t("ui3.menu.viewNormal"), checked: !expert.value },
    { action: "modeExpert", title: t("ui3.menu.viewExpert"), checked: expert.value },
  ];
  if (expert.value) view.push({ action: "resetPanes", title: t("ui3.menu.resetPanes") });
  if (props.firstRun) {
    return [
      { id: "tools", title: t("ui3.menu.tools"), items: [{ action: "logs", title: t("ui3.menu.logs") }] },
      { id: "help", title: t("ui3.menu.help"), items: [{ action: "about", title: t("ui3.menu.about") }] },
    ];
  }
  return [
    { id: "file", title: t("ui3.menu.file"), items: [{ action: "addFile", title: t("ui3.menu.addFile"), disabled: inputs.value.picking }] },
    { id: "view", title: t("ui3.menu.view"), items: view },
    { id: "tools", title: t("ui3.menu.tools"), items: [
      { action: "setup", title: t("ui3.menu.setup") },
      { action: "diagnostics", title: t("ui3.menu.diagnostics") },
      { action: "logs", title: t("ui3.menu.logs") },
      { action: "settings", title: t("ui3.menu.settings") },
    ] },
    { id: "help", title: t("ui3.menu.help"), items: [{ action: "about", title: t("ui3.menu.about") }] },
  ];
});

const root = ref<HTMLElement | null>(null);
/** The opening menu item is gone once the menu closed, so focus goes back to the menu (button) itself. */
function restoreFocus() {
  const target = root.value?.querySelector<HTMLElement>('[data-testid="menu-tools"], [data-testid="menu-button"]');
  target?.focus();
}

function run(action: Action) {
  switch (action) {
    case "addFile":
      shell.navigate("transcribe");
      void core.inputs.pick(core.host);
      return;
    case "modeNormal":
      shell.setMode("normal");
      return;
    case "modeExpert":
      shell.setMode("expert");
      return;
    case "resetPanes":
      shell.navigate("transcribe");
      shell.resetPanes();
      return;
    case "setup":
      shell.navigate("setup");
      return;
    case "diagnostics":
      // The real environment check lives on the setup page (B8 diagnostics, read-only until asked).
      shell.navigate("setup");
      return;
    case "logs":
      logsOpen.value = true;
      return;
    case "about":
      aboutOpen.value = true;
      return;
    case "settings":
      shell.navigate("settings");
  }
}
</script>

<template>
  <div ref="root" class="u-appmenu" data-testid="app-menu" :data-style="asBar ? 'bar' : 'button'">
    <template v-if="asBar">
      <v-menu v-for="g in groups" :key="g.id" location="bottom start">
        <template #activator="{ props: menu }">
          <v-btn v-bind="menu" variant="text" :data-testid="`menu-${g.id}`">{{ g.title }}</v-btn>
        </template>
        <v-list :aria-label="g.title" min-width="240">
          <v-list-item v-for="item in g.items" :key="item.action" :title="item.title" :disabled="item.disabled" :role="item.checked !== undefined ? 'menuitemradio' : undefined" :aria-checked="item.checked" :data-testid="`menu-item-${item.action}`" @click="run(item.action)">
            <template v-if="item.checked !== undefined" #prepend><v-icon :icon="mdiCheck" :style="{ visibility: item.checked ? 'visible' : 'hidden' }" aria-hidden="true" /></template>
          </v-list-item>
        </v-list>
      </v-menu>
    </template>
    <v-menu v-else location="bottom start">
      <template #activator="{ props: menu }">
        <v-btn v-bind="menu" variant="text" :icon="mdiMenu" density="comfortable" :aria-label="t('ui3.menu.label')" data-testid="menu-button" />
      </template>
      <v-list :aria-label="t('ui3.menu.label')" min-width="260" max-height="70vh">
        <template v-for="(g, gi) in groups" :key="g.id">
          <v-divider v-if="gi > 0" />
          <v-list-subheader>{{ g.title }}</v-list-subheader>
          <v-list-item v-for="item in g.items" :key="item.action" :title="item.title" :disabled="item.disabled" :role="item.checked !== undefined ? 'menuitemradio' : undefined" :aria-checked="item.checked" :data-testid="`menu-item-${item.action}`" @click="run(item.action)">
            <template v-if="item.checked !== undefined" #prepend><v-icon :icon="mdiCheck" :style="{ visibility: item.checked ? 'visible' : 'hidden' }" aria-hidden="true" /></template>
          </v-list-item>
        </template>
      </v-list>
    </v-menu>
    <v-dialog v-model="logsOpen" max-width="640" scrollable :aria-label="t('ui3.menu.logs')" data-testid="menu-logs-dialog" @after-leave="restoreFocus">
      <LogCard dialog>
        <template #actions><v-btn variant="text" data-testid="menu-logs-close" @click="logsOpen = false">{{ t("common.close") }}</v-btn></template>
      </LogCard>
    </v-dialog>
    <AboutDialog v-model="aboutOpen" />
  </div>
</template>

<style scoped>
.u-appmenu {
  display: flex;
  align-items: center;
  flex: none;
}
.u-appmenu :deep(.v-btn) {
  letter-spacing: normal;
}
</style>
