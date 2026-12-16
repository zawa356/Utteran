"""UX-007 (0.1.76): the whisper.cpp models the new GUI offers are set up and run end to end.

Synthetic only: fake setup children, the in-repo fake smoke world and a read-only B4
collection over synthetic GGML files. Nothing here downloads a model or runs a GPU.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from test_b8_setup import World, make_store, queued_setup
from test_f_setup import SmokeWorld, _model_ok, _run, asr_settings
from utteran.capabilities.collector import collect_managed_deployments
from utteran.models.catalog import get_model, list_models
from utteran.models.manager import ModelManager
from utteran.worker_runtime import _catalogue_id
from utteran_contracts import ProcessingSettings
from utteran_contracts.setup import (
    MAX_MODEL_REFS,
    SETUP_MODELS,
    WHISPER_CPP_SETUP_FILES,
    SetupPlanRequest,
)
from utteran_gui.setup_planner import PlanRejected, build_plan

ROOT = Path(__file__).resolve().parents[1]
GUI_TABLE = ROOT / "frontend/src/domain/v1/nativeModels.json"
VAD = "whisper-cpp-vad:silero-v6.2.0"
# Representative new choices (several quantizations) plus the two that existed before.
REPRESENTATIVE = (
    "base",
    "large-v3-turbo-q5_0",
    "small-q8_0",
    "medium",
    "medium-q5_0",
    "large-v3",
    "large-v3-q5_0",
    "large-v3-turbo",
    "large-v3-turbo-q8_0",
)


def _native_ids() -> list[str]:
    return [m.model_id for m in SETUP_MODELS.values() if m.backend == "whisper-cpp"]


def native_settings(model: str, variant: str = "vulkan", *, vad: bool = False):
    data = asr_settings().to_wire()
    data["asr"].update(backend="whisper-cpp", model=model, whisper_cpp={"variant": variant})
    data["asr"].pop("faster_whisper", None)
    data["asr"]["vad"]["enabled"] = vad
    return ProcessingSettings.model_validate(data)


def native_request(model: str, profile: str = "intel", variant: str = "vulkan", *extra: str):
    return SetupPlanRequest(
        schema_version=1,
        profile_kind=profile,  # type: ignore[arg-type]
        model_refs=(f"whisper-cpp:{model}", *extra),
        diarization_enabled=False,
        verification_settings=native_settings(model, variant, vad=VAD in extra),
    )


# --------------------------------------------------------------------------- catalog


def test_setup_and_gui_tables_are_the_core_multilingual_ggml_subset() -> None:
    ids = _native_ids()
    assert ids == [model_id for model_id, _ in WHISPER_CPP_SETUP_FILES]
    assert {"base", "large-v3-turbo-q5_0"} <= set(ids)  # the earlier choices stay
    # Every multilingual core entry is offered except the superseded large-v1 / large-v2;
    # a new core entry therefore needs an explicit decision here.
    core = [e for e in list_models(backend="whisper-cpp") if not e.english_only]
    assert ids == [e.model_id for e in core if e.model_size not in {"large-v1", "large-v2"}]
    gui = json.loads(GUI_TABLE.read_text(encoding="utf-8"))
    assert [row["id"] for row in gui] == ids
    for row in gui:
        entry = get_model(row["id"], backend="whisper-cpp")
        model = SETUP_MODELS[entry.key]
        assert not entry.english_only
        assert row == {
            "id": entry.model_id,
            "family": entry.model_size,
            "quantization": entry.quantization,
            "size_bytes": entry.approximate_size_bytes,
            "recommended": entry.recommended,
        }
        assert model.approximate_size_bytes == entry.approximate_size_bytes
        assert ModelManager(Path("/x")).managed_path(entry).name == model.managed_component
    assert all(_catalogue_id("whisper-cpp", model_id) for model_id in ids)  # B7 worker


@pytest.mark.parametrize("model", ["medium.en", "large-v2", "large-v3-q8_0", "huge"])
def test_unoffered_or_unknown_native_models_are_refused(tmp_path, model) -> None:
    world = World(tmp_path)
    world.install("intel")
    with pytest.raises(PlanRejected, match="model_unknown"):
        build_plan(native_request(model), world.observer.observe())


# --------------------------------------------------------------------------- plan


@pytest.mark.parametrize("model", REPRESENTATIVE)
@pytest.mark.parametrize(
    ("variant", "recipe"),
    [("vulkan", "wc-vulkan"), ("openvino_vulkan", "wc-ov-vk"), ("openvino", "wc-ov")],
)
def test_intel_plan_binds_the_chosen_model_and_variant(tmp_path, model, variant, recipe) -> None:
    world = World(tmp_path)
    world.install("intel")
    ref = f"whisper-cpp:{model}"
    plan = build_plan(native_request(model, "intel", variant, VAD), world.observer.observe())
    assert plan.verification is not None
    assert (plan.verification.recipe_id, plan.verification.model_ref) == (recipe, ref)
    downloads = [s.target for s in plan.steps if s.kind == "model_download"]
    assert downloads == [ref, VAD]
    ir = [s.target for s in plan.steps if s.kind == "ir_build"]
    assert ir == ([ref] if "openvino" in variant else [])  # IR is per model, never shared
    assert next(s for s in plan.steps if s.kind == "capability_smoke").target == ref


def test_plan_reuse_and_staleness_follow_the_chosen_model(tmp_path) -> None:
    world = World(tmp_path)
    world.install("vulkan")
    ref = "whisper-cpp:large-v3-turbo-q8_0"
    fresh = build_plan(native_request("large-v3-turbo-q8_0", "vulkan"), world.observer.observe())
    # A native build makes the total unknown; the model change itself is a download.
    assert [(c.resource_id, c.action) for c in fresh.changes if c.resource_kind == "model"] == [
        (ref, "create")
    ]
    _model_ok(world, ref)
    again = build_plan(native_request("large-v3-turbo-q8_0", "vulkan"), world.observer.observe())
    assert [(c.resource_id, c.action) for c in again.changes if c.resource_kind == "model"] == [
        (ref, "verify")
    ]
    assert again.inventory_fingerprint != fresh.inventory_fingerprint  # the old plan goes stale
    # Another quantization of the same family is not "present" because this one is.
    other = build_plan(native_request("large-v3-turbo", "vulkan"), world.observer.observe())
    assert [c.action for c in other.changes if c.resource_kind == "model"] == ["create"]


@pytest.mark.parametrize(
    ("profile", "variant", "settings_model", "code"),
    [
        ("cpu", "vulkan", "medium", "unsupported_combination"),
        ("cuda", "vulkan", "large-v3", "unsupported_combination"),
        ("vulkan", "openvino", "medium", "verification_unsupported"),
        ("intel", "vulkan", "small", "verification_unsupported"),  # not in model_refs
    ],
)
def test_native_models_keep_profile_and_binding_refusals(
    tmp_path, profile, variant, settings_model, code
) -> None:
    world = World(tmp_path)
    world.install(profile)
    request = SetupPlanRequest(
        schema_version=1,
        profile_kind=profile,  # type: ignore[arg-type]
        model_refs=("whisper-cpp:medium",),
        diarization_enabled=False,
        verification_settings=native_settings(settings_model, variant),
    )
    with pytest.raises(PlanRejected, match=code):
        build_plan(request, world.observer.observe())


def test_max_model_refs_still_bounds_a_native_selection(tmp_path) -> None:
    refs = tuple(f"whisper-cpp:{m}" for m in _native_ids()[: MAX_MODEL_REFS + 1])
    with pytest.raises(ValueError, match="at most"):
        SetupPlanRequest(
            schema_version=1,
            profile_kind="intel",
            model_refs=refs,
            diarization_enabled=False,
            verification_settings=native_settings(_native_ids()[0]),
        )


# --------------------------------------------------------------------------- executor


@pytest.mark.parametrize("model", ["small-q8_0", "medium-q5_0", "large-v3", "large-v3-turbo-q8_0"])
def test_setup_downloads_and_verifies_exactly_the_chosen_model(tmp_path, model) -> None:
    world = SmokeWorld(tmp_path)
    world.install("intel")
    store = make_store(tmp_path / "ops.sqlite3")
    ref = f"whisper-cpp:{model}"
    op = queued_setup(store, world, native_request(model))
    _run(store, world)
    view = store.get_setup(op.body["id"])
    assert view.status == "succeeded", view
    downloads = [c[c.index("download") + 1] for c in world.calls if "download" in c]
    assert downloads == [ref]
    (body,) = world.stdin
    sent = json.loads(body)
    assert (sent["recipe_id"], sent["model_id"]) == ("wc-vulkan", model)
    assert sent["settings"]["asr"]["model"] == model
    # Reuse: a second setup of the same model verifies it and downloads nothing.
    world.calls.clear()
    world.stdin.clear()
    queued_setup(store, world, native_request(model))
    _run(store, world)
    assert not any("download" in c for c in world.calls)
    assert any("verify" in c and ref in c for c in world.calls)


# --------------------------------------------------------------------------- B4 / B7


def test_b4_evidence_identity_is_per_variant(tmp_path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "uv.lock").write_text("lock", encoding="utf-8")
    (tmp_path / "profile").mkdir()
    models = tmp_path / "models"
    manager = ModelManager(models)
    entry = get_model("whisper-cpp:medium-q5_0")
    folder = manager.managed_path(entry)
    folder.mkdir(parents=True)
    (folder / (entry.artifact_filename or "")).write_bytes(b"synthetic-ggml")

    data = collect_managed_deployments(
        "intel",
        native_settings("medium-q5_0"),
        "worker",
        now=datetime(2026, 12, 16, tzinfo=UTC),
        profile_root=tmp_path / "profile",
        repo_root=repo,
        model_root=models,
        native_root=tmp_path / "native",
    )
    vulkan = {d.identity.model_id: d.identity for d in data if d.identity.recipe_id == "wc-vulkan"}
    assert set(_native_ids()) <= set(vulkan)
    assert vulkan["medium-q5_0"].local_complete_model is True
    assert vulkan["medium-q5_0"].model_files_fingerprint is not None
    # Another quantization of the same family is neither complete nor the same identity.
    assert vulkan["medium"].local_complete_model is False
    assert vulkan["medium-q8_0"].model_files_fingerprint is None
    # OpenVINO needs this model's own IR; Vulkan evidence never stands in for it.
    ov = next(
        d.identity
        for d in data
        if d.identity.recipe_id == "wc-ov" and d.identity.model_id == "medium-q5_0"
    )
    assert ov.local_complete_model is False
