import {
  mdiAlertCircleOutline, mdiCancel, mdiCheckCircleOutline, mdiClockOutline, mdiInformationOutline,
  mdiPauseCircleOutline, mdiPlayCircleOutline, mdiStopCircleOutline,
} from "@mdi/js";
import type { JobStatusV1 } from "../api/v1Resources";

/**
 * The one icon + colour table for B7 job statuses (H1-14), shared by `V1StatusChip` and
 * `JobStateChip` so the same state never looks different. Icon and label stay the primary cue,
 * the colour is the third. An unknown status gets the neutral info icon (never a guessed state).
 */
export interface StatusVisual {
  color?: string;
  icon: string;
}
export const JOB_STATUS_VISUAL: Record<JobStatusV1, StatusVisual> = {
  queued: { icon: mdiClockOutline },
  held: { icon: mdiPauseCircleOutline, color: "warning" },
  blocked: { icon: mdiAlertCircleOutline, color: "error" },
  running: { icon: mdiPlayCircleOutline, color: "primary" },
  waiting_user: { icon: mdiInformationOutline, color: "warning" },
  cancelling: { icon: mdiStopCircleOutline, color: "warning" },
  succeeded: { icon: mdiCheckCircleOutline, color: "success" },
  failed: { icon: mdiAlertCircleOutline, color: "error" },
  cancelled: { icon: mdiCancel, color: "secondary" },
  interrupted: { icon: mdiPauseCircleOutline, color: "warning" },
};
const FALLBACK: StatusVisual = { icon: mdiInformationOutline };

export function jobStatusVisual(status: string): StatusVisual {
  return Object.hasOwn(JOB_STATUS_VISUAL, status) ? JOB_STATUS_VISUAL[status as JobStatusV1] : FALLBACK;
}
