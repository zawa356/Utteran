<script setup lang="ts">
import { mdiWrenchOutline } from "@mdi/js";
import { useCore, useI18n } from "../../composables/core";

/**
 * #96 port (v1): the Design Freeze keeps the model page for later (LaterSection, UI-3 S4). The
 * product has no model list/delete contract yet (G-01), so this page says so in one line and offers
 * the real path for adding models (the setup). No link to the old screens (UX-027).
 */
const { shell } = useCore();
const { t } = useI18n();
</script>

<template>
  <section class="u-page u-stack" aria-labelledby="models-heading" data-testid="section-models">
    <h1 id="models-heading" class="u-heading">{{ t("section.models") }}</h1>
    <v-alert type="info" :title="t('ui3.models.title')" data-testid="later-notice">
      <p>{{ t("ui3.models.body") }}</p>
    </v-alert>
    <div class="u-row">
      <v-btn variant="tonal" color="primary" :prepend-icon="mdiWrenchOutline" data-testid="models-open-setup" @click="shell.navigate('setup')">{{ t("ui3.models.openSetup") }}</v-btn>
    </div>
  </section>
</template>
