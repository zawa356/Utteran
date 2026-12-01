import { Store, type ReadonlyStore } from "../store";
import type { LibraryState } from "./library";

/**
 * Design Freeze port (#96, UX-013): the first-run setup shell. While the data root has never been
 * set up, the setup wizard IS the window (no page navigation, no Normal/Expert switch, Tools/Help
 * only), as in the Design Freeze prototype (iteration 4 §1/§3.1).
 *
 * "Never set up" is read from the real server state only: the common defaults (one Preset and one
 * Policy) are created by the setup's first success, so a successfully loaded, empty Preset list AND
 * empty Policy list mean the setup has not finished in this data root. Anything else — a list that
 * is still loading, failed or was truncated, or any existing Preset/Policy — is NOT first run: an
 * unknown state never locks the window into the wizard.
 *
 * The decision is taken once per page load (`pending` → `wizard` | `normal`) and then latched:
 * - `wizard` stays until the person closes the wizard (Done after success, or "Later"). The
 *   defaults created by the success therefore do not yank the Done step away.
 * - `normal` never turns into `wizard` in the same session (e.g. after deleting every Preset).
 * Closing the OS window is never prevented; after a restart the decision is taken again from the
 * server state, and the setup controller recovers an unfinished operation from the server.
 */
export type FirstRunPhase = "pending" | "wizard" | "normal";

export function decideFirstRun(library: Pick<LibraryState, "presets" | "policies">): FirstRunPhase {
  const { presets, policies } = library;
  if (presets.phase === "error" || policies.phase === "error") return "normal";
  if (presets.phase !== "done" || policies.phase !== "done") return "pending";
  if (presets.truncated || policies.truncated) return "normal";
  return presets.items.length === 0 && policies.items.length === 0 ? "wizard" : "normal";
}

export class FirstRunController {
  readonly store = new Store<{ phase: FirstRunPhase }>({ phase: "pending" });
  private readonly stop: () => void;

  constructor(library: ReadonlyStore<LibraryState>) {
    const update = (state: LibraryState) => {
      if (this.store.get().phase !== "pending") return;
      const phase = decideFirstRun(state);
      if (phase !== "pending") this.store.set({ phase });
    };
    this.stop = library.subscribe(update);
    update(library.get());
  }

  /** The person closed the first-run wizard (Done or Later): the normal shell from now on. */
  finish(): void {
    this.store.set({ phase: "normal" });
  }

  dispose(): void {
    this.stop();
  }
}
