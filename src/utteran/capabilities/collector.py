"""Explicit read-only collection, deliberately without native probes or smoke.

Only managed models are inspected. Legacy device caches lack profile-scoped
observation times and driver identities, so they cannot establish B4 readiness.
An injected provider can supply stronger evidence through the same pure evaluator.
Since 0.1.50 ``local_provider`` also *reads* (never writes or runs) explicit smoke
evidence below a G-09-marked development data root (``capabilities.evidence``).
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from utteran.capabilities import fingerprints as _fingerprints
from utteran.capabilities.evaluator import digest, evidence_fingerprint, make_inventory
from utteran.capabilities.evidence import apply_smoke_evidence, evidence_directory
from utteran.capabilities.recipes import RECIPES
from utteran.config import EnvironmentTokenProvider
from utteran.models.catalog import get_model, list_models
from utteran.models.manager import ModelManager, _missing_required_files
from utteran.native import NativeBuilder
from utteran.profiles import PROFILE_EXTRAS
from utteran_contracts import ProcessingSettings
from utteran_contracts.capabilities import (
    CapabilityObservation,
    DeploymentInventory,
    ExecutionIdentity,
    InventoryRefreshRequest,
    InventorySnapshot,
    ReasonCode,
)
from utteran_contracts.engines import get_engine
from utteran_paths import resolve_data_paths

InventoryProvider = Callable[[InventoryRefreshRequest, datetime], tuple[DeploymentInventory, ...]]


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("invalid metadata")
    return value


def _file_identity(path: Path) -> str:
    # Stat identity, not an upstream Hub revision or a content-verification claim.
    files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    return digest(
        [
            (str(p.resolve()), p.stat().st_size, p.stat().st_mtime_ns, p.stat().st_ctime_ns)
            for p in files
        ]
    )


def _profile_state(profile: str, root: Path, lock: Path) -> tuple[ReasonCode, str, str]:
    if not root.is_dir():
        return "profile_missing", "unknown", digest(None)
    try:
        manifest_path = root / ".utteran-profile.json"
        manifest = _read_json(manifest_path)
    except FileNotFoundError:
        return "profile_manifest_missing", "unknown", digest(None)
    except (OSError, ValueError, UnicodeError):
        return "profile_manifest_invalid", "unknown", digest(None)
    generation = digest(
        {
            "manifest": manifest,
            "stat": manifest_path.stat().st_mtime_ns,
            "root": root.stat().st_ctime_ns,
        }
    )
    fingerprint = digest(
        {"generation": generation, "path": str(root.resolve()), "extras": PROFILE_EXTRAS[profile]}
    )
    if manifest.get("schema_version") != 1:
        return "profile_manifest_invalid", generation, fingerprint
    if not lock.is_file():
        return "current_lock_missing", generation, fingerprint
    if manifest.get("lock_sha256") != hashlib.sha256(lock.read_bytes()).hexdigest():
        return "dependency_lock_changed", generation, fingerprint
    if manifest.get("extras") != list(PROFILE_EXTRAS[profile]):
        return "profile_extras_changed", generation, fingerprint
    recorded = manifest.get("venv_path")
    if not isinstance(recorded, str) or os.path.normcase(
        str(Path(recorded).expanduser().resolve())
    ) != os.path.normcase(str(root.resolve())):
        return "profile_path_changed", generation, fingerprint
    return "supported", generation, fingerprint


def collect_managed_deployments(
    profile: str,
    settings: ProcessingSettings,
    execution_path: str,
    *,
    now: datetime,
    profile_root: Path,
    repo_root: Path,
    model_root: Path,
    native_root: Path,
) -> tuple[DeploymentInventory, ...]:
    """No sync/download/build/manifest writes, inference imports, or process calls.

    CPU is an explicit recipe device; a CUDA index is the ordinal of the bound GPU
    (``fingerprints.cuda_target``, #126) or zero, with hardware/runtime unknown here.
    """
    profile_code, generation, profile_fp = _profile_state(
        profile, profile_root, repo_root / "uv.lock"
    )
    dependency_versions: dict[str, str | None] = {}
    for name in (
        "utteran",
        "faster-whisper",
        "ctranslate2",
        "torch",
        "pyannote-audio",
        "openvino",
        "openvino-genai",
    ):
        try:
            dependency_versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependency_versions[name] = None
    profile_fp = digest(
        {
            "profile": profile_fp,
            "dependencies": dependency_versions,
            "os": (platform.system(), platform.release(), platform.version(), platform.machine()),
            "abi": sys.implementation.cache_tag,
        }
    )
    native = NativeBuilder(native_root)
    native_status = native.status()
    manager = ModelManager(model_root, token_provider=EnvironmentTokenProvider())
    diar_device = None
    diar_fingerprint = None
    diar_supported = True
    if settings.diarization.enabled:
        from utteran.diarization.community import ASSETS, MODEL, REVISION, SDK_VERSION

        preferred = settings.diarization.device_preference
        diar_device = (
            {"intel": "xpu", "cuda": "cuda"}.get(profile, "cpu")
            if preferred == "auto"
            else preferred
        )
        diar_supported = (
            diar_device == "cpu" or (diar_device, profile) in {("xpu", "intel"), ("cuda", "cuda")}
        ) and (diar_device != "xpu" or platform.system() == "Windows")
        path = manager.managed_path(get_model(MODEL, backend="pyannote"))
        if (
            diar_supported
            and settings.diarization.model == MODEL
            and dependency_versions["pyannote-audio"] == SDK_VERSION
            and all((path / file).is_file() for file in ("config.yaml", *ASSETS))
        ):
            diar_fingerprint = digest(
                (REVISION, _file_identity(path), dependency_versions["torch"])
            )
    # #126: CUDA identities carry the ordinal of the bound GPU (the chosen one on a host with
    # several, else ordinal 0). Unknown keeps 0; its hardware fingerprint is unknown anyway.
    cuda_index = 0
    if profile == "cuda":
        target = _fingerprints.cuda_target()
        cuda_index = target.ordinal if target is not None else 0
    result: list[DeploymentInventory] = []
    for recipe in RECIPES:
        # Join the registered recipe to its actual backend catalog, rather than
        # creating arbitrary backend/native/device combinations.
        engine = get_engine(recipe.backend)
        for model in list_models(backend=recipe.backend):
            path = manager.managed_path(model)
            present = path.is_dir()
            missing = _missing_required_files(model, path)
            files_fp = _file_identity(path) if present else None
            if recipe.backend == "whisper-cpp" and settings.asr.vad.enabled:
                vad = get_model("whisper-cpp-vad:silero-v6.2.0")
                vad_path = manager.managed_path(vad) / (vad.artifact_filename or "")
                if vad_path.is_file():
                    files_fp = digest((files_fp, _file_identity(vad_path)))
                else:
                    missing = (*missing, "vad")
            if recipe.requested_route.native_variant in {"openvino", "openvino_vulkan"}:
                stem = Path(model.artifact_filename or "").stem
                if not all(
                    (path / f"{stem}-encoder-openvino.{ext}").is_file() for ext in ("xml", "bin")
                ):
                    missing = (*missing, "ir")
            variant = recipe.requested_route.native_variant
            native_ok = variant is not None and native_status["runnable"].get(variant) is True
            # Manifest and executable identities are separate from runtime evidence.
            native_fp = (
                digest(native_status["manifest"]["backends"][variant]) if native_ok else None
            )
            if native_ok:
                assert variant is not None
                executable = (
                    native.worker_executable(native_status["manifest"], variant)
                    if execution_path == "worker"
                    else Path(native_status["manifest"]["backends"][variant]["executable"])
                )
                native_ok = executable is not None
                if executable is not None:
                    libraries = tuple(
                        path
                        for path in sorted(executable.parent.iterdir())
                        if path.suffix.casefold() in {".dll", ".so"} and path.is_file()
                    )
                    native_fp = digest(
                        (native_fp, [_file_identity(path) for path in (executable, *libraries)])
                    )
                else:
                    native_fp = None
            local_complete = (
                present
                and not missing
                and all((path / name).is_file() for name in engine.worker.required_model_files)
            )
            identity = ExecutionIdentity.model_validate(
                dict(
                    recipe_id=recipe.id,
                    recipe_revision=recipe.revision,
                    adapter_version="b4.1",
                    smoke_version=2,
                    profile_id=profile,
                    profile_generation=generation,
                    profile_fingerprint=profile_fp,
                    platform=platform.system()
                    if platform.system() in {"Windows", "Linux"}
                    else "unknown",
                    python_abi=sys.implementation.cache_tag or "unknown",
                    # Package metadata cannot identify the actual driver or hardware.
                    runtime_fingerprint=None,
                    hardware_fingerprint=None,
                    model_id=model.model_id,
                    model_family=recipe.model_family,
                    english_only=model.english_only,
                    model_revision="local-" + files_fp if files_fp else "unknown",
                    model_files_fingerprint=files_fp,
                    native_fingerprint=native_fp,
                    device=recipe.devices[0],
                    device_index=cuda_index if recipe.devices[0] == "cuda" else 0,
                    compute_type=recipe.compute_types[0],
                    execution_path=execution_path,
                    local_complete_model=local_complete,
                    input_count=1,
                    diarization_device=diar_device,
                    diarization_device_index=(
                        (cuda_index if diar_device == "cuda" else 0)
                        if settings.diarization.enabled
                        else None
                    ),
                    diarization_model=settings.diarization.model
                    if settings.diarization.enabled
                    else None,
                    diarization_fingerprint=diar_fingerprint,
                )
            )
            fp = evidence_fingerprint(identity, settings)
            venv_code = profile_code
            if profile_code == "supported" and not set(recipe.required_extras).issubset(
                PROFILE_EXTRAS[profile]
            ):
                venv_code = "component_missing"
            facts = [
                (
                    "venv",
                    "profile-manifest",
                    "passed"
                    if venv_code == "supported"
                    else "unknown"
                    if venv_code == "current_lock_missing"
                    else "failed",
                    venv_code,
                ),
                (
                    "model",
                    "model-files",
                    "failed" if missing else "passed",
                    "model_missing" if missing else "supported",
                ),
                (
                    "native",
                    "native-manifest",
                    "passed" if native_ok else "failed",
                    "supported" if native_ok else "native_missing",
                ),
            ]
            if settings.diarization.enabled and (not diar_supported or diar_fingerprint is None):
                facts.append(("diarization", "model-files", "failed", "component_missing"))
            observations = tuple(
                CapabilityObservation.model_validate(
                    dict(
                        kind=kind,
                        source=source,
                        state=state,
                        reason_code=code,
                        fingerprint=fp,
                        observed_at=now,
                        expires_at=now + timedelta(minutes=5),
                    )
                )
                for kind, source, state, code in facts
            )
            # Presence is not smoke. Memory, driver/runtime, hardware and pyannote
            # remain unknown even when every file and package exists.
            result.append(
                DeploymentInventory(
                    identity=identity,
                    observations=observations,
                    required_memory_bytes=None,
                    available_memory_bytes=None,
                )
            )
    return tuple(result)


def local_provider(
    request: InventoryRefreshRequest, now: datetime
) -> tuple[DeploymentInventory, ...]:
    paths = resolve_data_paths()
    deployments = collect_managed_deployments(
        request.profile_id,
        request.settings,
        request.execution_path,
        now=now,
        profile_root=Path(sys.prefix),
        repo_root=Path.cwd(),
        model_root=paths.models,
        native_root=paths.native,
    )
    # 0.1.50: adopt explicit smoke evidence, read-only, and only for an exactly matching
    # freshly computed scope. Without a G-09-marked data root this is a no-op.
    return apply_smoke_evidence(
        deployments,
        request.settings,
        now=now,
        directory=evidence_directory(paths),
        fingerprints=_fingerprints.current_fingerprints,
        memory_available=_fingerprints.available_memory,
    )


def refresh_inventory(
    request: InventoryRefreshRequest,
    *,
    now: datetime,
    provider: InventoryProvider = local_provider,
) -> InventorySnapshot:
    deployments = provider(request, now)
    if any(d.identity.profile_id != request.profile_id for d in deployments):
        raise ValueError("profile_scope_mismatch")
    return make_inventory(
        deployments, request.settings, request.execution_path, revision=request.revision, now=now
    )
