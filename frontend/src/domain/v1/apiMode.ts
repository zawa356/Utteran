/**
 * Which API the Vue UI may use, as the *server* wrote it into `/next/` (`utteran_gui.next_ui`):
 * `<meta name="utteran-api-mode" content="legacy|v1-dev|v1">`. Only the exact words `v1-dev`
 * (development `--next-ui-v1`) and `v1` (0.2.0 default start, the product) enable the v1 path;
 * both use the same `/api/v1` client. A missing tag, a leftover placeholder or any other value
 * stays `legacy`. Nothing in the URL, browser storage or the UI can switch it.
 */
export type ApiMode = "legacy" | "v1-dev" | "v1";

export function apiModeFrom(content: string | null | undefined): ApiMode {
  return content === "v1-dev" || content === "v1" ? content : "legacy";
}

/** The v1 shape (B5-B9 API, Design Freeze shell), in development or product. */
export function isV1(mode: ApiMode): boolean {
  return mode === "v1-dev" || mode === "v1";
}

export function readApiMode(doc: Pick<Document, "querySelectorAll">): ApiMode {
  const tags = doc.querySelectorAll<HTMLMetaElement>('meta[name="utteran-api-mode"]');
  // Exactly one tag, as the server renders it; duplicates are not trusted.
  if (tags.length !== 1) return "legacy";
  return apiModeFrom(tags[0]!.getAttribute("content"));
}
