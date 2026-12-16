<script setup lang="ts">
import { mdiFolderEditOutline, mdiFolderOutline, mdiUndoVariant } from "@mdi/js";
import { computed, nextTick, ref } from "vue";
import { useCodeText, useV1 } from "../../composables/v1";
import { checkPath, MAX_JOB_PATH_LENGTH } from "../../domain/paths";
import { resolveOutput } from "../../domain/v1/outputFolder";
import type { MessageKey } from "../../i18n";

/**
 * #96 (Design Freeze `output/OutputDirField.vue`): where the outputs of these files go — a property
 * of the FILE (B5 `FileInput.output_dir`), shown as the folder a start will actually use: the
 * file's own folder, or the common default (Settings / Expert ② common › output). "保存先を変更…"
 * opens the OS folder dialog; "パスで指定" types an absolute path; "既定に戻す" follows the default
 * again. A mixed selection shows as mixed and changes only by an explicit action.
 */
const props = defineProps<{ ids: readonly string[] }>();
const { core, inputs, form } = useV1();
const { t } = useCodeText();
const rows = computed(() => inputs.value.rows.filter((r) => props.ids.includes(r.clientFileId)));
const custom = computed(() => rows.value.filter((r) => r.output.kind === "custom"));
const mode = computed<"inherit" | "custom" | null>(() => (custom.value.length === 0 ? "inherit" : custom.value.length === rows.value.length ? "custom" : null));
const paths = computed(() => new Set(custom.value.map((r) => (r.output.kind === "custom" ? r.output.path : ""))));
const path = computed(() => (mode.value === "custom" && paths.value.size === 1 ? [...paths.value][0]! : ""));
const problem = computed(() => (mode.value === "custom" && path.value !== "" ? checkPath(path.value, "output_folder") : null));
const commonFolder = computed(() => form.value.draft.outputDir);
/** Distinct folders a start of these files would use (own folders and/or the default). */
const resolved = computed(() => rows.value.map((r) => resolveOutput(r, commonFolder.value)));
const used = computed(() => new Set(resolved.value.map((r) => r.dir)));
/** UX-029: with no common folder an inheriting file uses its own input's folder (automatic). */
const auto = computed(() => mode.value === "inherit" && resolved.value.length > 0 && resolved.value.every((r) => r.source === "input"));
const kind = computed(() => (mode.value === null || used.value.size > 1 ? "mixed" : mode.value === "custom" ? "individual" : auto.value ? "auto" : "default"));
const shown = computed(() => {
  if (kind.value === "mixed") return t("tx.output.mixedValue", { count: used.value.size });
  if (mode.value === "custom") return path.value;
  return resolved.value[0]?.dir || t("tx.output.unset");
});
const pathField = ref<{ focus: () => void } | null>(null);

async function typePath() {
  if (mode.value !== "custom") core.inputs.setRowOutput(props.ids, { kind: "custom", path: commonFolder.value || (props.ids.length === 1 ? (resolved.value[0]?.dir ?? "") : "") });
  await nextTick();
  pathField.value?.focus();
}
function setPath(value: string | null) {
  core.inputs.setRowOutput(props.ids, { kind: "custom", path: value ?? "" });
}
</script>

<template>
  <div class="u-stack" data-testid="row-output" :data-kind="kind">
    <div class="p-outdir">
      <v-icon :icon="mdiFolderOutline" size="small" aria-hidden="true" class="mt-1" />
      <div class="p-outdir__text">
        <div class="text-body-medium font-weight-medium">{{ t("tx.output.folder") }}<span class="font-weight-regular">{{ t("tx.output.kindParen", { kind: t(`tx.output.kind.${kind}` as MessageKey) }) }}</span></div>
        <div class="text-body-medium p-break" :data-testid="kind === 'mixed' ? 'row-output-mixed' : mode === 'inherit' ? 'row-output-common' : 'row-output-value'">{{ shown }}</div>
      </div>
    </div>
    <v-text-field
      v-if="mode === 'custom'"
      ref="pathField"
      :label="t('tx.output.label')"
      :model-value="path"
      :placeholder="paths.size > 1 ? t('ui3.field.mixed') : undefined"
      persistent-placeholder
      :maxlength="MAX_JOB_PATH_LENGTH + 1"
      :error-messages="problem ? [t(`tx.path.${problem}` as MessageKey)] : []"
      autocomplete="off"
      spellcheck="false"
      hide-details="auto"
      data-testid="row-output-path"
      @update:model-value="setPath"
    />
    <div class="u-row">
      <v-btn variant="outlined" :prepend-icon="mdiFolderEditOutline" :loading="inputs.picking" :disabled="inputs.picking || ids.length === 0" data-testid="row-output-pick" @click="core.inputs.pickRowOutput(ids, core.host)">
        {{ ids.length > 1 ? t("tx.output.changeMany", { count: ids.length }) : t("tx.output.change") }}
      </v-btn>
      <v-btn variant="text" :disabled="ids.length === 0" data-testid="row-output-custom" @click="typePath">{{ t("tx.output.typePath") }}</v-btn>
      <v-btn v-if="custom.length > 0" variant="text" :prepend-icon="mdiUndoVariant" data-testid="row-output-inherit" @click="core.inputs.setRowOutput(ids, { kind: 'inherit' })">{{ t("tx.output.reset") }}</v-btn>
    </div>
  </div>
</template>
