"""#126 (0.1.78): one explicitly chosen GPU on a host with several NVIDIA GPUs.

Synthetic only: NVML is the ctypes-style fake of test_f_setup, the CUDA driver API ordinal
lookup is replaced by a table. Nothing here proves real hardware behaviour (H6-C re-run).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from test_b4_smoke_executor import Env, FakeRuntime
from test_b4_smoke_executor import settings as smoke_settings  # noqa: F401 - fixture
from test_f_setup import GPU_A, GPU_B, FakeNvml
from utteran.capabilities import fingerprints, nvml
from utteran.devices import cuda_identity_digest, expect_cuda_identities
from utteran_contracts.settings import CudaDeviceSelection, Policy, PolicyWrite, cuda_device_ref

# Same model name and memory as A: only the UUID tells them apart.
GPU_A2 = ("GPU-aaaaaaaa-0000-0000-0000-000000000003", GPU_A[1], GPU_A[2], GPU_A[3])


def ref_of(gpu: tuple[str, str, int, int]) -> str:
    return cuda_device_ref(cuda_identity_digest(gpu[0]))


def selection_of(gpu: tuple[str, str, int, int], **changes: Any) -> CudaDeviceSelection:
    return CudaDeviceSelection.model_validate(
        {"ref": ref_of(gpu), "name": gpu[1], "memory_bytes": gpu[2]} | changes
    )


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """NVML lists ``gpus``; CUDA ordinal i is ``order[i]`` (independent of NVML order)."""
    state: dict[str, Any] = {"gpus": [GPU_A, GPU_B], "order": [GPU_B[0], GPU_A[0]]}
    monkeypatch.setattr(nvml, "load_nvml", lambda: FakeNvml(state["gpus"]))

    def ordinal_uuid(ordinal: int, lib: Any = None) -> str | None:
        order = state["order"]
        return order[ordinal] if 0 <= ordinal < len(order) else None

    monkeypatch.setattr(nvml, "cuda_ordinal_uuid", ordinal_uuid)
    for name in fingerprints.CUDA_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    return state


# --------------------------------------------------------------------------- contracts


def test_reference_is_opaque_and_policy_field_is_optional() -> None:
    ref = ref_of(GPU_A)
    digest = cuda_identity_digest(GPU_A[0])
    assert ref.startswith("gpu-") and len(ref) == 28
    assert digest not in ref and GPU_A[0].lower() not in ref
    assert ref != ref_of(GPU_A2)
    base = {
        "schema_version": 1,
        "name": "p",
        "mode": "auto",
        "fixed_candidate_id": None,
        "allowed_profile_ids": ["cuda"],
        "objective": "balanced",
        "max_memory_bytes": None,
        "fallback": "none",
        "execution_deadline_seconds": None,
    }
    # Absent: the wire (and every digest over it) is exactly the pre-0.1.78 one.
    assert "cuda_device" not in PolicyWrite.model_validate(base).to_wire()
    chosen = PolicyWrite.model_validate(base | {"cuda_device": selection_of(GPU_A).to_wire()})
    assert chosen.cuda_device is not None and chosen.cuda_device.ref == ref
    with pytest.raises(ValidationError):
        PolicyWrite.model_validate(base | {"cuda_device": None})
    with pytest.raises(ValidationError):
        PolicyWrite.model_validate(
            base | {"allowed_profile_ids": ["cpu"], "cuda_device": selection_of(GPU_A).to_wire()}
        )
    with pytest.raises(ValidationError):
        PolicyWrite.model_validate(
            base | {"cuda_device": {"ref": digest, "name": "x", "memory_bytes": None}}
        )
    stored = Policy.model_validate(chosen.to_wire() | {"id": "pol_1", "revision": 1})
    assert stored.cuda_device == chosen.cuda_device


# --------------------------------------------------------------------------- core target


def test_several_gpus_need_a_choice_and_resolve_by_identity_not_order(host) -> None:
    assert fingerprints.cuda_target() is None
    assert fingerprints.hardware_fingerprint("cuda") is None
    assert fingerprints.cuda_selection_state() == "required"
    with fingerprints.cuda_selection(ref_of(GPU_A)):
        target = fingerprints.cuda_target()
        assert target is not None and (target.gpu.uuid, target.ordinal) == (GPU_A[0], 1)
        assert fingerprints.cuda_selection_state() == "selected"
        assert fingerprints.available_memory("cuda") == GPU_A[3]
        a_at_1 = fingerprints.hardware_fingerprint("cuda")
    with fingerprints.cuda_selection(ref_of(GPU_B)):
        target = fingerprints.cuda_target()
        assert target is not None and (target.gpu.uuid, target.ordinal) == (GPU_B[0], 0)
        assert fingerprints.available_memory("cuda") == GPU_B[3]
        b_at_0 = fingerprints.hardware_fingerprint("cuda")
    assert None not in {a_at_1, b_at_0} and a_at_1 != b_at_0
    host["order"] = [GPU_A[0], GPU_B[0]]  # CUDA order swapped: same GPU, new ordinal
    with fingerprints.cuda_selection(ref_of(GPU_A)):
        target = fingerprints.cuda_target()
        assert target is not None and target.ordinal == 0
        assert fingerprints.hardware_fingerprint("cuda") not in {None, a_at_1}


def test_same_name_gpus_are_told_apart_by_reference(host) -> None:
    host["gpus"], host["order"] = [GPU_A, GPU_A2], [GPU_A[0], GPU_A2[0]]
    with fingerprints.cuda_selection(ref_of(GPU_A2)):
        target = fingerprints.cuda_target()
        assert target is not None and (target.gpu.uuid, target.ordinal) == (GPU_A2[0], 1)


@pytest.mark.parametrize(
    "case",
    ["removed", "unknown_ordinal", "ordinal_set_mismatch", "visible_devices", "empty_visible"],
)
def test_unidentifiable_choice_fails_closed(host, monkeypatch, case) -> None:
    if case == "removed":
        host["gpus"], host["order"] = [GPU_B, GPU_A2], [GPU_B[0], GPU_A2[0]]
    elif case == "unknown_ordinal":
        host["order"] = [GPU_B[0], None]
    elif case == "ordinal_set_mismatch":
        host["order"] = [GPU_B[0], GPU_B[0]]
    elif case == "visible_devices":
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
    else:
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    with fingerprints.cuda_selection(ref_of(GPU_A)):
        assert fingerprints.cuda_target() is None
        assert fingerprints.hardware_fingerprint("cuda") is None
        assert fingerprints.available_memory("cuda") is None
        assert fingerprints.cuda_selection_state() == "unavailable"


def test_single_gpu_keeps_its_scope_with_or_without_a_choice(host) -> None:
    host["gpus"], host["order"] = [GPU_A], [GPU_A[0]]
    plain = fingerprints.hardware_fingerprint("cuda")
    assert plain is not None and fingerprints.cuda_selection_state() == "single"
    with fingerprints.cuda_selection(ref_of(GPU_A)):
        assert fingerprints.hardware_fingerprint("cuda") == plain
    with fingerprints.cuda_selection(ref_of(GPU_B)):  # chose a GPU that is not there
        assert fingerprints.hardware_fingerprint("cuda") is None


def test_smoke_attests_only_the_chosen_ordinal(host) -> None:
    from utteran.capabilities import smoke

    with fingerprints.cuda_selection(ref_of(GPU_A)):
        assert smoke._attested_gpu(1) == GPU_A[0]
        assert smoke._attested_gpu(0) is None
    assert smoke._attested_gpu(0) is None  # no choice on a two-GPU host


def test_collector_binds_asr_and_speakers_to_the_chosen_ordinal(host, tmp_path) -> None:
    from test_b4_smoke_executor import Env as SmokeEnv
    from utteran.capabilities.collector import collect_managed_deployments
    from utteran_contracts import ProcessingSettings

    env = SmokeEnv(tmp_path, profile="cuda")
    raw = _settings_wire()
    raw["diarization"].update(enabled=True, device_preference="cuda")
    settings = ProcessingSettings.model_validate(raw)
    with fingerprints.cuda_selection(ref_of(GPU_A)):
        deployments = collect_managed_deployments(
            "cuda",
            settings,
            "worker",
            now=_now(),
            profile_root=env.profile_root,
            repo_root=env.repo,
            model_root=env.paths.models,
            native_root=env.paths.native,
        )
    cuda = [d.identity for d in deployments if d.identity.recipe_id == "fw-cuda"]
    cpu = [d.identity for d in deployments if d.identity.recipe_id == "fw-cpu"]
    assert cuda and all(i.device_index == 1 and i.diarization_device_index == 1 for i in cuda)
    assert cpu and all(i.device_index == 0 and i.diarization_device_index == 1 for i in cpu)


# --------------------------------------------------------------------------- smoke child


def _now():
    from test_b4_smoke_executor import NOW

    return NOW


def _settings_wire() -> dict[str, Any]:
    import json
    from pathlib import Path

    data = json.loads(
        (Path(__file__).parents[1] / "docs/architecture/phase-a/examples.json").read_text(
            encoding="utf-8"
        )
    )
    value = data["preset"]["settings"]
    value["asr"].update(
        backend="auto", model="auto", language="en", condition_on_previous_text=False
    )
    for namespace in ("faster_whisper", "whisper_cpp", "openvino_genai", "extra_arguments"):
        value["asr"].pop(namespace, None)
    value["asr"]["glossary"] = []
    value["diarization"]["enabled"] = False
    return value


def _cuda_runtime() -> FakeRuntime:
    return FakeRuntime(
        device="cuda",
        device_indices=(1,),
        compute_type="int8",
        required_memory_bytes=None,
        available_memory_bytes=None,
    )


def test_smoke_refuses_several_gpus_without_a_choice(host, smoke_settings, tmp_path) -> None:  # noqa: F811
    env = Env(tmp_path, profile="cuda")
    runtime = _cuda_runtime()
    result = env.smoke(smoke_settings, runtime, recipe="fw-cuda")
    assert (result.outcome, result.evidence) == ("gpu_selection_invalid", "none")
    assert runtime.calls == [] and list(env.directory.glob("*.json")) == []


@pytest.mark.parametrize(
    "chosen",
    [
        selection_of(GPU_A, name="NVIDIA Synthetic B"),  # label of another GPU
        selection_of(GPU_A, memory_bytes=GPU_B[2]),
        selection_of(GPU_A, ref=ref_of(GPU_A2)),  # not present
    ],
)
def test_smoke_refuses_a_choice_it_cannot_attest(host, smoke_settings, tmp_path, chosen) -> None:  # noqa: F811
    env = Env(tmp_path, profile="cuda")
    runtime = _cuda_runtime()
    result = env.smoke(smoke_settings, runtime, recipe="fw-cuda", cuda_device=chosen.to_wire())
    assert (result.outcome, result.evidence) == ("gpu_selection_invalid", "none")
    assert runtime.calls == []


def test_smoke_runs_on_the_chosen_ordinal_with_the_identity_bound(
    host,
    smoke_settings,  # noqa: F811
    tmp_path,
    monkeypatch,
) -> None:
    from utteran import devices

    env = Env(tmp_path, profile="cuda")
    runtime = _cuda_runtime()
    bound: list[Any] = []
    runtime.during = lambda _kwargs: bound.append(devices.expected_cuda_identity("asr"))
    result = env.smoke(
        smoke_settings, runtime, recipe="fw-cuda", cuda_device=selection_of(GPU_A).to_wire()
    )
    assert result.outcome == "passed", result
    assert runtime.calls[0]["device"] == "cuda" and runtime.calls[0]["device_index"] == 1
    assert bound == [("cuda:1", cuda_identity_digest(GPU_A[0]))]
    assert devices.expected_cuda_identity("asr") is None  # released after the smoke


# --------------------------------------------------------------------------- bridge


@pytest.mark.parametrize(
    "gpus,chosen,expected",
    [
        ([GPU_A, GPU_B], None, "cuda_selection_required"),
        ([GPU_A, GPU_B], GPU_A2, "cuda_selection_unavailable"),
        ([GPU_B], GPU_A, "cuda_selection_unavailable"),
    ],
)
def test_bridge_explains_why_cuda_is_not_runnable(
    host, monkeypatch, gpus, chosen, expected
) -> None:
    import json

    from utteran.capabilities import bridge
    from utteran_gui.capability_inventory import _known

    host["gpus"], host["order"] = gpus, [g[0] for g in gpus]
    seen: list[str | None] = []
    monkeypatch.setattr(
        bridge,
        "refresh_inventory",
        lambda request, now: seen.append(fingerprints.selected_cuda_ref()),
    )
    monkeypatch.setattr(
        bridge, "resolve", lambda inventory, policy, now: SimpleNamespace(selected=None)
    )
    policy = _policy(None if chosen is None else selection_of(chosen))
    body = {
        "refresh": {
            "schema_version": 1,
            "profile_id": "cuda",
            "settings": _settings_wire(),
            "execution_path": "worker",
            "revision": 1,
        },
        "policy": policy.to_wire(),
    }
    payload = bridge.resolve_payload(json.dumps(body).encode())
    assert payload["reason_code"] == expected and payload["selection"] is None
    assert seen == [None if chosen is None else ref_of(chosen)]
    assert _known(expected) == expected  # the GUI keeps the fixed code


def _policy(cuda: CudaDeviceSelection | None) -> Policy:
    body: dict[str, Any] = {
        "schema_version": 1,
        "id": "pol_1",
        "revision": 1,
        "name": "Setup cuda",
        "mode": "auto",
        "fixed_candidate_id": None,
        "allowed_profile_ids": ["cuda"],
        "objective": "balanced",
        "max_memory_bytes": None,
        "fallback": "none",
        "execution_deadline_seconds": None,
    }
    if cuda is not None:
        body["cuda_device"] = cuda.to_wire()
    return Policy.model_validate(body)


# --------------------------------------------------------------------------- speakers


def test_pyannote_device_check_follows_the_bound_gpu(host, monkeypatch) -> None:
    import sys

    from utteran.diarization import community
    from utteran.errors import BackendUnavailableError

    props = {1: SimpleNamespace(uuid=GPU_A[0].removeprefix("GPU-"))}
    torch = SimpleNamespace(
        cuda=SimpleNamespace(
            get_device_properties=lambda index: props[index], device_count=lambda: 2
        )
    )
    monkeypatch.setitem(sys.modules, "torch", torch)  # synthetic: no CUDA build needed
    pipeline = SimpleNamespace(
        _segmentation=SimpleNamespace(model=_module()), _embedding=SimpleNamespace(model_=_module())
    )
    device = SimpleNamespace(type="cuda", index=1)
    with pytest.raises(BackendUnavailableError):  # no binding: only ordinal 0 of one GPU
        community.verify_pipeline_device(pipeline, device)
    with expect_cuda_identities(diarization=("cuda:1", cuda_identity_digest(GPU_A[0]))):
        community.verify_torch_cuda_identity(1, cuda_identity_digest(GPU_A[0]))
        with pytest.raises(BackendUnavailableError):  # bound to 1, loaded on 0
            community.verify_pipeline_device(pipeline, SimpleNamespace(type="cuda", index=0))
        props[1] = SimpleNamespace(uuid=GPU_B[0].removeprefix("GPU-"))  # torch sees another
        with pytest.raises(BackendUnavailableError):
            community.verify_torch_cuda_identity(1, cuda_identity_digest(GPU_A[0]))
    host["order"] = [GPU_A[0], GPU_B[0]]  # driver API: ordinal 1 is now B
    with pytest.raises(BackendUnavailableError):
        community.verify_torch_cuda_identity(1, cuda_identity_digest(GPU_A[0]))


def _module() -> Any:
    return SimpleNamespace(parameters=lambda: (), buffers=lambda: ())


# --------------------------------------------------------------------------- setup plan


def _plan_request(profile: str = "cuda", *, diarization: bool = False, **extra: Any):
    from test_f_setup import PYA, TURBO, asr_settings
    from utteran_contracts.setup import SetupPlanRequest

    settings = asr_settings()
    if diarization:
        wire = settings.to_wire()
        wire["diarization"].update(enabled=True, device_preference="cuda")
        from utteran_contracts import ProcessingSettings

        settings = ProcessingSettings.model_validate(wire)
    refs = [TURBO, PYA] if diarization else [TURBO]
    return SetupPlanRequest.model_validate(
        dict(
            schema_version=1,
            profile_kind=profile,
            model_refs=refs,
            diarization_enabled=diarization,
            verification_settings=settings.to_wire(),
        )
        | extra
    )


def test_plan_carries_the_chosen_gpu_privately_and_shows_only_ref_and_name(tmp_path) -> None:
    from test_f_setup import World
    from utteran_gui.setup_planner import build_plan

    world = World(tmp_path)
    world.install("cuda")
    world.credential = True
    chosen = selection_of(GPU_A)
    content = build_plan(
        _plan_request(diarization=True, cuda_device=chosen.to_wire()), world.observer.observe()
    )
    assert content.verification is not None and content.verification.cuda_device == chosen
    assert "smoke" not in [s.kind for s in content.steps]  # only the GPU-bound B4 smoke
    plain = build_plan(_plan_request(diarization=True), world.observer.observe())
    assert "cuda_device" not in plain.to_wire()["verification"]  # earlier hashes unchanged
    assert cuda_identity_digest(GPU_A[0]) not in str(content.to_wire())


@pytest.mark.parametrize(
    "case",
    ["cpu_profile", "no_verification", "cli_smoke"],
)
def test_plan_refuses_a_gpu_choice_it_cannot_bind(tmp_path, case) -> None:
    from test_f_setup import TURBO, World
    from utteran_contracts.setup import SetupPlanRequest
    from utteran_gui.setup_planner import PlanRejected, build_plan

    world = World(tmp_path)
    world.install("cuda")
    world.install("cpu")
    world.credential = True
    chosen = selection_of(GPU_A).to_wire()
    if case == "cpu_profile":
        body = _plan_request("cpu", cuda_device=chosen)
    elif case == "no_verification":
        body = SetupPlanRequest.model_validate(
            dict(
                schema_version=1,
                profile_kind="cuda",
                model_refs=[TURBO],
                diarization_enabled=False,
                cuda_device=chosen,
            )
        )
    else:  # speakers requested but not verified -> the unbound CLI smoke would run
        from test_f_setup import PYA

        body = _plan_request(cuda_device=chosen).model_copy(
            update={"model_refs": [TURBO, PYA], "diarization_enabled": True}
        )
    with pytest.raises(PlanRejected) as error:
        build_plan(body, world.observer.observe())
    assert error.value.code == "verification_unsupported"


def test_default_policy_keeps_the_verified_gpu(tmp_path) -> None:
    from test_f_setup import TURBO, asr_settings
    from utteran_gui import setup_defaults

    chosen = selection_of(GPU_B)

    class Store:
        def get_setup(self, _id: str) -> Any:
            return SimpleNamespace(
                status="succeeded", plan_ref=SimpleNamespace(id="plan_" + "c" * 32)
            )

        def get_plan_content(self, _id: str) -> Any:
            return SimpleNamespace(
                apply_defaults=True,
                profile_kind="cuda",
                verification=SimpleNamespace(
                    model_ref=TURBO, settings=asr_settings(), cuda_device=chosen
                ),
            )

    path = tmp_path / "settings" / "resources.sqlite3"
    result = setup_defaults.apply_defaults(Store(), path, "setup_x")  # type: ignore[arg-type]
    assert result["state"] == "created"
    from utteran_settings.repository import Repository

    policy = Repository(path).get("execution-policies", result["policy"]["id"])
    assert isinstance(policy, Policy)
    assert policy.cuda_device == chosen and policy.allowed_profile_ids == ("cuda",)


# --------------------------------------------------------------------------- diagnostics


def _device(index: int, gpu: tuple[str, str, int, int] | None, **extra: Any) -> dict[str, Any]:
    if gpu is None:
        return {"index": index, "name": "CUDA", "memory_bytes": None, "identity_verified": False}
    return {
        "index": index,
        "name": gpu[1],
        "memory_bytes": gpu[2],
        "identity_verified": True,
        "usable": True,
        "identity_digest": cuda_identity_digest(gpu[0]),
    } | extra


def test_diagnostics_offer_attested_gpus_only_by_reference_name_and_memory() -> None:
    from utteran_gui.hardware import GpuReport
    from utteran_gui.setup_diagnostics import parse_devices, recommend

    payload = {
        "ctranslate2": {
            "cuda_status": "completed",
            "cuda_device_count": 3,
            "cuda_devices": [_device(0, GPU_B), _device(1, GPU_A), _device(2, None)],
        },
        "pytorch": {
            "cuda_status": "completed",
            "cuda_available": True,
            # PyTorch sees another GPU at ordinal 1: not selectable (both runtimes must agree).
            "cuda_devices": [_device(0, GPU_B), _device(1, GPU_A2)],
        },
    }
    report = parse_devices("cuda", payload, 1)
    wire = report.to_wire()["cuda_devices"]
    assert wire[0] == {
        "index": 0,
        "ref": ref_of(GPU_B),
        "name": GPU_B[1],
        "memory_bytes": GPU_B[2],
        "selectable": True,
    }
    assert [w["selectable"] for w in wire] == [True, False, False]
    assert wire[2]["name"] is None and wire[1]["ref"] is None
    text = str(report.to_wire())
    for private in (
        GPU_A[0],
        GPU_B[0],
        cuda_identity_digest(GPU_A[0]),
        cuda_identity_digest(GPU_B[0]),
    ):
        assert private not in text
    gpu = GpuReport((), "nvidia")
    assert "cuda_selection_required" in recommend(gpu, report)["reason_codes"]


# --------------------------------------------------------------------------- worker


def test_worker_request_carries_the_reference_and_frozen_ordinal(tmp_path) -> None:
    from test_b7_b3_model_route import planned
    from test_b7_jobs import Env as JobEnv
    from utteran_gui.job_dispatcher import plan_request

    env = JobEnv(tmp_path, None)
    snapshot, plain = planned(env)
    assert plain.context.cuda_device_ref is None
    spec = snapshot.resolved.model_copy(update={"device": "cuda", "device_index": 1})
    chosen = selection_of(GPU_A)
    frozen = snapshot.model_copy(
        update={
            "resolved": spec.to_wire(),
            "policy": snapshot.policy.to_wire() | {"cuda_device": chosen.to_wire()},
        }
    )
    request = plan_request(
        frozen, job_id="job_" + "a" * 32, attempt_id="att_" + "2" * 32, job_dir=tmp_path
    )
    assert request.context.asr_device == "cuda:1"
    assert request.context.cuda_device_ref == chosen.ref
    # A CPU job keeps no GPU reference even under a policy with one.
    cpu = snapshot.model_copy(update={"policy": frozen.policy.to_wire()})
    cpu_request = plan_request(
        cpu, job_id="job_" + "b" * 32, attempt_id="att_" + "3" * 32, job_dir=tmp_path
    )
    assert cpu_request.context.cuda_device_ref is None and cpu_request.context.asr_device == "cpu"


def _cuda_worker_request(worker_request, **context: Any):
    from utteran_contracts.worker import WorkerRequest

    data = worker_request.model_dump(mode="json")
    data["profile"] = "cuda"
    data["settings"]["diarization"].update(enabled=True, device_preference="cuda")
    data["context"].update(
        asr_device="cuda:1", diarization_device="cuda", compute_type="int8", **context
    )
    return WorkerRequest.model_validate(data)


def test_worker_moves_speakers_to_the_chosen_gpu_and_refuses_a_reorder(
    host, worker_request, monkeypatch, tmp_path
) -> None:
    from utteran import worker_runtime
    from utteran.errors import BackendUnavailableError

    monkeypatch.setattr(worker_runtime, "resolve_data_paths", None, raising=False)
    (tmp_path / "models" / "large-v3-turbo").mkdir(parents=True)
    request = _cuda_worker_request(worker_request, cuda_device_ref=ref_of(GPU_A))
    config = _explicit(worker_runtime, request, tmp_path, monkeypatch)
    assert (config.asr.device, config.diarization.device) == ("cuda:1", "cuda:1")
    with worker_runtime._expected_gpu(request, config):
        from utteran.devices import expected_cuda_identity

        expected = ("cuda:1", cuda_identity_digest(GPU_A[0]))
        assert expected_cuda_identity("asr") == expected_cuda_identity("diarization") == expected
    host["order"] = [GPU_A[0], GPU_B[0]]  # reordered after admission: never followed
    with pytest.raises(BackendUnavailableError):
        _explicit(worker_runtime, request, tmp_path, monkeypatch)
    host["gpus"], host["order"] = [GPU_B], [GPU_B[0]]  # chosen GPU gone
    with pytest.raises(BackendUnavailableError):
        _explicit(worker_runtime, request, tmp_path, monkeypatch)


def test_worker_refuses_a_reference_outside_the_cuda_profile(
    host, worker_request, tmp_path, monkeypatch
) -> None:
    from utteran import worker_runtime
    from utteran_contracts.worker import WorkerRequest
    from utteran_contracts.worker_framing import ProtocolError

    data = worker_request.model_dump(mode="json")
    data["context"]["cuda_device_ref"] = ref_of(GPU_A)
    with pytest.raises(ProtocolError):
        _explicit(worker_runtime, WorkerRequest.model_validate(data), tmp_path, monkeypatch)


def _explicit(worker_runtime: Any, request: Any, tmp_path: Any, monkeypatch: Any) -> Any:
    """explicit_config with the managed speaker model directory faked into place."""
    from utteran_paths import DataPaths

    root = tmp_path / "data"
    paths = DataPaths(root=root, project_root=root)
    monkeypatch.setattr("utteran_paths.resolve_data_paths", lambda *a, **k: paths)
    from utteran.diarization.community import MODEL
    from utteran.models.catalog import get_model
    from utteran.models.manager import ModelManager

    ModelManager(paths.models).managed_path(get_model(MODEL, backend="pyannote")).mkdir(
        parents=True, exist_ok=True
    )
    return worker_runtime.explicit_config(request)


# --------------------------------------------------------------------------- #127 review P2-2


def _speaker_identity() -> Any:
    return SimpleNamespace(
        diarization_device="cuda",
        diarization_model="community-1",
        diarization_fingerprint="synthetic",
        diarization_device_index=1,
    )


@pytest.mark.parametrize("swap", ["unattested", "driver_mismatch"])
def test_speaker_smoke_never_loads_on_an_unproven_chosen_gpu(
    host, monkeypatch, tmp_path, swap
) -> None:
    """#127 P2-2: the chosen GPU is proven before the diarization model is loaded or moved."""
    from utteran.capabilities import smoke
    from utteran.diarization import pyannote

    loads: list[str] = []

    class Backend:
        def __init__(self, **_kwargs: Any) -> None: ...

        def load(self, _model: str, target: str) -> None:
            loads.append(target)

        def unload(self) -> None: ...

    monkeypatch.setattr(pyannote, "PyannoteBackend", Backend)
    monkeypatch.setattr(smoke, "ModelManager", lambda _root: SimpleNamespace(managed_path=str))
    monkeypatch.setattr(smoke, "get_model", lambda *_a, **_k: tmp_path)
    digest = cuda_identity_digest(GPU_A[0])
    if swap == "unattested":
        # The chosen GPU (A) is not at ordinal 1 in this process: no attestation.
        host["order"] = [GPU_A[0], GPU_B[0]]
        binding = ("cuda:1", digest)
    else:
        # Attested by NVML, but the bound identity in this process is another GPU.
        binding = ("cuda:1", cuda_identity_digest(GPU_B[0]))
    report = SimpleNamespace()
    with (
        fingerprints.cuda_selection(ref_of(GPU_A)),
        expect_cuda_identities(diarization=binding),
        pytest.raises(smoke.SmokeFailure),
    ):
        monkeypatch.setattr(
            "utteran.devices.runtime_cuda_identity_digest",
            lambda index: cuda_identity_digest(host["order"][index]),
        )
        smoke._diarization_smoke(report, _speaker_identity(), tmp_path, None, tmp_path)  # type: ignore[arg-type]
    assert loads == []


def test_pyannote_refuses_a_bound_gpu_before_loading_or_moving(host, monkeypatch, tmp_path) -> None:
    """#127 P2-2: PyTorch's view of the bound ordinal is checked before load_pipeline/.to()."""
    import sys

    from utteran.diarization import community, pyannote
    from utteran.errors import BackendUnavailableError

    props = {1: SimpleNamespace(uuid=GPU_B[0].removeprefix("GPU-"))}  # torch sees B at 1
    torch = SimpleNamespace(
        cuda=SimpleNamespace(get_device_properties=lambda index: props[index]),
        device=lambda name: name,
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "pyannote.audio", SimpleNamespace(Pipeline=None))
    monkeypatch.setattr(pyannote.PyannoteBackend, "is_available", classmethod(lambda cls: True))
    monkeypatch.setattr(pyannote, "_select_device", lambda device, _torch: device)
    monkeypatch.setattr(pyannote, "_apply_debug_memory_fraction", lambda *_a: None)
    loaded: list[Any] = []
    monkeypatch.setattr(community, "load_pipeline", lambda path: loaded.append(path))
    monkeypatch.setattr(
        "utteran.devices.runtime_cuda_identity_digest",
        lambda index: cuda_identity_digest(host["order"][index]),
    )
    digest = cuda_identity_digest(GPU_A[0])
    backend = pyannote.PyannoteBackend(offline=True)
    from utteran.devices import verify_expected_cuda_identity
    from utteran.diagnostics import capture_diagnostics
    from utteran_gui.worker_client import _AttemptDiagnostic

    attempt = _AttemptDiagnostic()
    with (
        capture_diagnostics(attempt.observe),
        expect_cuda_identities(diarization=("cuda:1", digest)),
    ):
        # BackendPool order: the driver-API check passes, then the load-time PyTorch view
        # of the same ordinal disagrees (H6-D P2-1: the failure must replace the match).
        verify_expected_cuda_identity("diarization", "cuda:1")
        assert attempt.observations["gpu_identity:diarization"].result == "matched"  # type: ignore[union-attr]
        with pytest.raises(BackendUnavailableError):
            backend.load(str(tmp_path), "cuda:1")
        last = attempt.observations["gpu_identity:diarization"].model_dump()
        assert (last["result"], last["driver_check"], last["torch_check"]) == (
            "mismatch",
            "matched",
            "mismatch",
        )
        with pytest.raises(BackendUnavailableError):  # another ordinal than the bound one
            backend.load(str(tmp_path), "cuda:0")
        assert attempt.observations["gpu_identity:diarization"].result == "device_changed"  # type: ignore[union-attr]
    assert loaded == []
    for secret in (digest, GPU_A[0], GPU_B[0], GPU_B[0].removeprefix("GPU-")):
        assert secret not in str([o.model_dump() for o in attempt.observations.values()])
    # Unbound (single GPU, CPU, explicit CLI): the pre-load check does nothing.
    community.verify_bound_cuda_before_load("cuda:0")
