export { ACCENT_SWATCH, blueDark, blueLight, buildTheme, greenDark, greenLight, type Accent } from "../styles/palette";

/** Vuetify theme names registered by preview/main.ts. */
export const PREVIEW_THEMES = {
  green: { light: "greenLight", dark: "greenDark" },
  blue: { light: "blueLight", dark: "blueDark" },
} as const;

/**
 * Prototype component defaults (iteration 3, readability first): compact fields and lists, normal
 * height buttons, tabs and chips. Shared with the v1 product UI since the #96 port.
 */
export { freezeDefaults as previewDefaults } from "../styles/theme";
