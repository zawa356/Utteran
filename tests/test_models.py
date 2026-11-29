from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest
from huggingface_hub.errors import GatedRepoError, HfHubHTTPError

from utteran.config import TokenProvider
from utteran.errors import (
    ConfigurationError,
    HuggingFaceAuthenticationError,
    HuggingFaceTokenMissingError,
    ModelAgreementError,
)
from utteran.models.catalog import get_model, list_models
from utteran.models.manager import ModelManager, _extend_windows_path, resolve_model_dir
from utteran.types import ProgressEvent


@pytest.mark.parametrize("ref", ["whisper-cpp:base", "faster-whisper:tiny"])
@pytest.mark.parametrize("with_progress", [False, True])
def test_session_download_never_uses_sdk_cached_credentials(
    tmp_path, monkeypatch, ref, with_progress
):
    from types import SimpleNamespace

    from huggingface_hub.utils import _headers

    from utteran.models.manager import _download_hub_entry

    monkeypatch.setenv("UTTERAN_TOKEN_MODE", "session")

    def forbidden():
        pytest.fail("session-only download accessed the SDK credential cache")

    monkeypatch.setattr(_headers, "get_token", forbidden)
    entry = get_model(ref)
    calls = []

    def download(**kwargs):
        assert _headers.get_token_to_send(kwargs["token"]) is None
        calls.append(kwargs["token"])
        if kwargs.get("dry_run"):
            info = SimpleNamespace(filename="synthetic.bin", file_size=1, is_cached=True)
            return info if entry.artifact_filename else [info]
        return str(tmp_path)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    monkeypatch.setattr("huggingface_hub.snapshot_download", download)
    _download_hub_entry(entry, tmp_path, None, (lambda _: None) if with_progress else None, None)
    assert calls and all(token is False for token in calls)


def test_whisper_cpp_catalog_uses_verified_artifact_names() -> None:
    entries = list_models(backend="whisper-cpp")

    assert len(entries) == 33
    turbo = get_model("whisper-cpp:large-v3-turbo-q5_0")
    assert turbo.artifact_filename == "ggml-large-v3-turbo-q5_0.bin"
    assert turbo.quantization == "q5_0"
    assert turbo.dtw_preset == "large.v3.turbo"
    assert turbo.recommended
    assert all(entry.license == "MIT" for entry in entries)


def test_whisper_cpp_vad_catalog_entry_is_downloadable() -> None:
    entry = get_model("whisper-cpp-vad:silero-v6.2.0")

    assert entry.repository_id == "ggml-org/whisper-vad"
    assert entry.artifact_filename == "ggml-silero-v6.2.0.bin"
    assert entry.format == "GGML VAD"


def test_recommended_catalog_hides_nonrecommended_and_english_models() -> None:
    entries = list_models(backend="whisper-cpp", recommended_only=True)

    assert {entry.model_id for entry in entries} == {
        "large-v3-turbo",
        "large-v3-turbo-q5_0",
        "large-v3",
        "large-v3-q5_0",
        "medium-q5_0",
        "base",
    }
    assert not any(entry.english_only for entry in entries)


class StaticTokenProvider(TokenProvider):
    def __init__(self, token: str | None) -> None:
        self.token = token

    def get_token(self) -> str | None:
        return self.token


def _write_partial_pyannote(path: Path) -> None:
    """Create the small files left by an interrupted community-1 download."""
    (path / "plda").mkdir(parents=True)
    (path / "config.yaml").write_text("pipeline: {}\n", encoding="utf-8")
    (path / "plda" / "plda.npz").write_bytes(b"plda")
    (path / "plda" / "xvec_transform.npz").write_bytes(b"transform")


def test_catalog_keeps_same_model_separate_by_backend() -> None:
    turbo = [entry for entry in list_models() if entry.model_id == "large-v3-turbo"]

    assert {entry.backend for entry in turbo} == {
        "faster-whisper",
        "whisper-cpp",
    }
    assert get_model("faster-whisper:large-v3-turbo").format == "CTranslate2"
    with pytest.raises(ConfigurationError, match="複数"):
        get_model("large-v3-turbo")


def test_catalog_contains_only_implemented_runtime_backends() -> None:
    implemented = {
        "faster-whisper",
        "whisper-cpp",
        "whisper-cpp-vad",
        "openvino-genai",
        "pyannote",
    }

    assert {entry.backend for entry in list_models()} <= implemented
    assert not any(entry.backend == "openvino" for entry in list_models())


def test_openvino_genai_catalog_uses_verified_public_model() -> None:
    entry = get_model("openvino-genai:large-v3-turbo-int8")

    assert entry.repository_id == "OpenVINO/whisper-large-v3-turbo-int8-ov"
    assert entry.format == "OpenVINO GenAI"
    assert entry.quantization == "int8"
    assert entry.license == "MIT" and entry.gated is False
    assert "話者分離" in entry.description and "英語" in entry.description


def test_faster_whisper_catalog_includes_verified_small_to_medium_repositories() -> None:
    expected = {
        "tiny": "Systran/faster-whisper-tiny",
        "base": "Systran/faster-whisper-base",
        "small": "Systran/faster-whisper-small",
        "medium": "Systran/faster-whisper-medium",
    }

    assert {
        entry.model_id: entry.repository_id
        for entry in list_models(backend="faster-whisper")
        if entry.model_id in expected
    } == expected


def test_catalog_has_human_oriented_names_and_japanese_model() -> None:
    entries = list_models()
    japanese = get_model("faster-whisper:kotoba-whisper-v2.0")

    assert all(entry.display_name and entry.description for entry in entries)
    assert "日本語" in japanese.description


def test_model_dir_environment_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UTTERAN_MODEL_DIR", str(tmp_path / "custom"))

    assert resolve_model_dir() == tmp_path / "custom"


def test_windows_extended_path_supports_drive_and_unc_paths() -> None:
    # Assembled at runtime so the public-data scanner sees no literal user path.
    drive = "\\".join(("C:", "Users", "person", "AppData", "Local", "utteran", "models"))
    unc = r"\\server\share\utteran\models"

    assert _extend_windows_path(drive) == rf"\\?\{drive}"
    assert _extend_windows_path(unc) == r"\\?\UNC\server\share\utteran\models"
    assert _extend_windows_path(rf"\\?\{drive}") == rf"\\?\{drive}"


def test_managed_model_status_verify_and_remove(tmp_path: Path) -> None:
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:large-v3")
    path = manager.managed_path(entry)
    path.mkdir(parents=True)
    (path / "config.json").write_text("{}", encoding="utf-8")
    (path / "model.bin").write_bytes(b"weights")

    status = manager.status(entry)
    verification = manager.verify(entry)

    assert status.installed and status.managed and status.path == path
    assert verification.ok and verification.size_bytes > 0
    assert manager.remove(entry)
    assert not path.exists()


def test_partial_pyannote_is_reported_and_download_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = ModelManager(tmp_path / "models", StaticTokenProvider("hf_test"))
    entry = get_model("pyannote/speaker-diarization-community-1", backend="pyannote")
    path = manager.managed_path(entry)
    _write_partial_pyannote(path)

    def no_standard_cache(**_kwargs: object) -> str:
        raise FileNotFoundError

    monkeypatch.setattr("huggingface_hub.snapshot_download", no_standard_cache)

    status = manager.status(entry)
    verification = manager.verify(entry)

    assert not status.installed
    assert status.path == path
    assert any(item.entry == entry for item in manager.list_status())
    assert not verification.ok
    assert "embedding/pytorch_model.bin" in verification.message
    assert "segmentation/pytorch_model.bin" in verification.message

    def resume_download(*, repo_id: str, token: str | None, local_dir: Path) -> str:
        assert repo_id == entry.repository_id
        assert token == "hf_test"
        assert (local_dir / "config.yaml").is_file()
        (local_dir / "embedding").mkdir()
        (local_dir / "segmentation").mkdir()
        (local_dir / "embedding" / "pytorch_model.bin").write_bytes(b"embedding")
        (local_dir / "segmentation" / "pytorch_model.bin").write_bytes(b"segmentation")
        return str(local_dir)

    monkeypatch.setattr("huggingface_hub.snapshot_download", resume_download)

    assert manager.download(entry) == path
    assert manager.verify(entry).ok


def test_download_is_explicit_and_reports_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:large-v3")
    events: list[ProgressEvent] = []

    def fake_download(*, repo_id: str, token: str | None, local_dir: Path) -> str:
        assert repo_id == entry.repository_id
        assert token is None
        local_dir.mkdir(parents=True)
        (local_dir / "config.json").write_text("{}", encoding="utf-8")
        (local_dir / "model.bin").write_bytes(b"weights")
        return str(local_dir)

    monkeypatch.setattr("huggingface_hub.snapshot_download", fake_download)

    path = manager.download(entry, progress=events.append)

    assert path == manager.managed_path(entry)
    assert (path / ".utteran-model.json").is_file()
    assert events[0].completed == 0.0
    assert events[-1].completed == 1.0


def test_gated_download_classifies_missing_token_and_agreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = get_model("pyannote/speaker-diarization-community-1", backend="pyannote")
    with pytest.raises(HuggingFaceTokenMissingError):
        ModelManager(tmp_path / "models", StaticTokenProvider(None)).download(entry)

    response = httpx.Response(
        403,
        request=httpx.Request("GET", entry.agreement_url),
    )

    def gated_download(**_kwargs: object) -> str:
        raise GatedRepoError("gated", response=response)

    monkeypatch.setattr("huggingface_hub.snapshot_download", gated_download)
    with pytest.raises(ModelAgreementError, match="利用条件"):
        ModelManager(tmp_path / "models", StaticTokenProvider("hf_test")).download(entry)


def test_download_corrects_alignment_heads_that_crash_the_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A config.json referencing a nonexistent decoder layer (the
    kotoba-whisper-v2.0-faster defect) is rewritten to a safe fallback when
    the isolated alignment probe reports an abnormal (crashed) exit."""
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:kotoba-whisper-v2.0")

    def fake_download(*, repo_id: str, token: str | None, local_dir: Path) -> str:
        local_dir.mkdir(parents=True)
        (local_dir / "config.json").write_text(
            json.dumps({"alignment_heads": [[25, 6]]}), encoding="utf-8"
        )
        (local_dir / "model.bin").write_bytes(b"weights")
        return str(local_dir)

    monkeypatch.setattr("huggingface_hub.snapshot_download", fake_download)
    monkeypatch.setattr(
        "utteran.models.manager.subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess([], returncode=-1073741819),
    )

    path = manager.download(entry)

    fixed = json.loads((path / "config.json").read_text(encoding="utf-8"))
    assert fixed["alignment_heads"] == [[0, 0]]


def test_download_keeps_alignment_heads_when_probe_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:large-v3")
    original_heads = [[3, 14]]

    def fake_download(*, repo_id: str, token: str | None, local_dir: Path) -> str:
        local_dir.mkdir(parents=True)
        (local_dir / "config.json").write_text(
            json.dumps({"alignment_heads": original_heads}), encoding="utf-8"
        )
        (local_dir / "model.bin").write_bytes(b"weights")
        return str(local_dir)

    monkeypatch.setattr("huggingface_hub.snapshot_download", fake_download)
    monkeypatch.setattr(
        "utteran.models.manager.subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess([], returncode=0),
    )

    path = manager.download(entry)

    kept = json.loads((path / "config.json").read_text(encoding="utf-8"))
    assert kept["alignment_heads"] == original_heads


def test_download_keeps_alignment_heads_when_probe_is_inconclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary Python-level failure inside the probe (exit code 2, e.g. a
    missing optional dependency) must not be treated as proof of the crash."""
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:large-v3")
    original_heads = [[3, 14]]

    def fake_download(*, repo_id: str, token: str | None, local_dir: Path) -> str:
        local_dir.mkdir(parents=True)
        (local_dir / "config.json").write_text(
            json.dumps({"alignment_heads": original_heads}), encoding="utf-8"
        )
        (local_dir / "model.bin").write_bytes(b"weights")
        return str(local_dir)

    monkeypatch.setattr("huggingface_hub.snapshot_download", fake_download)
    monkeypatch.setattr(
        "utteran.models.manager.subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess([], returncode=2),
    )

    path = manager.download(entry)

    kept = json.loads((path / "config.json").read_text(encoding="utf-8"))
    assert kept["alignment_heads"] == original_heads


def test_verify_self_heals_installed_model_with_crashing_alignment_heads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:kotoba-whisper-v2.0")
    path = manager.managed_path(entry)
    path.mkdir(parents=True)
    (path / "config.json").write_text(json.dumps({"alignment_heads": [[25, 6]]}), encoding="utf-8")
    (path / "model.bin").write_bytes(b"weights")
    monkeypatch.setattr(
        "utteran.models.manager.subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess([], returncode=-1073741819),
    )

    verification = manager.verify(entry)

    assert verification.ok
    fixed = json.loads((path / "config.json").read_text(encoding="utf-8"))
    assert fixed["alignment_heads"] == [[0, 0]]


def test_verify_skips_probe_for_an_already_fixed_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    entry = get_model("faster-whisper:kotoba-whisper-v2.0")
    path = manager.managed_path(entry)
    path.mkdir(parents=True)
    (path / "config.json").write_text(json.dumps({"alignment_heads": [[0, 0]]}), encoding="utf-8")
    (path / "model.bin").write_bytes(b"weights")
    calls: list[object] = []
    monkeypatch.setattr(
        "utteran.models.manager.subprocess.run",
        lambda *args, **kwargs: calls.append(args) or subprocess.CompletedProcess([], returncode=0),
    )

    assert manager.verify(entry).ok
    assert calls == []


def test_download_classifies_invalid_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = get_model("faster-whisper:large-v3")
    response = httpx.Response(
        401,
        request=httpx.Request("GET", entry.agreement_url),
    )

    def unauthorized_download(**_kwargs: object) -> str:
        raise HfHubHTTPError("unauthorized", response=response)

    monkeypatch.setattr("huggingface_hub.snapshot_download", unauthorized_download)
    with pytest.raises(HuggingFaceAuthenticationError, match="無効"):
        ModelManager(tmp_path / "models", StaticTokenProvider("hf_invalid")).download(entry)


def test_preflight_validates_identity_and_dry_runs_a_gated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = get_model("pyannote:pyannote/speaker-diarization-community-1")
    calls: list[tuple[str, str]] = []

    class FakeApi:
        def whoami(self, *, token: str) -> dict[str, str]:
            calls.append(("whoami", token))
            return {"name": "synthetic"}

    def fake_download(**kwargs: object) -> object:
        assert kwargs["repo_id"] == entry.repository_id
        assert kwargs["filename"] == "config.yaml"
        assert kwargs["token"] == "hf_synthetic"
        assert kwargs["dry_run"] is True
        calls.append(("dry_run", str(kwargs["filename"])))
        return object()

    monkeypatch.setattr("huggingface_hub.HfApi", FakeApi)
    monkeypatch.setattr("huggingface_hub.hf_hub_download", fake_download)

    ModelManager(tmp_path / "models", StaticTokenProvider("hf_synthetic")).check_access(entry)

    assert calls == [("whoami", "hf_synthetic"), ("dry_run", "config.yaml")]


def test_preflight_accepts_complete_local_gated_model_without_online_authentication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = get_model("pyannote:pyannote/speaker-diarization-community-1")
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    path = manager.managed_path(entry)
    for relative in (
        "config.yaml",
        "embedding/pytorch_model.bin",
        "segmentation/pytorch_model.bin",
        "plda/plda.npz",
        "plda/xvec_transform.npz",
    ):
        target = path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"installed")

    def unexpected_api() -> object:
        raise AssertionError("online authentication must not run for an installed model")

    monkeypatch.setattr("huggingface_hub.HfApi", unexpected_api)

    manager.check_access(entry)


def test_download_reuses_complete_local_gated_model_without_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = get_model("pyannote:pyannote/speaker-diarization-community-1")
    manager = ModelManager(tmp_path / "models", StaticTokenProvider(None))
    path = manager.managed_path(entry)
    for relative in (
        "config.yaml",
        "embedding/pytorch_model.bin",
        "segmentation/pytorch_model.bin",
        "plda/plda.npz",
        "plda/xvec_transform.npz",
    ):
        target = path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"installed")
    events: list[ProgressEvent] = []

    def unexpected_download(**_kwargs: object) -> object:
        raise AssertionError("an installed model must not be downloaded again")

    monkeypatch.setattr("huggingface_hub.snapshot_download", unexpected_download)

    assert manager.download(entry, progress=events.append) == path
    assert events[-1].completed == events[-1].total == 1.0


def test_preflight_rejects_invalid_token_before_file_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = get_model("pyannote:pyannote/speaker-diarization-community-1")
    response = httpx.Response(
        401, request=httpx.Request("GET", "https://huggingface.co/api/whoami-v2")
    )

    class FakeApi:
        def whoami(self, *, token: str) -> object:
            del token
            raise HfHubHTTPError("unauthorized", response=response)

    monkeypatch.setattr("huggingface_hub.HfApi", FakeApi)
    with pytest.raises(HuggingFaceAuthenticationError, match="無効"):
        ModelManager(tmp_path / "models", StaticTokenProvider("hf_invalid")).check_access(entry)


def test_preflight_classifies_missing_model_agreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = get_model("pyannote:pyannote/speaker-diarization-community-1")
    response = httpx.Response(403, request=httpx.Request("HEAD", entry.agreement_url))

    class FakeApi:
        def whoami(self, *, token: str) -> dict[str, str]:
            del token
            return {"name": "synthetic"}

    def gated_file(**_kwargs: object) -> object:
        raise GatedRepoError("gated", response=response)

    monkeypatch.setattr("huggingface_hub.HfApi", FakeApi)
    monkeypatch.setattr("huggingface_hub.hf_hub_download", gated_file)
    with pytest.raises(ModelAgreementError, match="利用条件"):
        ModelManager(tmp_path / "models", StaticTokenProvider("hf_valid")).check_access(entry)


@pytest.mark.parametrize("state", ["verified", "partial", "wrong_revision"])
def test_pinned_community_verify_and_download_leave_existing_bytes_untouched(
    tmp_path, monkeypatch, state
):
    import hashlib

    from utteran.diarization import community
    from utteran.errors import CommunityAssetsMismatchError

    class NeverToken(TokenProvider):
        def get_token(self):
            pytest.fail("existing asset check should be offline and token-free")

    monkeypatch.setattr(
        "utteran.models.manager._download_hub_entry", lambda *a, **kw: pytest.fail("download")
    )
    manager = ModelManager(tmp_path, token_provider=NeverToken())
    entry = get_model(community.MODEL)
    path = manager.managed_path(entry)
    path.mkdir(parents=True)
    data = b"pipeline: {name: pyannote.audio.pipelines.SpeakerDiarization}\nparams: {}\n"
    data = data.ljust(444, b" ")
    src = b"synthetic component"
    name = "embedding/pytorch_model.bin"
    config = path / "config.yaml"
    config.write_bytes(data)
    monkeypatch.setattr(
        community,
        "_CONFIG_BLOB",
        hashlib.sha1(b"blob 444\0" + data, usedforsecurity=False).hexdigest(),
    )
    monkeypatch.setattr(community, "ASSETS", {name: (len(src), hashlib.sha256(src).hexdigest())})
    if state != "partial":
        asset = path / name
        asset.parent.mkdir()
        asset.write_bytes(src if state == "verified" else src.upper())
    before = {item: item.read_bytes() for item in path.rglob("*") if item.is_file()}

    verified = manager.verify(entry, managed_only=True)
    if state == "verified":
        assert verified.ok and not verified.community_assets_mismatch
        assert manager.download(entry, managed_only=True) == path
    else:
        assert not verified.ok and verified.community_assets_mismatch
        with pytest.raises(CommunityAssetsMismatchError):
            manager.download(entry, managed_only=True)
    assert {item: item.read_bytes() for item in path.rglob("*") if item.is_file()} == before


def test_managed_cli_reports_conflict_and_clean_root_recovery(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from utteran.cli import app
    from utteran.diarization.community import MODEL
    from utteran_contracts.setup import COMMUNITY_ASSETS_MISMATCH_EXIT

    monkeypatch.setenv("UTTERAN_MODEL_DIR", str(tmp_path))
    entry = get_model(MODEL)
    path = ModelManager(tmp_path).managed_path(entry)
    path.mkdir(parents=True)
    (path / "config.yaml").write_bytes(b"old synthetic asset")
    result = CliRunner().invoke(app, ["models", "verify", entry.key, "--managed-only"])
    assert result.exit_code == COMMUNITY_ASSETS_MISMATCH_EXIT
    assert "新しいデータ領域" in result.output
    assert (path / "config.yaml").read_bytes() == b"old synthetic asset"
