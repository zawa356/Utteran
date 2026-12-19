"""Pure experimental budget mock for D2 (specification proposal only, not product code).

It only shows how a future parent could tell the cases apart before running two stages
at once; nothing in the product reads it and it changes no fallback or admission
behaviour. Unknown is never treated as safe: a device whose need or free amount is
unknown never gets parallel stages, and no GPU safety is inferred from it.

Decision order:
1. A stage that is not prepared (model/runtime not verified)  -> refuse.
2. A single stage whose known need exceeds the known free amount on its device -> refuse.
3. Any unknown need or free amount on any device in use -> sequential.
4. Known needs of stages sharing a device exceed its known free amount -> sequential.
5. Otherwise (both prepared, all known, every device fits) -> parallel.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

Decision = Literal["parallel", "sequential", "refuse"]


@dataclass(frozen=True)
class StageNeed:
    stage: str
    device: str
    prepared: bool
    required_bytes: int | None  # None = unknown


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str


def decide(needs: Sequence[StageNeed], free_bytes: Mapping[str, int | None]) -> Verdict:
    if not needs:
        raise ValueError("no stages")
    if any(not need.prepared for need in needs):
        return Verdict("refuse", "stage_not_prepared")
    for need in needs:
        free = free_bytes.get(need.device)
        if need.required_bytes is not None and free is not None and need.required_bytes > free:
            return Verdict("refuse", "known_insufficient")
    if len(needs) == 1:
        return Verdict("sequential", "single_stage")
    by_device: dict[str, list[StageNeed]] = {}
    for need in needs:
        by_device.setdefault(need.device, []).append(need)
    unknown = False
    over = False
    for device, group in by_device.items():
        free = free_bytes.get(device)
        required = [need.required_bytes for need in group]
        if free is None or None in required:
            unknown = True
        elif sum(value for value in required if value is not None) > free:
            over = True
    if unknown:
        return Verdict("sequential", "unknown_budget")
    if over:
        return Verdict("sequential", "sum_exceeds_budget")
    return Verdict("parallel", "both_fit")
