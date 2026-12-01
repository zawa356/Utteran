import type { AppCore } from "../../domain/core";

/**
 * Reads the Setup page / first-run window needs (GET only; opening never probes, plans or starts):
 * the last diagnostics, the newest unfinished operation (the server is the truth after a reload)
 * and the token presence. A verification left behind by a start whose plan was discarded is not
 * this page's choice.
 */
export function bootSetup(core: AppCore): void {
  const setup = core.v1?.setup;
  if (!setup) return;
  setup.leaveScopedVerification();
  void setup.loadDiagnostics();
  void setup.recover();
  if (core.token.store.get().status === null) void core.token.load();
}
