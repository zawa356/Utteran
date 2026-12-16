import type { ProfileKind, SetupOperation, SetupPlan, StepProgressView } from "../../api/setup";
import { useI18n } from "../../composables/core";
import type { MessageKey } from "../../i18n";
import { ja } from "../../i18n/ja";

const pad = (n: number) => String(n).padStart(2, "0");

/**
 * Local time with its UTC offset, e.g. `2026-12-16 10:00 (UTC+09:00)` (UX-031/032): GUI logs are
 * UTC, so a person can correlate a shown time with a log line. Unparseable input is shown as is.
 */
export function formatLocalWithUtcOffset(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const off = -d.getTimezoneOffset();
  const abs = Math.abs(off);
  const zone = `UTC${off < 0 ? "-" : "+"}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())} (${zone})`;
}

/**
 * #96 Setup port: the short, natural labels shared by the setup pages (UX-023/025). Codes from the
 * server are translated when a text exists; an unknown code stays visible as itself (never hidden,
 * never guessed). Internal ids, reasons and evidence stay in the folded details.
 */
export function useSetupText() {
  const { t } = useI18n();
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
  const time = (iso: string | null | undefined) => (iso ? formatLocalWithUtcOffset(iso) : "");
  /**
   * Which memory a device's budget is about (UX-019/025/031/032). Only what the contract states:
   * a CPU run is bounded by system RAM, CUDA by the card's VRAM; "gpu"/"npu"/unknown do not say
   * whether the memory is dedicated or shared, so no kind is invented for them.
   */
  const memoryLabel = (device: string | null | undefined) => (device === "cpu" ? t("fs.mem.ram") : device === "cuda" ? t("fs.mem.vram") : t("fs.mem.unknown"));
  return { t, known, code, profileName, assetName, stepName, stepStatus, stepTarget, bytes, tri, time, memoryLabel };
}
