import { computed, onActivated, onDeactivated, onMounted, onUnmounted } from "vue";
import { useI18n } from "../../composables/core";
import { useTranscription } from "../../composables/transcription";
import { MAX_INPUTS } from "../../domain/inputCollection";
import { checkPath } from "../../domain/paths";
import type { MessageKey } from "../../i18n";

/**
 * #96 (v1): adding inputs from the Design Freeze file card (Normal) and the Expert ① pane — the
 * native dialog, a native drop and a typed absolute path with an explicit "Add". The same
 * `InputCollection` calls as the legacy `InputAdd.vue`; paths stay in memory only.
 * The drop subscription follows the KeepAlive lifetime of the page that shows the card.
 */
export function useInputAdd() {
  const { core, list } = useTranscription();
  const { t } = useI18n();

  let unsubscribe: (() => void) | null = null;
  const retain = () => {
    unsubscribe ??= core.host.onDroppedPaths((paths) => core.inputs.acceptDrop(paths));
  };
  const release = () => {
    unsubscribe?.();
    unsubscribe = null;
  };
  onMounted(retain);
  onActivated(retain);
  onDeactivated(release);
  onUnmounted(release);

  /** In a plain browser a dropped file would replace the page; refuse it (no upload exists). */
  const refuseBrowserDrop = (event: DragEvent) => event.preventDefault();

  const typedProblem = computed(() => {
    const typed = list.value.typed;
    if (typed === "") return [];
    const problem = checkPath(typed, "input_file");
    return problem ? [t(`tx.path.${problem}` as MessageKey)] : [];
  });
  const full = computed(() => list.value.rows.length >= MAX_INPUTS);
  const canAddTyped = computed(() => list.value.typed !== "" && typedProblem.value.length === 0 && !full.value);

  /** What the last add/drop/remove did; a plain successful add needs no message (the row shows it). */
  const notice = computed(() => {
    const n = list.value.notice;
    if (!n) return null;
    switch (n.kind) {
      case "added":
        return null;
      case "duplicate":
        return { type: "info" as const, text: t("tx.list.notice.duplicate") };
      case "invalid":
        return { type: "warning" as const, text: `${t("tx.list.notice.invalid")} ${t(`tx.path.${n.problem}` as MessageKey)}` };
      case "limit":
        return { type: "warning" as const, text: t("tx.list.notice.limit", { max: n.max, requested: n.requested, room: n.room }) };
      case "drop":
        return { type: "warning" as const, text: t("tx.list.notice.drop", { added: n.added, duplicates: n.duplicates, folders: n.folders, unknown: n.unknown, invalid: n.invalid }) };
      case "removed":
        return { type: "info" as const, text: n.kept > 0 ? t("tx.list.notice.removedKept", { removed: n.removed, kept: n.kept }) : t("tx.list.notice.removed", { removed: n.removed }) };
    }
    return null;
  });
  const pickError = computed(() => (list.value.pickError === null ? null : list.value.pickError === "host_unavailable" ? t("tx.pick.hostUnavailable") : t("tx.pick.failed")));

  const pick = () => core.inputs.pick(core.host);
  /** Enter adds the typed path, except while an IME composition is open (it only confirms it). */
  function addTyped(event?: KeyboardEvent) {
    if (event?.isComposing || event?.keyCode === 229) return;
    event?.preventDefault();
    core.inputs.addTyped();
  }
  const setTyped = (value: string | null) => core.inputs.setTyped(value ?? "");

  return { list, full, typedProblem, canAddTyped, notice, pickError, pick, addTyped, setTyped, refuseBrowserDrop, max: MAX_INPUTS };
}
