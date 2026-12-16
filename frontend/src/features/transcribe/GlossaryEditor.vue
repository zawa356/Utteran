<script setup lang="ts">
import { mdiCheck, mdiExport, mdiImport, mdiUndoVariant } from "@mdi/js";
import { computed, ref } from "vue";
import { useCore, useI18n } from "../../composables/core";
import { analyzeGlossary, glossaryTxt, readGlossary } from "../../domain/v1/glossary";

/**
 * E-A glossary editor, laid out as the prototype's `settings/GlossaryEditor.vue` (#96): ONE text box,
 * one term per line; typing never changes the stored glossary, "Apply" does, and the summary says
 * beforehand what is skipped or refused. Import reads a UTF-8 TXT (≤ 1 MiB) into a preview with
 * replace/append (the prototype's import dialog content, shown inline because this editor itself
 * lives in a dialog); export downloads the APPLIED terms with the chosen line ending (not offered in
 * the embedded WebView, which blocks downloads).
 */
const props = defineProps<{ terms: readonly string[]; disabled?: boolean }>();
const emit = defineEmits<{ apply: [terms: string[]]; dirty: [dirty: boolean] }>();
const { t } = useI18n();
const { host } = useCore();
const embedded = host.blocksDownloads;
const stored = computed(() => props.terms.join("\n"));
const text = ref(stored.value);
const analysis = computed(() => analyzeGlossary(text.value));
const preview = ref<{ append: string; replace: string } | null>(null);
const mode = ref<"append" | "replace">("replace");
const proposed = computed(() => preview.value?.[mode.value] ?? "");
const importAnalysis = computed(() => analyzeGlossary(proposed.value));
const report = computed(() => preview.value ? importAnalysis.value : analysis.value);
const reading = ref(false);
const fileError = ref(false);
const newline = ref<"LF" | "CRLF">("LF");
const composing = ref(false);
const exportRequested = ref(false);
const fileInput = ref<HTMLInputElement | null>(null);
const dirty = computed(() => text.value !== stored.value);
const lines = (nums: readonly number[]) => (nums.length > 20 ? `${nums.slice(0, 20).join(", ")}…` : nums.join(", "));

function edit(value: string) {
  text.value = value;
  emit("dirty", value !== stored.value || preview.value !== null || reading.value);
}

async function importFile(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file || reading.value) return;
  reading.value = true;
  preview.value = null;
  fileError.value = false;
  edit(text.value);
  try {
    const imported = await readGlossary(file);
    preview.value = { replace: imported, append: [text.value, imported].filter(Boolean).join("\n") };
    mode.value = "replace";
  } catch {
    fileError.value = true;
  } finally {
    reading.value = false;
    edit(text.value);
  }
}

function acceptImport() {
  if (!preview.value || !importAnalysis.value.valid) return;
  const value = proposed.value;
  preview.value = null;
  edit(value);
}

function cancelImport() {
  preview.value = null;
  edit(text.value);
}

function apply() {
  if (props.disabled || composing.value || reading.value || preview.value || !analysis.value.valid) return;
  const terms = analysis.value.terms;
  text.value = terms.join("\n");
  emit("apply", terms);
  emit("dirty", false);
}

function discard() {
  edit(stored.value);
}

function download() {
  if (host.blocksDownloads) return;
  const url = URL.createObjectURL(glossaryTxt(props.terms, newline.value));
  const link = document.createElement("a");
  link.href = url;
  link.download = "glossary.txt";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  exportRequested.value = true;
}
</script>

<template>
  <section class="u-stack p-glossary" :data-dirty="dirty">
    <v-textarea
      :model-value="text" :label="t('ea.glossary')" :hint="t('ea.glossaryHint')" persistent-hint
      rows="6" max-rows="16" auto-grow autocomplete="off" spellcheck="false" :disabled="disabled || reading || preview !== null"
      class="p-glossary__text" data-testid="ea-glossary" @update:model-value="edit($event ?? '')"
      @compositionstart="composing = true" @compositionend="composing = false"
    />
    <div class="text-body-medium p-break" role="status" data-testid="ea-glossary-report">
      {{ t("ea.termCount", { count: report.terms.length }) }}
      <ul v-if="report.empty.length + report.trimmed.length + report.duplicates.length + report.long.length + report.invalid.length > 0 || report.overflow" class="p-glossary__issues">
        <li v-if="report.long.length" class="text-error">{{ t("ea.long", { lines: lines(report.long), count: report.long.length }) }}</li>
        <li v-if="report.invalid.length" class="text-error">{{ t("ea.invalid", { lines: lines(report.invalid), count: report.invalid.length }) }}</li>
        <li v-if="report.overflow" class="text-error">{{ t("ea.overflow") }}</li>
        <li v-if="report.duplicates.length">{{ t("ea.duplicates", { lines: report.duplicates.slice(0, 20).map(d => `${d.line} → ${d.first}`).join(", "), count: report.duplicates.length }) }}</li>
        <li v-if="report.empty.length">{{ t("ea.empty", { lines: lines(report.empty), count: report.empty.length }) }}</li>
        <li v-if="report.trimmed.length">{{ t("ea.trimmed", { lines: lines(report.trimmed), count: report.trimmed.length }) }}</li>
      </ul>
    </div>
    <div class="u-row">
      <v-btn color="primary" variant="tonal" :prepend-icon="mdiCheck" :disabled="disabled || composing || reading || preview !== null || !analysis.valid" data-testid="ea-glossary-apply" @click="apply">{{ t("ea.apply") }}</v-btn>
      <v-btn v-if="dirty && preview === null" variant="text" :prepend-icon="mdiUndoVariant" :disabled="disabled || reading" data-testid="ea-glossary-discard" @click="discard">{{ t("ea.discard") }}</v-btn>
      <v-spacer />
      <v-btn variant="text" :prepend-icon="mdiImport" :loading="reading" :disabled="disabled || reading" :title="t('ea.importHint')" data-testid="ea-glossary-import-open" @click="fileInput?.click()">{{ t("ea.import") }}</v-btn>
      <input ref="fileInput" type="file" accept=".txt,text/plain" class="p-sr-only" tabindex="-1" aria-hidden="true" :disabled="disabled || reading" data-testid="ea-glossary-import" @change="importFile" />
      <v-btn v-if="!embedded" variant="text" :prepend-icon="mdiExport" :disabled="disabled || terms.length === 0" data-testid="ea-glossary-export" @click="download">{{ t("ea.export") }}</v-btn>
    </div>
    <p v-if="!embedded" class="u-row text-body-medium">
      <span>{{ t("ea.newline") }}</span>
      <v-btn-toggle v-model="newline" mandatory divided variant="outlined" color="primary" density="compact" :aria-label="t('ea.newline')" data-testid="ea-glossary-newline">
        <v-btn value="LF">LF</v-btn>
        <v-btn value="CRLF">CRLF</v-btn>
      </v-btn-toggle>
    </p>
    <p v-if="dirty && preview === null" class="text-body-medium" role="status" data-testid="ea-glossary-unapplied">{{ t("ea.unapplied") }}</p>
    <p v-if="fileError" class="p-feedback text-error" role="alert" data-testid="ea-glossary-file-error">{{ t("ea.fileError") }}</p>

    <!-- Import preview (the prototype's GlossaryImportDialog content). -->
    <v-card v-if="preview" class="pa-3 u-stack" data-testid="ea-import-preview">
      <h3 class="u-subheading">{{ t("ea.importTitle") }}</h3>
      <v-radio-group v-model="mode" inline hide-details :label="t('ea.importMode')" data-testid="ea-import-mode">
        <v-radio value="replace" :label="t('ea.replace')" color="primary" />
        <v-radio value="append" :label="t('ea.append')" color="primary" />
      </v-radio-group>
      <pre class="p-log p-glossary__preview" :aria-label="t('ea.preview')">{{ proposed }}</pre>
      <p class="text-body-medium" :class="{ 'text-error': !importAnalysis.valid }">
        {{ importAnalysis.valid ? t("ea.importAfter", { count: importAnalysis.terms.length }) : t("ea.importBlocked") }}
      </p>
      <div class="u-row">
        <v-spacer />
        <v-btn variant="text" @click="cancelImport">{{ t("v1.create.back") }}</v-btn>
        <v-btn color="primary" variant="tonal" :disabled="disabled || !importAnalysis.valid" data-testid="ea-import-accept" @click="acceptImport">{{ t("ea.importDraft") }}</v-btn>
      </div>
    </v-card>
    <p v-if="embedded" class="text-body-small">{{ t("ea.embeddedExport") }}</p>
    <p v-if="exportRequested" class="text-body-small" role="status">{{ t("ea.exportRequested") }}</p>
  </section>
</template>
