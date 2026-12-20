import type { InputRow } from "../inputCollection";
import { checkPath } from "../paths";

/**
 * UX-029 / H1-10 (v1 only): the effective output folder of one input row.
 *
 * Precedence: explicit per-file > explicit common (a typed/picked folder or the saved setting) >
 * the input's own parent folder. The folder is resolved here and sent explicitly as
 * `output_dir`, so the server's path validation / overwrite prevention and the immutable job
 * snapshot see the concrete folder. The legacy (non-v1) flow never uses this.
 */
export type OutputSource = "row" | "common" | "input" | "none";

/**
 * The folder part of an absolute input path, otherwise unchanged (no normalisation). A Windows
 * path (drive letter or UNC) is cut at the last `\` or `/`; a POSIX path only at the last `/`,
 * because `\` is an ordinary file-name character there (owner review P2). `null` when it is not
 * knowable (relative / folder-like / unusable path).
 */
export function parentFolder(inputPath: string): string | null {
  if (checkPath(inputPath, "input_file") !== null) return null;
  const windows = /^[A-Za-z]:[\\/]/.test(inputPath) || /^[\\/]{2}[^\\/]/.test(inputPath);
  const cut = windows ? Math.max(inputPath.lastIndexOf("\\"), inputPath.lastIndexOf("/")) : inputPath.lastIndexOf("/");
  if (cut < 0) return null;
  let parent = inputPath.slice(0, cut);
  // Roots keep their separator: `/a.wav` -> `/`, `C:\a.wav` -> `C:\`.
  if (parent === "" && inputPath.startsWith("/")) parent = "/";
  else if (/^[A-Za-z]:$/.test(parent)) parent = inputPath.slice(0, cut + 1);
  return checkPath(parent, "output_folder") === null ? parent : null;
}

export function resolveOutput(row: Pick<InputRow, "inputPath" | "output">, commonDir: string): { dir: string; source: OutputSource } {
  if (row.output.kind === "custom") return { dir: row.output.path, source: "row" };
  if (commonDir !== "") return { dir: commonDir, source: "common" };
  const parent = parentFolder(row.inputPath);
  return parent === null ? { dir: "", source: "none" } : { dir: parent, source: "input" };
}
