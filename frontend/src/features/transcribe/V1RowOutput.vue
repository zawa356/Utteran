<script setup lang="ts">
import { computed } from "vue";
import { useCodeText, useV1 } from "../../composables/v1";
import { checkPath, MAX_JOB_PATH_LENGTH } from "../../domain/paths";
import type { MessageKey } from "../../i18n";

/**
 * #96: the output folder of the selected files (Expert) — the common folder or their own. A
 * mixed selection shows as mixed until a choice is made; every change applies at once.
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

function setMode(next: "inherit" | "custom" | null) {
  if (next === "inherit") core.inputs.setRowOutput(props.ids, { kind: "inherit" });
  if (next === "custom" && mode.value !== "custom") core.inputs.setRowOutput(props.ids, { kind: "custom", path: commonFolder.value || "" });
}
function setPath(value: string) {
  core.inputs.setRowOutput(props.ids, { kind: "custom", path: value ?? "" });
}
</script>

<template>
  <fieldset class="u-fieldset u-field" data-testid="row-output">
    <legend class="u-field__label">{{ t("tx.output.title") }}</legend>
    <v-radio-group :model-value="mode" inline hide-details density="compact" @update:model-value="(v: unknown) => setMode(v as 'inherit' | 'custom' | null)">
      <v-radio :label="t('ui3.output.common')" value="inherit" data-testid="row-output-inherit" />
      <v-radio :label="t('ui3.output.own')" value="custom" data-testid="row-output-custom" />
    </v-radio-group>
    <p v-if="mode === null" class="text-caption" data-testid="row-output-mixed">{{ t("ui3.field.mixed") }}</p>
    <p v-else-if="mode === 'inherit'" class="text-body-2 u-path" data-testid="row-output-common">{{ commonFolder || t("tx.output.noDefault") }}</p>
    <div v-else class="u-row u-row--field">
      <v-text-field
        :label="t('tx.output.label')"
        :model-value="path"
        :placeholder="paths.size > 1 ? t('ui3.field.mixed') : undefined"
        persistent-placeholder
        :maxlength="MAX_JOB_PATH_LENGTH + 1"
        :error-messages="problem ? [t(`tx.path.${problem}` as MessageKey)] : []"
        density="compact"
        autocomplete="off"
        spellcheck="false"
        hide-details="auto"
        data-testid="row-output-path"
        @update:model-value="setPath"
      />
      <v-btn variant="outlined" class="u-field-btn" :loading="inputs.picking" :disabled="inputs.picking" data-testid="row-output-pick" @click="core.inputs.pickRowOutput(ids, core.host)">{{ t("tx.output.pick") }}</v-btn>
    </div>
  </fieldset>
</template>
