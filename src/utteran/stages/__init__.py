"""D1-A: one inference stage in its own process (development / explicit PoC only).

Nothing here is wired into the default CLI/GUI/B3 route. A caller opts in by injecting
:class:`utteran.stages.backends.StageProcessASRBackend` /
:class:`~utteran.stages.backends.StageProcessDiarizationBackend` into a ``BackendPool``;
the parent pipeline keeps owning the job lock, manifest, intermediates and calibration.
"""
