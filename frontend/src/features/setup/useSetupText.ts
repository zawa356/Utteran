import type { ProfileKind, SetupOperation, SetupPlan, StepProgressView } from "../../api/setup";
import { useI18n } from "../../composables/core";
import type { MessageKey } from "../../i18n";
import { ja } from "../../i18n/ja";

/**
 * #96 Setup port: the short, natural labels shared by the setup pages (UX-023/025). Codes from the
 * server are translated when a text exists; an unknown code stays visible as itself (never hidden,
 * never guessed). Internal ids, reasons and evidence stay in the folded details.
 */
export function useSetupText() {
  const { t, language } = useI18n();
  const known = (key: string): MessageKey | null => (key in ja ? (key as MessageKey) : null);
  /** `prefix.code` when it exists, otherwise the visible "unclassified (code)" text. */
  const code = (prefix: string, value: string | null | undefined, fallback: MessageKey = "fs.code.other"): string =>
    value ? t(known(`${prefix}.${value}`) ?? fallback, { code: value }) : "";
  const profileName = (profile: ProfileKind | string | null | undefined): string => (profile ? code("fs.profile", profile, "fs.code.raw") : "");

  /** A model/asset reference (`backend:id`) as a person reads it. */
  function assetName(ref: string | null | undefined): string {
    if (!ref) return "";
    const [backend, ...rest] = ref.split(":");
    const id = rest.join(":") || ref;
    if (backend === "pyannote") return t("fs.asset.diarization");
    if (backend === "whisper-cpp-vad") return t("fs.asset.vad");
    return id;
  }
  /** A plan/operation step: short name plus its target where the target names a model. */
  function stepName(kind: string, target: string | null | undefined): string {
    if (kind === "model_download" && target) return t("fs.stepFor.model_download", { name: assetName(target) });
    if (kind === "ir_build" && target) return t("fs.stepFor.ir_build", { name: assetName(target) });
    return code("fs.step", kind);
  }
  /** Status only (UX-023): a reused step says "reused"; the reason itself is in the details. */
  function stepStatus(step: Pick<StepProgressView, "status" | "reasonCode">): string {
    if (step.status === "skipped") {
      if (step.reasonCode === "validated_reuse") return t("fs.stepStatus.reused");
      if (step.reasonCode === "not_required") return t("fs.stepStatus.notRequired");
    }
    return code("fs.stepStatus", step.status);
  }
  /** Target of an operation step, from the plan it was started from (null when not known here). */
  function stepTarget(op: SetupOperation, plan: SetupPlan | null, stepId: string): string | null {
    if (!plan || plan.id !== op.planId) return null;
    return plan.steps.find((s) => s.id === stepId)?.target ?? null;
  }
  function bytes(value: number | null | undefined): string {
    if (value === null || value === undefined) return "";
    const gb = value / 1024 ** 3;
    return gb >= 1 ? t("fs.size.gb", { n: gb.toFixed(1) }) : t("fs.size.mb", { n: Math.max(1, Math.round(value / 1024 ** 2)) });
  }
  const tri = (value: boolean | null | undefined) => (value === true ? t("fs.tri.yes") : value === false ? t("fs.tri.no") : t("fs.tri.unknown"));
  const time = (iso: string | null | undefined) => {
    if (!iso) return "";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(language.value === "ja" ? "ja-JP" : "en-US");
  };
  return { t, known, code, profileName, assetName, stepName, stepStatus, stepTarget, bytes, tri, time };
}
