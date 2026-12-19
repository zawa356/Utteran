import type { ThemeDefinition } from "vuetify";

/** Calm, low-saturation business palette; contrast checked against WCAG AA for text. */
export const lightTheme: ThemeDefinition = {
  dark: false,
  colors: {
    background: "#f5f6f8",
    surface: "#ffffff",
    "surface-variant": "#e8eaee",
    primary: "#2f5d8a",
    secondary: "#56606b",
    error: "#b3261e",
    warning: "#8a5a00",
    info: "#2f5d8a",
    success: "#2e6b3f",
  },
};

export const darkTheme: ThemeDefinition = {
  dark: true,
  colors: {
    background: "#16181c",
    surface: "#1e2126",
    "surface-variant": "#2a2e35",
    primary: "#8db4dc",
    secondary: "#a9b2bc",
    error: "#f2b8b5",
    warning: "#e8c27a",
    info: "#8db4dc",
    success: "#9fd3ab",
  },
};

/** Compact density everywhere; Material's large cards/elevation are avoided. */
export const componentDefaults = {
  global: { density: "compact" },
  VBtn: { variant: "flat", rounded: "sm" },
  VCard: { variant: "outlined", rounded: "sm" },
  VAlert: { variant: "tonal", density: "compact" },
  VSelect: { variant: "outlined", density: "compact", hideDetails: "auto" },
  VList: { density: "compact" },
  VTextField: { variant: "outlined", density: "compact" },
} as const;

/**
 * Design Freeze defaults (iteration 3, readability first), shared by the v1 product UI and the
 * prototype (#96 port). Compact fields and lists, but buttons, tabs, chips and list items keep their
 * normal height (buttons 36 px, icon buttons 40 px), so a target is never a tiny strip.
 */
export const freezeDefaults = {
  global: { density: "compact" },
  VBtn: { variant: "flat", rounded: "sm", density: "default" },
  VCard: { variant: "outlined", rounded: "sm" },
  VAlert: { variant: "tonal", density: "compact" },
  VSelect: { variant: "outlined", density: "compact", hideDetails: "auto" },
  VList: { density: "compact" },
  VListItem: { density: "default" },
  VTextField: { variant: "outlined", density: "compact" },
  VTabs: { density: "default" },
  VChip: { density: "default", size: "small" },
} as const;

/** The v1 (`--next-ui-v1`) product UI uses the Design Freeze defaults unchanged. */
export const v1Defaults = freezeDefaults;
