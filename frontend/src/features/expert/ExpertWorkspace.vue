<script setup lang="ts">
import { isV1 } from "../../domain/v1/apiMode";
import { mdiCheck } from "@mdi/js";
import { computed, nextTick, onActivated, onDeactivated, onUnmounted, useTemplateRef, watch } from "vue";
import ResizeHandle from "../../components/ResizeHandle.vue";
import { HANDLE_PX, paneRange, resolvePanes } from "../../domain/paneLayout";
import { useContentWidth } from "../../composables/useContentWidth";
import { useCore, useI18n } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import type { ExpertPane } from "../../domain/shell";
import EnvironmentPanel from "../environment/EnvironmentPanel.vue";
import BatchPanel from "../transcribe/BatchPanel.vue";
import InputList from "../transcribe/InputList.vue";
import InputOverrides from "../transcribe/InputOverrides.vue";
import TranscribeJob from "../transcribe/TranscribeJob.vue";
import TranscribeOptions from "../transcribe/TranscribeOptions.vue";
import WorksetBar from "../transcribe/WorksetBar.vue";
import ExpertInputsPane from "./ExpertInputsPane.vue";
import ExpertInspector from "./ExpertInspector.vue";
import ExpertQueuePane from "./ExpertQueuePane.vue";

const core = useCore();
const { shell, apiMode } = core;
const v1 = isV1(apiMode);
const state = useStore(shell.store);
const { t } = useI18n();
const order: ExpertPane[] = ["inputs", "inspector", "queue"];
const area = useTemplateRef("area");
const areaWidth = useContentWidth(area, v1);
const widths = computed(() => resolvePanes(areaWidth.value, state.value.paneRatios));
const columns = computed(() => widths.value.columns);

const gridStyle = computed(() => {
  const w = widths.value;
  if (w.columns === 3) return { gridTemplateColumns: `${w.inputs}px ${HANDLE_PX}px minmax(0, 1fr) ${HANDLE_PX}px ${w.queue}px` };
  if (w.columns === 2) return { gridTemplateColumns: `${w.inputs}px ${HANDLE_PX}px minmax(0, 1fr)` };
  return { gridTemplateColumns: "minmax(0, 1fr)" };
});

const range = (pane: "inputs" | "queue") => paneRange(areaWidth.value, state.value.paneRatios, pane);
const selected = computed(() => v1 && columns.value === 2 ? state.value.expertRightPane : state.value.expertPane);
const title = (pane: ExpertPane) => {
  if (v1 && pane === "inputs") return t("expert.paneInputs");
  if (v1 && pane === "queue") return t("expert.paneQueue");
  return t(`expert.${pane}`);
};
const panes = computed(() => (v1 && columns.value === 2 ? order.slice(1) : order).map((value) => ({
  value, title: v1 ? `${order.indexOf(value) + 1} ${title(value)}` : title(value),
})));
const visible = (pane: ExpertPane) => !v1 || columns.value === 3 || (columns.value === 2 && pane === "inputs") || selected.value === pane;
const current = (pane: ExpertPane) => ({ "u-pane": true, "u-pane--current": state.value.expertPane === pane });

const node = (pane: ExpertPane) => area.value?.querySelector<HTMLElement>(`[data-pane="${pane}"]`);
const focusedPane = () => order.find((pane) => node(pane)?.contains(document.activeElement));

async function moveFocus(pane: ExpertPane) {
  shell.showPane(pane);
  await nextTick();
  node(pane)?.focus({ preventScroll: true });
}

function cyclePane(event: KeyboardEvent) {
  if (event.key !== "F6" || event.altKey || event.ctrlKey || event.metaKey || event.isComposing || event.keyCode === 229) return;
  if (document.activeElement?.closest('[role="dialog"], [role="listbox"], [role="menu"]')) return;
  event.preventDefault();
  const from = order.indexOf(focusedPane() ?? selected.value);
  void moveFocus(order[(from + (event.shiftKey ? 2 : 1)) % order.length]!);
}

if (v1) {
  onActivated(() => window.addEventListener("keydown", cyclePane));
  const detach = () => window.removeEventListener("keydown", cyclePane);
  onDeactivated(detach);
  onUnmounted(detach);

  // During a responsive change preserve the pane containing keyboard focus.
  watch(columns, () => {
    const pane = focusedPane();
    if (pane && !visible(pane)) void moveFocus(pane);
  });
}
</script>

<template>
  <!-- v1 (#96 port, prototype `expert/ExpertLayout.vue`): ① files | ② settings | ③ submit & short queue. -->
  <div v-if="v1" class="p-expert" :class="`p-expert--cols-${columns}`" :data-columns="columns" data-testid="expert-workspace">
    <h1 class="p-sr-only">{{ t("transcribe.title") }}</h1>
    <WorksetBar compact class="u-expert-ws" />
    <v-btn-toggle
      v-if="columns < 3"
      class="mb-2 p-expert__switch u-pane-switch"
      :class="{ 'p-expert__switch--right': columns === 2 }"
      :model-value="selected"
      mandatory
      density="compact"
      variant="outlined"
      divided
      color="primary"
      :aria-label="t('expert.paneSwitcher')"
      data-testid="expert-pane-switch"
      @update:model-value="(v: ExpertPane) => shell.showPane(v)"
    >
      <v-btn v-for="p in panes" :key="p.value" :value="p.value" :prepend-icon="selected === p.value ? mdiCheck : undefined" :aria-pressed="selected === p.value" :data-testid="`pane-switch-${p.value}`">{{ p.title }}</v-btn>
    </v-btn-toggle>
    <div ref="area" class="p-expert__panes" :style="gridStyle" data-testid="expert-panes">
      <section v-show="visible('inputs')" id="u-pane-inputs" class="p-pane" data-pane="inputs" tabindex="-1" aria-labelledby="pane-inputs-heading" data-testid="pane-inputs">
        <ExpertInputsPane />
      </section>
      <ResizeHandle
        v-if="columns > 1"
        :value="widths.inputs"
        :min="range('inputs').min"
        :max="range('inputs').max"
        :label="t('expert.resizeInputs')"
        controls="u-pane-inputs"
        testid="resize-inputs"
        @resize="(px) => shell.resizePane('inputs', px, areaWidth)"
        @reset="shell.resetPanes()"
      />
      <section v-show="visible('inspector')" id="u-pane-inspector" class="p-pane" data-pane="inspector" tabindex="-1" aria-labelledby="pane-inspector-heading" data-testid="pane-inspector">
        <ExpertInspector />
      </section>
      <ResizeHandle
        v-if="columns === 3"
        :value="widths.queue"
        :min="range('queue').min"
        :max="range('queue').max"
        :label="t('expert.resizeQueue')"
        controls="u-pane-queue"
        testid="resize-queue"
        invert
        @resize="(px) => shell.resizePane('queue', px, areaWidth)"
        @reset="shell.resetPanes()"
      />
      <section v-show="visible('queue')" id="u-pane-queue" class="p-pane p-pane--queue" data-pane="queue" tabindex="-1" aria-labelledby="pane-queue-heading" data-testid="pane-queue">
        <ExpertQueuePane />
      </section>
    </div>
  </div>
  <!-- Legacy `--next-ui` shape: unchanged. -->
  <div v-else class="u-expert-legacy" data-testid="expert-workspace">
    <v-btn-toggle
      class="u-pane-switch"
      :model-value="selected"
      density="compact"
      variant="outlined"
      divided
      color="primary"
      mandatory
      :aria-label="t('expert.paneSwitcher')"
      data-testid="expert-pane-switch"
      @update:model-value="(v: ExpertPane) => shell.showPane(v)"
    >
      <v-btn v-for="p in panes" :key="p.value" :value="p.value" size="small" :data-testid="`pane-switch-${p.value}`">{{ p.title }}</v-btn>
    </v-btn-toggle>
    <div ref="area" class="u-panes" data-testid="expert-panes">
      <section id="u-pane-inputs" :class="current('inputs')" data-pane="inputs" :aria-label="title('inputs')" data-testid="pane-inputs">
        <v-card class="pa-3"><InputList /></v-card>
      </section>
      <section id="u-pane-inspector" :class="current('inspector')" data-pane="inspector" :aria-label="title('inspector')" data-testid="pane-inspector">
        <v-card class="pa-3"><InputOverrides /></v-card>
        <v-card class="pa-3 mt-3"><TranscribeOptions /></v-card>
        <v-card class="pa-3 mt-3"><EnvironmentPanel detail /></v-card>
      </section>
      <section id="u-pane-queue" :class="current('queue')" data-pane="queue" :aria-label="title('queue')" data-testid="pane-queue">
        <v-card class="pa-3"><BatchPanel /></v-card>
        <v-card class="pa-3 mt-3 u-stack">
          <v-alert type="info" density="compact">{{ t("expert.queueNotMigrated") }}</v-alert>
          <TranscribeJob />
        </v-card>
      </section>
    </div>
  </div>
</template>

<style scoped>
.u-expert-ws {
  flex: none;
  margin-bottom: 8px;
}
.p-expert .u-pane-switch {
  height: auto;
  flex-wrap: wrap;
  max-width: 100%;
}
.p-expert .u-pane-switch :deep(.v-btn) {
  padding-inline: 8px;
}
/* The shown pane reads at a glance (check + fill); focus stays a separate outline. */
.p-expert .u-pane-switch :deep(.v-btn--active) {
  background: rgba(var(--v-theme-primary), 0.16);
  font-weight: 600;
}
.p-expert .u-pane-switch :deep(.v-btn:focus-visible) {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: -4px;
}
.p-pane:focus-visible {
  outline-offset: -2px;
}
</style>
