"""Research runner: rebuild a whisper.cpp update candidate with Utteran's native patches.

Task G (#14 / #8 / #112). Research only: it never changes the product pin, the fixed
catalog, a release, a local NativeBuilder manifest or an installed variant. It reuses the
product's own building blocks instead of copying them:

- ``utteran.native._patch_whisper_cpp_*`` in the order ``NativeBuilder._ensure_source`` uses;
- ``NativeBuilder._build_variant`` (same CMake configure/build commands, logs and timeouts)
  with the variant flags of ``NativeBuilder.build_all(distribution=True)``;
- ``tools/native_dist.py``: PE import check, clean-PATH environment and ``--help`` smoke.

Everything happens below one explicit, marked work root. The candidate binaries are never
packed into a distribution archive, never get the product ``build_id`` and never enter a
place ``worker_executable`` would trust. The evidence JSON holds digests, counts and fixed
codes only: no transcript text, no absolute path and no raw log.

Usage (Windows hosted runner, see ``.github/workflows/native-upgrade-probe.yml``)::

    uv run --no-sync python tools/research/native_upgrade/runner.py run --variant cpu \
        --work-root C:\\nu --evidence out/evidence-cpu.json \
        --model smoke-model.bin --audio tests/fixtures/benchmark/japanese_reference.wav

Local Linux minimal check (source, patches, build, ``--help``)::

    uv run python tools/research/native_upgrade/runner.py run --variant cpu \
        --work-root /tmp/nu --evidence /tmp/nu-cpu.json --steps source,build,smoke
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
import zipfile
from collections.abc import Callable, Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from types import ModuleType
from typing import Any

from utteran import native
from utteran.asr.whisper_cpp_words import tokens_to_words
from utteran.native import (
    DIST_CMAKE_FLAGS,
    DIST_CPU_BASELINE,
    VARIANT_NAMES,
    WHISPER_CPP_COMMIT,
    WHISPER_CPP_PATCH_LEVEL,
    WHISPER_CPP_REPOSITORY,
    WHISPER_CPP_TAG,
    NativeBuilder,
    NativeBuildError,
    platform_key,
    resolve_native_dir,
)
from utteran.native_dist import VARIANT_REQUIRES, native_build_id, sha256_file

EVIDENCE_SCHEMA = "utteran-native-upgrade-research/1"

#: The candidate under test (official upstream tag, dereferenced commit checked 2026-12-18).
CANDIDATE_TAG = "v1.9.6"
CANDIDATE_COMMIT = "96ec4d9823e9d0211944172da35f9f29134af990"

#: Same CPU smoke model as native-dist.yml (ggerganov/whisper.cpp, fixed revision, MIT).
SMOKE_MODEL_SHA256 = "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"
#: whisper.cpp DTW alignment-head preset matching that model family.
SMOKE_DTW_PRESET = "tiny"

#: Product patch functions, in ``NativeBuilder._ensure_source`` order. Resolved by name at
#: call time so the product module stays the single source of the patch text.
PATCH_ORDER: tuple[tuple[str, str], ...] = (
    ("token_json", "_patch_whisper_cpp_token_json"),
    ("private_cli", "_patch_whisper_cpp_private_cli"),
    ("routes", "_patch_whisper_cpp_routes"),
    ("build_layout", "_patch_whisper_cpp_build_layout"),
)
#: Files the four patches touch (for the upstream change summary).
PATCHED_FILES: tuple[str, ...] = (
    "examples/cli/cli.cpp",
    "src/whisper.cpp",
    "src/openvino/whisper-openvino-encoder.cpp",
    "ggml/src/ggml-vulkan/CMakeLists.txt",
)
_OPENVINO_DIR = "<openvino-cmake-dir>"
#: Variant flags of ``NativeBuilder.build_all`` (parity is asserted by the tests).
VARIANT_FLAGS: Mapping[str, tuple[str, ...]] = {
    "cpu": ("-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=OFF"),
    "openvino": ("-DWHISPER_OPENVINO=ON", "-DGGML_VULKAN=OFF", _OPENVINO_DIR),
    "vulkan": ("-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=ON"),
    "openvino_vulkan": ("-DWHISPER_OPENVINO=ON", "-DGGML_VULKAN=ON", _OPENVINO_DIR),
}
STEPS: tuple[str, ...] = ("source", "build", "smoke", "fa_dtw", "published")
MARKER = ".utteran-native-upgrade-research"
_SHA1 = re.compile(r"[0-9a-f]{40}")
_LICENSE_NAME = re.compile(r"(?:^|/)(?:LICEN[SC]E|COPYING|NOTICE)[^/]*$|licen[sc]e", re.IGNORECASE)
_TOOLS_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = _TOOLS_DIR.parent


class ResearchError(RuntimeError):
    """A research step failed; ``stage`` is a fixed code safe to publish."""

    def __init__(self, stage: str, detail: str, *, blocked: bool = False) -> None:
        super().__init__(detail)
        self.stage = stage
        self.blocked = blocked


def load_native_dist() -> ModuleType:
    """``tools/native_dist.py`` (not a package); reused for PE/clean-PATH checks."""
    spec = importlib.util.spec_from_file_location(
        "_native_upgrade_native_dist", _TOOLS_DIR / "native_dist.py"
    )
    if spec is None or spec.loader is None:
        raise ResearchError("tooling", "tools/native_dist.py not loadable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- helpers


class Scrubber:
    """Replace local absolute paths with fixed placeholders before anything is recorded."""

    def __init__(self, *roots: tuple[Path, str]) -> None:
        pairs = [(str(path.resolve()), label) for path, label in roots]
        pairs += [(str(Path.home()), "<home>"), (tempfile.gettempdir(), "<tmp>")]
        variants: list[tuple[str, str]] = []
        for text, label in pairs:
            for form in {text, text.replace("\\", "/"), text.replace("/", "\\")}:
                if len(form) > 3:
                    variants.append((form, label))
        self._pairs = sorted(variants, key=lambda pair: len(pair[0]), reverse=True)

    def __call__(self, text: str) -> str:
        for value, label in self._pairs:
            text = text.replace(value, label)
        return text


def _first_line(text: str, limit: int = 300) -> str:
    line = next((item for item in text.splitlines() if item.strip()), "")
    return line[:limit]


def _git(work: Path | None, *args: str, timeout: float = 600) -> str:
    git = shutil.which("git")
    if git is None:
        raise ResearchError("git", "git not found")
    command = [git, *(("-C", str(work)) if work is not None else ()), *args]
    result = subprocess.run(
        command,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise ResearchError("git", f"git {args[0]} failed: {_first_line(result.stderr)}")
    return result.stdout


def prepare_work_root(work_root: Path) -> Path:
    """Use only an empty or previously marked folder, never the product native dir."""
    work_root = work_root.expanduser().resolve()
    product = resolve_native_dir().expanduser().resolve()
    if product.is_relative_to(work_root) or work_root.is_relative_to(product):
        raise ResearchError("work_root", "work root overlaps the product native folder")
    if any((work_root / platform_key() / name).exists() for name in ("src", "manifest.json")):
        raise ResearchError("work_root", "work root looks like a product native folder")
    if work_root.exists():
        if not work_root.is_dir():
            raise ResearchError("work_root", "work root is not a folder")
        if any(work_root.iterdir()) and not (work_root / MARKER).is_file():
            raise ResearchError("work_root", "work root is neither empty nor a research root")
    work_root.mkdir(parents=True, exist_ok=True)
    (work_root / MARKER).write_text("whisper.cpp update research (task G)\n", encoding="utf-8")
    return work_root


def _fresh_dir(work_root: Path, name: str) -> Path:
    if not (work_root / MARKER).is_file():
        raise ResearchError("work_root", "work root marker missing")
    target = work_root / name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    return target


def research_build_id(tag: str, commit: str, patch_diff_sha256: str) -> str:
    """Never equal to a product ``build_id`` (different prefix, records the patch diff)."""
    build_id = (
        f"research-whisper.cpp-{tag}-{commit[:12]}+patchdiff-{patch_diff_sha256[:12]}"
        f"+{DIST_CPU_BASELINE}"
    )
    if build_id == native_build_id():
        raise ResearchError("build_id", "research build id collides with the product")
    return build_id


def variant_flags(variant: str, openvino_dir: Path | None = None) -> tuple[str, ...]:
    """Product variant flags plus the distribution (portable AVX2) flags."""
    flags: list[str] = []
    for flag in VARIANT_FLAGS[variant]:
        if flag == _OPENVINO_DIR:
            if openvino_dir is None:
                raise ResearchError("openvino", "OpenVINO CMake config not found")
            flag = f"-DOpenVINO_DIR={openvino_dir}"
        flags.append(flag)
    return (*flags, *DIST_CMAKE_FLAGS)


def utteran_source() -> dict[str, Any]:
    commit = os.environ.get("GITHUB_SHA")
    clean: bool | None = None
    try:
        if commit is None:
            commit = _git(_REPO_ROOT, "rev-parse", "HEAD").strip()
        clean = not _git(_REPO_ROOT, "status", "--porcelain", "--untracked-files=no").strip()
    except (ResearchError, OSError, subprocess.SubprocessError):
        pass
    return {"commit": commit, "tracked_tree_clean": clean}


# --------------------------------------------------------------------------- step: source


def fetch_and_verify(source: Path, repository: str, tag: str, commit: str) -> dict[str, Any]:
    """Fetch exactly one tag; its remote advertisement and local object must name ``commit``."""
    if not _SHA1.fullmatch(commit):
        raise ResearchError("upstream", "expected commit must be a full 40-hex SHA", blocked=True)
    advertised: dict[str, str] = {}
    for line in _git(None, "ls-remote", repository, f"refs/tags/{tag}*").splitlines():
        sha, _, ref = line.partition("\t")
        advertised[ref] = sha
    remote_commit = advertised.get(f"refs/tags/{tag}^{{}}", advertised.get(f"refs/tags/{tag}"))
    if remote_commit is None:
        raise ResearchError("upstream", f"tag {tag} not advertised upstream", blocked=True)
    if remote_commit != commit:
        raise ResearchError("upstream", f"tag {tag} is not the pinned commit", blocked=True)
    refspec = f"refs/tags/{tag}:refs/tags/{tag}"
    _git(source, "fetch", "--depth", "1", "--no-tags", repository, refspec)
    local_commit = _git(source, "rev-parse", f"refs/tags/{tag}^{{commit}}").strip()
    if local_commit != commit:
        raise ResearchError("upstream", "fetched tag object names another commit", blocked=True)
    tag_object = _git(source, "rev-parse", f"refs/tags/{tag}").strip()
    return {
        "tag": tag,
        "commit": commit,
        "tag_object": tag_object,
        "tag_type": _git(source, "cat-file", "-t", tag_object).strip(),
        "tree": _git(source, "rev-parse", f"{commit}^{{tree}}").strip(),
        "commit_date": _git(source, "show", "-s", "--format=%cI", commit).strip(),
        "remote_advertised_commit": remote_commit,
        "license_sha256": hashlib.sha256(
            _git(source, "show", f"{commit}:LICENSE").encode("utf-8")
        ).hexdigest(),
    }


def upstream_changes(source: Path, base: str, candidate: str) -> dict[str, Any]:
    """Counts only: which licence-like files and patched files changed between the tags."""
    status = _git(source, "diff", "--no-renames", "--name-status", base, candidate)
    names = [line.split("\t", 1) for line in status.splitlines() if "\t" in line]
    numstat: dict[str, tuple[str, str]] = {}
    for line in _git(source, "diff", "--no-renames", "--numstat", base, candidate).splitlines():
        added, removed, name = line.split("\t", 2)
        numstat[name] = (added, removed)
    return {
        "changed_files": len(names),
        "license_like_changes": sorted(
            f"{kind}:{name}" for kind, name in names if _LICENSE_NAME.search(name)
        ),
        "patched_file_changes": {
            name: {"added": numstat[name][0], "removed": numstat[name][1]}
            for name in PATCHED_FILES
            if name in numstat
        },
        "ggml_backend_dirs": sorted(
            {
                name.split("/")[2]
                for _kind, name in names
                if name.startswith("ggml/src/ggml-") and name.count("/") >= 3
            }
        ),
    }


def apply_patches(source: Path) -> dict[str, Any]:
    """Apply the product patches in product order; stop at the first anchor mismatch."""
    results: list[dict[str, str]] = []
    for label, function_name in PATCH_ORDER:
        function: Callable[[Path], None] = getattr(native, function_name)
        try:
            function(source)
        except (NativeBuildError, OSError) as exc:
            results.append({"patch": label, "status": "anchor_mismatch"})
            raise ResearchError("patch", f"{label}: {_first_line(str(exc))}", blocked=True) from exc
        results.append({"patch": label, "status": "applied"})
    return {"order": [label for label, _ in PATCH_ORDER], "results": results}


def patch_diff(source: Path) -> tuple[str, dict[str, dict[str, str]]]:
    diff = _git(source, "diff", "--binary", "--no-color", "--no-ext-diff")
    files: dict[str, dict[str, str]] = {}
    for line in _git(source, "diff", "--numstat").splitlines():
        added, removed, name = line.split("\t", 2)
        files[name] = {"added": added, "removed": removed}
    return hashlib.sha256(diff.encode("utf-8")).hexdigest(), files


def step_source(work_root: Path, repository: str, tag: str, commit: str) -> dict[str, Any]:
    source = _fresh_dir(work_root, "upstream")
    _git(source, "init", "-q")
    upstream = fetch_and_verify(source, repository, tag, commit)
    record: dict[str, Any] = {"upstream": upstream}
    # Baseline (current product pin) only for the change summary; never built here.
    try:
        baseline = fetch_and_verify(source, repository, WHISPER_CPP_TAG, WHISPER_CPP_COMMIT)
        record["baseline"] = {
            key: baseline[key] for key in ("tag", "commit", "tree", "license_sha256")
        }
        record["license_text_changed"] = baseline["license_sha256"] != upstream["license_sha256"]
        record["upstream_changes"] = upstream_changes(source, WHISPER_CPP_COMMIT, commit)
    except ResearchError as exc:
        record["baseline"] = {"status": "NOT_RUN", "reason": exc.stage}
    _git(source, "checkout", "-q", "--detach", commit)
    if _git(source, "status", "--porcelain").strip():
        raise ResearchError("upstream", "fresh checkout is not clean", blocked=True)
    record["patches"] = apply_patches(source)
    diff_sha256, files = patch_diff(source)
    for _label, function_name in PATCH_ORDER:  # re-application must be a no-op
        getattr(native, function_name)(source)
    record["patches"]["idempotent"] = patch_diff(source)[0] == diff_sha256
    record["patch_diff_sha256"] = diff_sha256
    record["patch_diff_files"] = files
    record["pin_change"] = (
        "none: the runner bypasses NativeBuilder._ensure_source; product pin "
        f"{WHISPER_CPP_TAG} {WHISPER_CPP_COMMIT[:12]} and patch level are unchanged"
    )
    record["product_patch_level"] = WHISPER_CPP_PATCH_LEVEL
    record["research_build_id"] = research_build_id(tag, commit, diff_sha256)
    return record


# --------------------------------------------------------------------------- step: build


def _payload(executable: Path, pattern: re.Pattern[str]) -> dict[str, Path]:
    """Same selection as ``native_dist.pack``: the CLI and the shared libraries beside it."""
    payload = {executable.name: executable}
    for candidate in sorted(executable.parent.iterdir()):
        if candidate.is_file() and pattern.fullmatch(candidate.name):
            payload[candidate.name] = candidate
    return payload


def step_build(work_root: Path, variant: str, nd: ModuleType) -> dict[str, Any]:
    source = work_root / "upstream"
    if not (source / ".git").is_dir():
        raise ResearchError("build", "source step has not run")
    builder = NativeBuilder(work_root)
    builder.source_dir = source  # candidate checkout; the product pin is not consulted
    openvino_dir = None
    if "openvino" in VARIANT_REQUIRES[variant]:
        check = native._probe_openvino_package()
        if not check.available:
            raise ResearchError("openvino", "OpenVINO package not installed")
        openvino_dir = native.resolve_openvino_cmake_dir()
    if "vulkan" in VARIANT_REQUIRES[variant] and not native.probe_glslc().available:
        raise ResearchError("vulkan", "glslc (Vulkan SDK) not found")
    flags = variant_flags(variant, openvino_dir)
    try:
        result = builder._build_variant(
            variant,
            builder._find_cmake(),
            flags,
            force=True,
            existing={},
            requires=VARIANT_REQUIRES[variant],
        )
    except NativeBuildError as exc:
        raise ResearchError("build", str(exc)) from exc
    payload = _payload(result.executable, nd._SHARED_LIBRARY)
    return {
        "cmake_flags": list(native._portable_cmake_flags(flags)),
        "requires": list(VARIANT_REQUIRES[variant]),
        "build_seconds": round(result.build_seconds or 0.0, 1),
        "executable": result.executable.name,
        "files": [
            {"path": name, "sha256": sha256_file(path), "size": path.stat().st_size}
            for name, path in sorted(payload.items())
        ],
        "provenance": {
            "build": nd._cmake_provenance(builder.build_dir(variant)),
            "dependencies": nd._dependency_versions(VARIANT_REQUIRES[variant]),
        },
    }


# --------------------------------------------------------------------------- step: smoke


def stage_files(
    work_root: Path, variant: str, build: Mapping[str, Any]
) -> tuple[Path, dict[str, Any]]:
    """Copy exactly the recorded files into a fresh folder and re-check every digest."""
    builder = NativeBuilder(work_root)
    built = builder.build_dir(variant)
    executable = next(built.glob(f"bin/**/{build['executable']}"), None)
    if executable is None:
        raise ResearchError("stage", "built executable missing")
    stage = _fresh_dir(work_root, f"stage-{variant}")
    for item in build["files"]:
        shutil.copy2(executable.parent / item["path"], stage / item["path"])
        if sha256_file(stage / item["path"]) != item["sha256"]:
            raise ResearchError("stage", f"digest changed while staging: {item['path']}")
    extra = sorted(
        path.name
        for path in stage.iterdir()
        if path.name not in {item["path"] for item in build["files"]}
    )
    if extra:
        raise ResearchError("stage", "unexpected files in the staging folder")
    manifest = {
        "platform": platform_key(),
        "files": [dict(item) for item in build["files"]],
        "backends": {variant: {"executable": build["executable"]}},
    }
    return stage, manifest


def private_body(args: Sequence[str]) -> bytes:
    """The worker's private stdin protocol (``whisper_cpp._run_process``)."""
    if any("\0" in arg for arg in args) or len(args) > 127:
        raise ResearchError("private_cli", "invalid private arguments")
    body = ("\0".join(args) + "\0").encode("utf-8")
    if len(body) > 1024 * 1024:
        raise ResearchError("private_cli", "private arguments exceed the limit")
    return body


def route_lines(stderr: str) -> dict[str, Any]:
    """Only the patch's fixed ``utteran ...`` route lines (no other stderr content)."""
    gpu_count: int | None = None
    encoder: set[str] = set()
    decoder: set[str] = set()
    for line in stderr.splitlines():
        if match := re.fullmatch(r"utteran gpu count (\d+)", line.strip()):
            gpu_count = int(match.group(1))
        elif match := re.search(r"utteran (encoder|decoder) (\S+)\s*$", line):
            (encoder if match.group(1) == "encoder" else decoder).add(match.group(2))
    return {"gpu_count": gpu_count, "encoder": sorted(encoder), "decoder": sorted(decoder)}


def token_json_summary(data: Mapping[str, Any]) -> dict[str, Any]:
    """Counts proving the full-JSON token offsets exist and stay inside their segment."""
    segments = tokens = with_offsets = inside = 0
    for raw in data.get("transcription", []):
        segments += 1
        offsets = raw.get("offsets", {})
        start, end = float(offsets.get("from", 0)), float(offsets.get("to", 0))
        for token in raw.get("tokens", []):
            tokens += 1
            token_offsets = token.get("offsets")
            if isinstance(token_offsets, Mapping) and {"from", "to"} <= set(token_offsets):
                with_offsets += 1
                low, high = float(token_offsets["from"]), float(token_offsets["to"])
                inside += int(start <= low <= high <= end)
    return {
        "segments": segments,
        "tokens": tokens,
        "tokens_with_offsets": with_offsets,
        "tokens_inside_segment": inside,
    }


def _run(
    command: Sequence[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
    stdin: bytes | None = None,
    timeout: float = 900,
) -> tuple[int, str, float]:
    started = time.monotonic()
    result = subprocess.run(
        list(command),
        input=stdin,
        stdin=None if stdin is not None else subprocess.DEVNULL,
        cwd=cwd,
        env=dict(env),
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    return (
        result.returncode,
        result.stderr.decode("utf-8", errors="replace"),
        time.monotonic() - started,
    )


def check_model(model: Path) -> None:
    if sha256_file(model) != SMOKE_MODEL_SHA256:
        raise ResearchError("model", "smoke model digest does not match the fixed revision")


def _base_args(model: Path, audio: Path, prefix: Path, variant: str) -> list[str]:
    args = [
        "-m",
        str(model.resolve()),
        "-f",
        str(audio.resolve()),
        "-l",
        "ja",
        "-t",
        "2",
        "-ojf",
        "-of",
        str(prefix),
    ]
    if variant == "cpu":
        args.append("--no-gpu")
    return args


def step_smoke(
    work_root: Path,
    variant: str,
    build: Mapping[str, Any],
    nd: ModuleType,
    *,
    runtime_dirs: Sequence[Path],
    model: Path | None,
    audio: Path | None,
) -> dict[str, Any]:
    stage, manifest = stage_files(work_root, variant, build)
    record: dict[str, Any] = {"staged_files": len(manifest["files"])}
    try:
        external = nd.check_dependencies(stage, manifest, variant)
    except nd.DistError as exc:
        raise ResearchError("pe_imports", str(exc)) from exc
    record["pe_imports"] = (
        {"status": "PASS", "external": external}
        if platform_key().startswith("win-")
        else {"status": "NOT_RUN", "reason": "non-windows host"}
    )
    try:  # the product's clean-PATH ``--help`` smoke, unchanged
        nd.smoke(stage, manifest, variant, runtime_dirs=runtime_dirs)
    except nd.DistError as exc:
        raise ResearchError("help", str(exc)) from exc
    record["clean_path_help"] = "PASS"
    if model is None or audio is None:
        record["inference"] = {"status": "NOT_RUN", "reason": "no model/audio given"}
        return record
    if variant != "cpu":
        record["inference"] = {"status": "NOT_RUN", "reason": "GPU inference needs real hardware"}
        return record
    check_model(model)
    try:  # the product's public ``-oj`` transcription smoke, unchanged
        nd.smoke(stage, manifest, variant, runtime_dirs=runtime_dirs, model=model, audio=audio)
    except nd.DistError as exc:
        raise ResearchError("smoke_transcription", str(exc)) from exc
    record["public_transcription"] = "PASS"

    env = nd._clean_env(stage, variant, runtime_dirs)
    env["UTTERAN_PRIVATE_NATIVE"] = "research-cpu"  # any value: CPU variant has no GPU identity
    runs = _fresh_dir(work_root, f"runs-{variant}")
    executable = str(stage / build["executable"])
    prefix = runs / "private"
    code, stderr, seconds = _run(
        [executable, "--utteran-stdin"],
        env=env,
        cwd=runs,
        stdin=private_body(_base_args(model, audio, prefix, variant)),
    )
    if code != 0:
        raise ResearchError("private_cli", f"private run exit {code}")
    try:
        data = json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResearchError("token_json", "private run wrote no JSON") from exc
    routes = route_lines(stderr)
    tokens = token_json_summary(data)
    record["private_stdin"] = {
        "exit_code": code,
        "seconds": round(seconds, 2),
        "routes": routes,
        "token_json": tokens,
    }
    if routes != {"gpu_count": 0, "encoder": ["CPU"], "decoder": ["CPU"]}:
        raise ResearchError("route", "private run route lines are not CPU/CPU with 0 GPUs")
    if not tokens["tokens"] or tokens["tokens_with_offsets"] != tokens["tokens"]:
        raise ResearchError("token_json", "full JSON tokens lack offsets")
    # The bounded parser must reject a body without the trailing NUL.
    bad_code, _stderr, _seconds = _run(
        [executable, "--utteran-stdin"], env=env, cwd=runs, stdin=b"-h", timeout=60
    )
    record["private_stdin"]["malformed_body_exit_code"] = bad_code
    if bad_code == 0:
        raise ResearchError("private_cli", "malformed private body was accepted")
    shutil.rmtree(runs, ignore_errors=True)  # holds recognised text; never kept
    return record


# --------------------------------------------------------------------------- step: fa/dtw


def audio_seconds(audio: Path) -> float:
    with wave.open(str(audio), "rb") as stream:
        return stream.getnframes() / float(stream.getframerate())


def words_from_json(
    data: Mapping[str, Any], *, drop_offsets: bool = False
) -> list[tuple[str, float, float]]:
    """Product conversion (``tokens_to_words``) per segment; optionally DTW-time only."""
    words: list[tuple[str, float, float]] = []
    for raw in data.get("transcription", []):
        offsets = raw.get("offsets", {})
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        if end <= start:
            continue
        tokens = raw.get("tokens", [])
        if drop_offsets:
            tokens = [{k: v for k, v in token.items() if k != "offsets"} for token in tokens]
        for word in tokens_to_words(tokens, segment_start=start, segment_end=end):
            words.append((word.text, word.start, word.end))
    return words


def word_metrics(words: Sequence[tuple[str, float, float]], duration: float) -> dict[str, Any]:
    starts = [start for _text, start, _end in words]
    return {
        "words": len(words),
        "monotonic_starts": all(a <= b for a, b in pairwise(starts)),
        "end_not_before_start": all(end >= start for _text, start, end in words),
        "inside_audio": all(0.0 <= start <= end <= duration + 0.01 for _t, start, end in words),
        "max_word_seconds": round(max((end - start for _t, start, end in words), default=0.0), 3),
    }


def compare_words(
    left: Sequence[tuple[str, float, float]], right: Sequence[tuple[str, float, float]]
) -> dict[str, Any]:
    same_text = [text for text, _s, _e in left] == [text for text, _s, _e in right]
    result: dict[str, Any] = {"same_word_texts": same_text, "identical": list(left) == list(right)}
    if same_text and left:
        deltas = [max(abs(a[1] - b[1]), abs(a[2] - b[2])) for a, b in zip(left, right, strict=True)]
        result["mean_abs_delta_s"] = round(sum(deltas) / len(deltas), 3)
        result["max_abs_delta_s"] = round(max(deltas), 3)
    return result


_FA_STATE = re.compile(r"flash[_ ]attn\s*=\s*(\d)")
_DTW_FA_WARNING = "dtw_token_timestamps is not supported with flash_attn"


def step_fa_dtw(
    work_root: Path,
    variant: str,
    build: Mapping[str, Any],
    nd: ModuleType,
    *,
    runtime_dirs: Sequence[Path],
    model: Path,
    audio: Path,
) -> dict[str, Any]:
    """#123 follow-up on one short synthetic fixture: FA (default) vs product ``--dtw``."""
    if variant != "cpu":
        return {"status": "NOT_RUN", "reason": "CPU only here; GPU values come from real hardware"}
    check_model(model)
    stage = work_root / f"stage-{variant}"
    env = nd._clean_env(stage, variant, runtime_dirs)
    runs = _fresh_dir(work_root, f"runs-fa-dtw-{variant}")
    duration = audio_seconds(audio)
    conditions = {"fa": [], "dtw": ["--dtw", SMOKE_DTW_PRESET, "--no-flash-attn"]}
    outputs: dict[str, dict[str, Any]] = {}
    record: dict[str, Any] = {
        "audio_seconds": round(duration, 3),
        "repetitions": 1,
        "conditions": {},
    }
    for name, extra in conditions.items():
        prefix = runs / name
        command = [str(stage / build["executable"]), *_base_args(model, audio, prefix, variant)]
        code, stderr, seconds = _run([*command, *extra], env=env, cwd=runs)
        if code != 0:
            raise ResearchError("fa_dtw", f"{name} run exit {code}")
        outputs[name] = json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8"))
        fa_values = sorted(set(_FA_STATE.findall(stderr)))
        words = words_from_json(outputs[name])
        record["conditions"][name] = {
            "seconds": round(seconds, 2),
            "flash_attn_reported": fa_values,
            "dtw_fa_warning": _DTW_FA_WARNING in stderr,
            "dtw_tokens": sum(
                int(int(token.get("t_dtw", -1)) >= 0)
                for raw in outputs[name].get("transcription", [])
                for token in raw.get("tokens", [])
            ),
            **word_metrics(words, duration),
        }
    fa_words, dtw_words = words_from_json(outputs["fa"]), words_from_json(outputs["dtw"])
    dtw_only = words_from_json(outputs["dtw"], drop_offsets=True)
    record["product_words_fa_vs_dtw"] = compare_words(fa_words, dtw_words)
    record["dtw_time_only_vs_offsets"] = {
        **compare_words(dtw_words, dtw_only),
        **{f"dtw_only_{k}": v for k, v in word_metrics(dtw_only, duration).items()},
    }
    shutil.rmtree(runs, ignore_errors=True)  # holds recognised text; never kept
    return record


# --------------------------------------------------------------------------- step: published


def step_published(work_root: Path, variant: str, build: Mapping[str, Any]) -> dict[str, Any]:
    """Compare the candidate file set with the published, pinned v1.9.2 asset (read only)."""
    from utteran_contracts.native_catalog import native_asset

    asset = native_asset(platform_key(), variant)
    if asset is None:
        return {"status": "NOT_RUN", "reason": "no pinned asset for this platform/variant"}
    target = _fresh_dir(work_root, f"published-{variant}") / "asset.zip"
    try:
        with urllib.request.urlopen(asset.url, timeout=120) as response:
            data = response.read(asset.size + 1)
    except OSError as exc:
        return {"status": "NOT_RUN", "reason": f"download failed: {type(exc).__name__}"}
    if len(data) != asset.size or hashlib.sha256(data).hexdigest() != asset.sha256:
        raise ResearchError("published", "published asset does not match the catalog pin")
    target.write_bytes(data)
    with zipfile.ZipFile(target) as archive:
        manifest_bytes = archive.read("manifest.json")
    if hashlib.sha256(manifest_bytes).hexdigest() != asset.manifest_sha256:
        raise ResearchError("published", "published manifest does not match the catalog pin")
    published = json.loads(manifest_bytes)
    old = {
        item["path"]: item["size"]
        for item in published["files"]
        if not item["path"].startswith("licenses/")
    }
    new = {item["path"]: item["size"] for item in build["files"]}
    return {
        "status": "PASS",
        "published_build_id": published["distribution"]["build_id"],
        "added": sorted(set(new) - set(old)),
        "removed": sorted(set(old) - set(new)),
        "size_bytes": {"published": sum(old.values()), "candidate": sum(new.values())},
    }


# --------------------------------------------------------------------------- main


def host_summary() -> dict[str, Any]:
    return {
        "platform": platform_key(),
        "system": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "runner_image": os.environ.get("IMAGEOS"),
        "runner_image_version": os.environ.get("IMAGEVERSION"),
        "ci_run": _ci_run(),
    }


def _ci_run() -> str | None:
    server, repository, run_id = (
        os.environ.get(name) for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    )
    if server and repository and run_id:
        return f"{server}/{repository}/actions/runs/{run_id}"
    return None


def run(args: argparse.Namespace) -> int:
    steps = [step.strip() for step in args.steps.split(",") if step.strip()]
    unknown = sorted(set(steps) - set(STEPS))
    if unknown:
        raise SystemExit(f"unknown steps: {', '.join(unknown)}")
    work_root = prepare_work_root(args.work_root)
    scrub = Scrubber((work_root, "<work-root>"), (_REPO_ROOT, "<repo>"))
    nd = load_native_dist()
    evidence: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "research_only": True,
        "not_a_release": True,
        "variant": args.variant,
        "candidate": {"tag": args.tag, "commit": args.commit, "repository": args.repository},
        "product_pin": {
            "tag": WHISPER_CPP_TAG,
            "commit": WHISPER_CPP_COMMIT,
            "build_id": native_build_id(),
        },
        "utteran_source": utteran_source(),
        "host": host_summary(),
        "steps": {},
    }
    status = 0
    build: dict[str, Any] | None = None
    for step in STEPS:
        if step not in steps:
            evidence["steps"][step] = {"status": "NOT_RUN", "reason": "not requested"}
            continue
        if status:
            evidence["steps"][step] = {"status": "NOT_RUN", "reason": "earlier step failed"}
            continue
        started = time.monotonic()
        try:
            if step == "source":
                record = step_source(work_root, args.repository, args.tag, args.commit)
            elif step == "build":
                record = build = step_build(work_root, args.variant, nd)
            elif build is None:
                raise ResearchError(step, "build step has not run")
            elif step == "smoke":
                record = step_smoke(
                    work_root,
                    args.variant,
                    build,
                    nd,
                    runtime_dirs=args.runtime_dir,
                    model=args.model,
                    audio=args.audio,
                )
            elif step == "fa_dtw":
                if args.model is None or args.audio is None:
                    record = {"status": "NOT_RUN", "reason": "no model/audio given"}
                else:
                    record = step_fa_dtw(
                        work_root,
                        args.variant,
                        build,
                        nd,
                        runtime_dirs=args.runtime_dir,
                        model=args.model,
                        audio=args.audio,
                    )
            else:
                record = step_published(work_root, args.variant, build)
            record.setdefault("status", "PASS")
        except (ResearchError, OSError, subprocess.SubprocessError, ValueError) as exc:
            stage = exc.stage if isinstance(exc, ResearchError) else type(exc).__name__
            blocked = isinstance(exc, ResearchError) and exc.blocked
            record = {
                "status": "BLOCKED" if blocked else "FAIL",
                "stage": stage,
                "detail": scrub(_first_line(str(exc))),
            }
            print(f"[{step}] {record['status']} at {stage}: {record['detail']}", file=sys.stderr)
            status = 2 if blocked else 1
        record["seconds"] = round(time.monotonic() - started, 1)
        evidence["steps"][step] = record
        print(f"[{step}] {record['status']}", file=sys.stderr)
    text = scrub(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True))
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(text + "\n", encoding="utf-8")
    return status


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="run research steps for one variant")
    run_parser.add_argument("--variant", choices=VARIANT_NAMES, required=True)
    run_parser.add_argument("--work-root", type=Path, required=True)
    run_parser.add_argument("--evidence", type=Path, required=True)
    run_parser.add_argument("--tag", default=CANDIDATE_TAG)
    run_parser.add_argument("--commit", default=CANDIDATE_COMMIT)
    run_parser.add_argument("--repository", default=WHISPER_CPP_REPOSITORY)
    run_parser.add_argument("--steps", default=",".join(STEPS))
    run_parser.add_argument("--model", type=Path, default=None)
    run_parser.add_argument("--audio", type=Path, default=None)
    run_parser.add_argument("--runtime-dir", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    if (args.model is None) != (args.audio is None):
        parser.error("--model and --audio go together")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
