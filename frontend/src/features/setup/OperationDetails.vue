<script setup lang="ts">
import { computed } from "vue";
import type { SetupOperation } from "../../api/setup";
import { useCore } from "../../composables/core";
import { useStore } from "../../composables/useStore";
import { useSetupText } from "./useSetupText";

/**
 * UX-019/022: the debugging view of one setup operation, folded under "Details": operation, plan
 * and attempt ids, status and reason codes, times, and every step with its id, kind, target, status,
 * reason and evidence. Values the operation does not carry are not shown (never guessed).
 */
const props = defineProps<{ op: SetupOperation }>();
const core = useCore();
const setup = core.v1!.setup;
const state = useStore(setup.store);
const planMissing = computed(() => state.value.operationPlan.id === props.op.planId && state.value.operationPlan.phase === "error");
const { t, stepName, stepStatus, stepTarget, time } = useSetupText();
// #103 P2-1: after a reload the reviewed plan is gone; the operation's own plan is read for display.
const plan = computed(() => {
  void state.value;
  return setup.planFor(props.op);
});
const rows = computed(() => props.op.steps.map((s) => ({ ...s, target: stepTarget(props.op, plan.value, s.stepId) })));
</script>

<template>
  <details class="u-more" data-testid="fsetup-op-details">
    <summary>{{ t("fs.detail.stepsTitle") }}</summary>
    <div>
      <dl class="p-dl text-body-medium">
        <dt>{{ t("fs.detail.operation") }}</dt>
        <dd><code>{{ op.id }}</code> · r{{ op.revision }}</dd>
        <dt>{{ t("fs.detail.plan") }}</dt>
        <dd><code>{{ op.planId }}</code></dd>
        <dt>{{ t("fs.detail.status") }}</dt>
        <dd><code>{{ op.status }} · {{ op.reasonCode }}<template v-if="op.waitingReason"> · {{ op.waitingReason }}</template><template v-if="op.held"> · held</template></code></dd>
        <template v-if="op.error">
          <dt>{{ t("fs.detail.error") }}</dt>
          <dd><code>{{ op.error.code }}<template v-if="op.error.stepId"> · {{ op.error.stepId }}</template></code></dd>
        </template>
        <template v-if="op.recoveryRequired">
          <dt>{{ t("fs.detail.recovery") }}</dt>
          <dd><code>{{ op.recoveryRequired }}</code></dd>
        </template>
        <template v-if="op.attempts.length">
          <dt>{{ t("fs.detail.attempts") }}</dt>
          <dd><code v-for="a in op.attempts" :key="a.id" class="d-block">#{{ a.number }} {{ a.id }}</code></dd>
        </template>
        <template v-if="op.retryOf">
          <dt>{{ t("fs.detail.retryOf") }}</dt>
          <dd><code>{{ op.retryOf }}</code></dd>
        </template>
        <dt>{{ t("fs.detail.profile") }}</dt>
        <dd>{{ op.profileKind }}</dd>
        <dt>{{ t("fs.detail.created") }}</dt>
        <dd>{{ time(op.createdAt) }}</dd>
        <dt>{{ t("fs.detail.updated") }}</dt>
        <dd>{{ time(op.updatedAt) }}</dd>
      </dl>
      <p v-if="planMissing" class="text-body-medium" data-testid="fsetup-op-plan-missing">{{ t("fs.opPlan.unavailable") }}</p>
      <v-table density="compact" class="p-plan mt-2" data-testid="fsetup-op-details-steps">
        <thead>
          <tr>
            <th>{{ t("fs.detail.step") }}</th>
            <th class="text-no-wrap">{{ t("fs.detail.status") }}</th>
            <th>{{ t("fs.detail.ids") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in rows" :key="s.stepId" :data-step="s.kind" :data-status="s.status">
            <td>{{ stepName(s.kind, s.target) }}</td>
            <td class="text-no-wrap">{{ stepStatus(s) }}</td>
            <td>
              <code class="u-break">{{ s.stepId }} · {{ s.kind }}<template v-if="s.target"> · {{ s.target }}</template> · {{ s.status }}<template v-if="s.reasonCode"> · {{ s.reasonCode }}</template><template v-if="s.evidence"> · {{ s.evidence }}</template></code>
            </td>
          </tr>
        </tbody>
      </v-table>
    </div>
  </details>
</template>
