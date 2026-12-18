"""Tests for the whisper.cpp update research runner (task G). No network, model, GPU or compiler."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from utteran import native
from utteran.native import BuildResult, NativeBuilder, NativeBuildError, PrerequisiteCheck
from utteran.native_dist import VARIANT_REQUIRES, native_build_id

_ROOT = Path(__file__).parents[1]
_RUNNER = _ROOT / "tools" / "research" / "native_upgrade" / "runner.py"
_WORKFLOW = _ROOT / ".github" / "workflows" / "native-upgrade-probe.yml"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_research_native_upgrade", _RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = _load()


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def upstream(tmp_path: Path) -> tuple[str, str]:
    """A local repository with one annotated tag, served through file:// like a remote."""
    repo = tmp_path / "upstream-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    email = "test" + "@" + "example.com"
    for key, value in (("user.name", "test"), ("user.email", email)):
        _git(repo, "config", key, value)
    (repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (repo / "cli.cpp").write_text("int main() {}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "tag", "-a", "v9.9.9", "-m", "candidate")
    return repo.as_uri(), _git(repo, "rev-parse", "HEAD")


def test_variant_flags_match_the_product_distribution_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}

    def fake_build(
        self: NativeBuilder,
        name: str,
        cmake: str,
        flags: tuple[str, ...],
        *,
        force: bool,
        existing: dict[str, Any],
        requires: tuple[str, ...] = (),
    ) -> BuildResult:
        captured[name] = (flags, requires)
        return BuildResult(name, tmp_path / "whisper-cli", flags, requires)

    monkeypatch.setattr(NativeBuilder, "_ensure_source", lambda self, *, force: None)
    monkeypatch.setattr(NativeBuilder, "_find_cmake", lambda self: "cmake")
    monkeypatch.setattr(NativeBuilder, "_build_variant", fake_build)
    monkeypatch.setattr(native, "_probe_openvino_package", lambda: PrerequisiteCheck(True))
    monkeypatch.setattr(native, "resolve_openvino_cmake_dir", lambda: Path("ov-cmake"))
    monkeypatch.setattr(native, "probe_glslc", lambda: PrerequisiteCheck(True))

    NativeBuilder(tmp_path / "native").build_all(distribution=True)

    assert set(captured) == set(runner.VARIANT_FLAGS)
    for variant, (flags, requires) in captured.items():
        assert runner.variant_flags(variant, Path("ov-cmake")) == flags
        assert VARIANT_REQUIRES[variant] == requires


def test_patch_order_matches_the_product_source_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    for _label, name in runner.PATCH_ORDER:
        monkeypatch.setattr(native, name, lambda source, name=name: calls.append(name))

    class Runner:
        def run(self, command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(command, 0, native.WHISPER_CPP_COMMIT + "\n", "")

    builder = NativeBuilder(tmp_path, runner=Runner())  # type: ignore[arg-type]
    (builder.source_dir / ".git").mkdir(parents=True)
    monkeypatch.setattr(native.shutil, "which", lambda _name: "git")
    builder._ensure_source(force=False)

    assert calls == [name for _label, name in runner.PATCH_ORDER]


def test_apply_patches_stops_at_the_first_anchor_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def ok(_source: Path) -> None:
        calls.append("token_json")

    def mismatch(_source: Path) -> None:
        calls.append("private_cli")
        raise NativeBuildError("whisper.cpp private CLI patch anchor mismatch")

    def unexpected(_source: Path) -> None:
        raise AssertionError("later patches must not run after a mismatch")

    monkeypatch.setattr(native, "_patch_whisper_cpp_token_json", ok)
    monkeypatch.setattr(native, "_patch_whisper_cpp_private_cli", mismatch)
    monkeypatch.setattr(native, "_patch_whisper_cpp_routes", unexpected)
    monkeypatch.setattr(native, "_patch_whisper_cpp_build_layout", unexpected)

    with pytest.raises(runner.ResearchError) as error:
        runner.apply_patches(Path("unused"))

    assert error.value.blocked and error.value.stage == "patch"
    assert "private_cli" in str(error.value)
    assert calls == ["token_json", "private_cli"]


def _fake_patches(monkeypatch: pytest.MonkeyPatch) -> None:
    def append(source: Path) -> None:
        cli = source / "cli.cpp"
        text = cli.read_text(encoding="utf-8")
        if "// patched" not in text:
            cli.write_text(text + "// patched\n", encoding="utf-8")

    for _label, name in runner.PATCH_ORDER:
        monkeypatch.setattr(native, name, append)


def test_source_step_verifies_the_tag_and_records_the_patch_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream: tuple[str, str]
) -> None:
    repository, commit = upstream
    _fake_patches(monkeypatch)
    work_root = runner.prepare_work_root(tmp_path / "work")

    record = runner.step_source(work_root, repository, "v9.9.9", commit)

    assert record["upstream"]["commit"] == commit
    assert record["upstream"]["tag_type"] == "tag"
    assert record["upstream"]["remote_advertised_commit"] == commit
    assert record["baseline"]["status"] == "NOT_RUN"  # the fixture has no product tag
    assert [item["status"] for item in record["patches"]["results"]] == ["applied"] * 4
    assert record["patches"]["idempotent"] is True
    assert record["patch_diff_files"] == {"cli.cpp": {"added": "1", "removed": "0"}}
    assert record["research_build_id"].startswith("research-whisper.cpp-v9.9.9-")
    assert record["research_build_id"] != native_build_id()


def test_source_step_is_blocked_when_the_tag_names_another_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream: tuple[str, str]
) -> None:
    repository, _commit = upstream
    _fake_patches(monkeypatch)
    work_root = runner.prepare_work_root(tmp_path / "work")

    with pytest.raises(runner.ResearchError) as error:
        runner.step_source(work_root, repository, "v9.9.9", "0" * 40)
    assert error.value.blocked and error.value.stage == "upstream"

    with pytest.raises(runner.ResearchError) as error:
        runner.step_source(work_root, repository, "v0.0.0", "0" * 40)
    assert error.value.blocked

    with pytest.raises(runner.ResearchError) as error:
        runner.step_source(work_root, repository, "v9.9.9", "abc123")
    assert error.value.blocked


def test_work_root_must_be_empty_or_marked_and_never_the_product_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    product = tmp_path / "product-native"
    monkeypatch.setenv("UTTERAN_NATIVE_DIR", str(product))
    with pytest.raises(runner.ResearchError):
        runner.prepare_work_root(product)
    with pytest.raises(runner.ResearchError):
        runner.prepare_work_root(product / "inside")
    with pytest.raises(runner.ResearchError):
        runner.prepare_work_root(tmp_path)  # contains the product folder

    other = tmp_path / "busy"
    other.mkdir()
    (other / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(runner.ResearchError):
        runner.prepare_work_root(other)

    work_root = runner.prepare_work_root(tmp_path / "research")
    (work_root / "upstream").mkdir()
    assert runner.prepare_work_root(work_root) == work_root  # a marked root is reusable


def test_private_body_route_lines_and_token_json_summary() -> None:
    assert runner.private_body(["-m", "model", "-f", "a.wav"]) == b"-m\0model\0-f\0a.wav\0"
    with pytest.raises(runner.ResearchError):
        runner.private_body(["bad\0arg"])
    with pytest.raises(runner.ResearchError):
        runner.private_body(["x"] * 128)

    stderr = "\n".join(
        [
            "whisper_init_from_file: loading model",
            "utteran gpu count 0",
            "whisper_full_with_state: utteran encoder CPU",
            "whisper_full_with_state: utteran decoder CPU",
            "whisper_full_with_state: utteran decoder CPU",
        ]
    )
    assert runner.route_lines(stderr) == {"gpu_count": 0, "encoder": ["CPU"], "decoder": ["CPU"]}
    assert runner.route_lines("utteran decoder unknown")["decoder"] == ["unknown"]

    data = {
        "transcription": [
            {
                "offsets": {"from": 0, "to": 1000},
                "tokens": [
                    {"text": " a", "offsets": {"from": 0, "to": 400}},
                    {"text": " b", "offsets": {"from": 400, "to": 1200}},
                    {"text": "[_TT_50]"},
                ],
            }
        ]
    }
    assert runner.token_json_summary(data) == {
        "segments": 1,
        "tokens": 3,
        "tokens_with_offsets": 2,
        "tokens_inside_segment": 1,
    }


def _segment(dtw: bool) -> dict[str, Any]:
    tokens = [
        {"text": " hello", "offsets": {"from": 0, "to": 500}, "t_dtw": 20 if dtw else -1},
        {"text": " world", "offsets": {"from": 500, "to": 1000}, "t_dtw": 70 if dtw else -1},
    ]
    return {"transcription": [{"offsets": {"from": 0, "to": 1000}, "tokens": tokens}]}


def test_fa_dtw_comparison_uses_the_product_word_conversion() -> None:
    fa = runner.words_from_json(_segment(dtw=False))
    dtw = runner.words_from_json(_segment(dtw=True))
    dtw_only = runner.words_from_json(_segment(dtw=True), drop_offsets=True)

    assert [text for text, _start, _end in fa] == ["hello", "world"]
    assert runner.compare_words(fa, dtw)["identical"] is True  # offsets win over DTW
    shifted = runner.compare_words(dtw, dtw_only)
    assert shifted["same_word_texts"] is True and shifted["identical"] is False
    assert shifted["max_abs_delta_s"] == pytest.approx(0.2)

    metrics = runner.word_metrics(fa, duration=1.0)
    assert metrics == {
        "words": 2,
        "monotonic_starts": True,
        "end_not_before_start": True,
        "inside_audio": True,
        "max_word_seconds": 0.5,
    }
    assert runner.compare_words(fa, fa[:1])["same_word_texts"] is False


def test_scrubber_removes_local_paths(tmp_path: Path) -> None:
    scrub = runner.Scrubber((tmp_path / "work", "<work-root>"))
    text = f"log: {tmp_path / 'work' / 'logs' / 'x.log'} home: {Path.home() / 'a'}"
    cleaned = scrub(text)
    assert str(tmp_path) not in cleaned and str(Path.home()) not in cleaned
    assert "<work-root>" in cleaned


def test_run_records_blocked_status_without_local_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work_root = tmp_path / "work"

    def blocked(*_args: Any) -> dict[str, Any]:
        raise runner.ResearchError("patch", f"routes: anchor missing in {work_root}", blocked=True)

    monkeypatch.setattr(runner, "step_source", blocked)
    evidence = tmp_path / "evidence.json"
    code = runner.main(
        ["run", "--variant", "cpu", "--work-root", str(work_root), "--evidence", str(evidence)]
    )

    assert code == 2
    text = evidence.read_text(encoding="utf-8")
    assert str(tmp_path) not in text
    data = json.loads(text)
    assert data["research_only"] is True
    assert data["candidate"] == {
        "tag": runner.CANDIDATE_TAG,
        "commit": runner.CANDIDATE_COMMIT,
        "repository": native.WHISPER_CPP_REPOSITORY,
    }
    assert data["steps"]["source"]["status"] == "BLOCKED"
    assert data["steps"]["source"]["detail"] == "routes: anchor missing in <work-root>"
    assert {data["steps"][step]["status"] for step in runner.STEPS[1:]} == {"NOT_RUN"}


def test_probe_workflow_stays_read_only_and_bounded() -> None:
    text = _WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "workflow_dispatch" not in text and "inputs:" not in text
    assert "secrets." not in text
    assert "permissions:\n  contents: read\n" in text
    for forbidden in ("write", "id-token", "attest", "release"):
        assert forbidden not in text.split("jobs:", 1)[1].split("steps:", 1)[0]
    assert "max-parallel: 2" in text and "timeout-minutes:" in text
    for line in text.splitlines():
        if line.strip().startswith("- uses:") or line.strip().startswith("uses:"):
            assert "@" in line and len(line.split("@", 1)[1].split()[0]) == 40
