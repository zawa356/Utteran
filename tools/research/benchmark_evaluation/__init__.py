"""D0 benchmark corpus validation and result comparison harness (research only, #13/#112).

Not part of the product: nothing here is imported by ``utteran``/``utteran_gui``, and its
schemas are never registered in the product DB or IPC. Existing evaluators
(``utteran.benchmark.character_error_rate`` and ``utteran.diarization_quality``) are reused
by import; this package only validates inputs, aggregates and decides comparability.

Public outputs carry fixed codes, SHA-256 digests and numbers only: no absolute paths, raw
transcript text, speaker display names, device UUIDs or tokens (see ``public.py``).
See ``docs/architecture/backend/benchmark-evaluation.md``.
"""

FIXTURE_SCHEMA = "utteran.research.benchmark_evaluation.fixture/1"
QUALITY_SCHEMA = "utteran.research.benchmark_evaluation.quality/1"
RUN_SCHEMA = "utteran.research.benchmark_evaluation.run/1"
REPORT_SCHEMA = "utteran.research.benchmark_evaluation.report/1"
UNKNOWN = "unknown"
#: A setting that does not apply to the measured stage (distinct from "not measured").
NOT_APPLICABLE = "not_applicable"
