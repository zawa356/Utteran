<script setup lang="ts">
import iconUrl from "../../assets/utteran.svg";
import { useI18n } from "../../composables/core";

/**
 * "About Utteran" (#96 port of the prototype's `dialogs/AboutView.vue`): icon, name, licence and the
 * official repository as plain text. No version is shown (the page has no trusted source for it) and
 * no link is opened (external launch stays blocked in the app). Mount: `<AboutDialog v-model="open" />`.
 */
const open = defineModel<boolean>({ required: true });
const { t } = useI18n();
const REPOSITORY = "https://github.com/zawa356/Utteran";
</script>

<template>
  <v-dialog v-model="open" max-width="480" :aria-label="t('ui3.menu.about')" data-testid="menu-about-dialog">
    <v-card variant="elevated" :title="t('ui3.menu.about')" data-testid="about-view">
      <v-card-text class="u-stack">
        <div class="u-row">
          <img :src="iconUrl" width="48" height="48" alt="" />
          <span class="text-h6 font-weight-bold">{{ t("app.title") }}</span>
        </div>
        <p class="text-body-medium">{{ t("ui3.about.body") }}</p>
        <dl class="p-dl text-body-medium" data-testid="about-facts">
          <dt>{{ t("ui3.about.licenseLabel") }}</dt>
          <dd>{{ t("ui3.about.licenseValue") }}</dd>
          <dt>{{ t("ui3.about.repository") }}</dt>
          <dd class="p-break" data-testid="menu-about-repository">{{ REPOSITORY }}</dd>
        </dl>
      </v-card-text>
      <v-card-actions><v-spacer /><v-btn variant="text" data-testid="menu-about-close" @click="open = false">{{ t("common.close") }}</v-btn></v-card-actions>
    </v-card>
  </v-dialog>
</template>
