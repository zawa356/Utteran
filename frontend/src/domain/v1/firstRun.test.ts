import { describe, expect, it } from "vitest";
import { Store } from "../store";
import { decideFirstRun, FirstRunController } from "./firstRun";
import type { LibraryState } from "./library";

type Lists = Pick<LibraryState, "presets" | "policies">;
const list = (phase: "idle" | "pending" | "done" | "error", n = 0, truncated = false) =>
  ({ phase, items: Array.from({ length: n }, (_, i) => ({ id: `r${i}` })), truncated, error: null }) as unknown as LibraryState["presets"];
const lists = (presets: LibraryState["presets"], policies: LibraryState["presets"]): Lists =>
  ({ presets, policies: policies as unknown as LibraryState["policies"] });

describe("first-run shell decision (#96 UX-013)", () => {
  it("is the wizard only when both lists loaded and are empty", () => {
    expect(decideFirstRun(lists(list("done"), list("done")))).toBe("wizard");
    expect(decideFirstRun(lists(list("done", 1), list("done")))).toBe("normal");
    expect(decideFirstRun(lists(list("done"), list("done", 1)))).toBe("normal");
  });

  it("never locks into the wizard on an unknown state", () => {
    expect(decideFirstRun(lists(list("pending"), list("done")))).toBe("pending");
    expect(decideFirstRun(lists(list("idle"), list("idle")))).toBe("pending");
    expect(decideFirstRun(lists(list("error"), list("done")))).toBe("normal");
    expect(decideFirstRun(lists(list("done"), list("error")))).toBe("normal");
    expect(decideFirstRun(lists(list("done", 0, true), list("done")))).toBe("normal");
  });

  it("latches the first decision until the person closes the wizard", () => {
    const library = new Store(lists(list("pending"), list("pending")) as LibraryState);
    const first = new FirstRunController(library);
    expect(first.store.get().phase).toBe("pending");
    library.set(lists(list("done"), list("done")) as LibraryState);
    expect(first.store.get().phase).toBe("wizard");
    // The setup's success creates the defaults: the Done step stays until the person closes it.
    library.set(lists(list("done", 1), list("done", 1)) as LibraryState);
    expect(first.store.get().phase).toBe("wizard");
    first.finish();
    expect(first.store.get().phase).toBe("normal");
    library.set(lists(list("done"), list("done")) as LibraryState);
    expect(first.store.get().phase).toBe("normal");
    first.dispose();
  });

  it("does not become the wizard later in a session that started normal", () => {
    const library = new Store(lists(list("done", 1), list("done", 1)) as LibraryState);
    const first = new FirstRunController(library);
    expect(first.store.get().phase).toBe("normal");
    library.set(lists(list("done"), list("done")) as LibraryState);
    expect(first.store.get().phase).toBe("normal");
  });
});
