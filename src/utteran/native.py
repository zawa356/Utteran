"""whisper.cpp native build orchestration (Phase 3a infrastructure only).

This module fetches whisper.cpp at a pinned tag/commit and builds one or more
CMake configurations (`cpu`, `openvino`, `vulkan`, `openvino_vulkan`) beside
it. Phase 3a stops at "the build succeeds and a manifest is recorded" -
actually invoking the resulting `whisper-cli` for transcription is Phase 3b.

Design notes (see `AISTATE.md` Step 0 / Step 5 for the investigation behind
these choices):

- Build artifacts are shared across all profile venvs (the whisper.cpp binary
  itself does not depend on torch), so they live under one OS-keyed
  `native_dir`, independent of `profiles.py`'s per-profile venv layout.
- The manifest never stores the OpenVINO runtime DLL directory. That
  directory lives inside whichever venv's `site-packages/openvino/libs` is
  currently active, and differs per profile; baking one profile's path in
  would break every other profile. `resolve_runtime_library_dirs()` looks
  this up fresh from the *current* environment at call time instead.
- CMake is invoked with the multi-config "Visual Studio 17 2022" generator
  on Windows rather than Ninja, specifically so a build can run from a plain
  PowerShell/cmd session: this generator locates the MSVC toolchain itself
  (via the same mechanism as `vswhere`), unlike Ninja, which requires the
  compiler environment (`vcvars64.bat`) to already be sourced in the calling
  process. Verified against this whisper.cpp checkout (v1.9.2) for the
  `cpu` configuration.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utteran.errors import DependencyError
from utteran_paths import resolve_data_paths

MANIFEST_SCHEMA_VERSION = 1
_OPENVINO_DIR_FLAG = "-DOpenVINO_DIR="


def _portable_cmake_flags(flags: Sequence[str]) -> tuple[str, ...]:
    """Remove profile-specific paths before comparing or persisting flags."""
    return tuple(
        f"{_OPENVINO_DIR_FLAG}<resolved-at-build-time>"
        if flag.startswith(_OPENVINO_DIR_FLAG)
        else flag
        for flag in flags
    )


WHISPER_CPP_TAG = "v1.9.2"
WHISPER_CPP_COMMIT = "306c88f4d1286aec1bf96e544632897886af5501"
LEGACY_WHISPER_CPP_PATCH_LEVEL = "utteran-token-json-original-timeline-v1"
PREVIOUS_PRIVATE_PATCH_LEVEL = "utteran-token-json-original-timeline-private-cli-v2"
WHISPER_CPP_PATCH_LEVEL = "utteran-token-json-original-timeline-private-cli-v3"
WHISPER_CPP_REPOSITORY = "https://github.com/ggml-org/whisper.cpp.git"

_TOKEN_JSON_CURRENT_OLD = (
    "                            auto tok = whisper_full_get_token_data(ctx, i, j);\n"
    "                            merged_token m{ whisper_token_to_str(ctx, tok.id), "
    "tok, tok.t1 };"
)
_TOKEN_JSON_CURRENT_NEW = (
    "                            auto tok = whisper_full_get_token_data(ctx, i, j);\n"
    "                            tok.t0 = whisper_full_get_token_t0(ctx, i, j);\n"
    "                            tok.t1 = whisper_full_get_token_t1(ctx, i, j);\n"
    "                            merged_token m{ whisper_token_to_str(ctx, tok.id), "
    "tok, tok.t1 };"
)
_TOKEN_JSON_NEXT_OLD = (
    "                                auto tok_next = whisper_full_get_token_data("
    "ctx, i, j);\n"
    "                                m.text += whisper_token_to_str(ctx, tok_next.id);"
)
_TOKEN_JSON_NEXT_NEW = (
    "                                auto tok_next = whisper_full_get_token_data("
    "ctx, i, j);\n"
    "                                tok_next.t0 = whisper_full_get_token_t0(ctx, i, j);\n"
    "                                tok_next.t1 = whisper_full_get_token_t1(ctx, i, j);\n"
    "                                m.text += whisper_token_to_str(ctx, tok_next.id);"
)

#: Public backend name -> short on-disk build-directory slug. Kept short
#: because ggml's Vulkan shader-gen sub-build nests very deep
#: (vulkan-shaders-gen-prefix/.../CMakeFiles/CMakeScratch/TryCompile-.../),
#: and MSVC's FileTracker can exceed MAX_PATH even under a long build root.
_BUILD_DIR_SLUGS: dict[str, str] = {
    "cpu": "cpu",
    "openvino": "ov",
    "vulkan": "vk",
    "openvino_vulkan": "ovvk",
}
VARIANT_NAMES: tuple[str, ...] = ("cpu", "openvino", "vulkan", "openvino_vulkan")

#: Distribution builds (#8 H7) must not inherit the CI runner's CPU: ggml's
#: GGML_NATIVE=OFF keeps its default x86-64 baseline (SSE4.2/AVX/AVX2/BMI2/FMA/F16C).
DIST_CPU_BASELINE = "x86-64-avx2"
DIST_CMAKE_FLAGS: tuple[str, ...] = ("-DGGML_NATIVE=OFF",)

_ENV_NATIVE_DIR = "UTTERAN_NATIVE_DIR"


class NativeBuildError(DependencyError):
    """A native build prerequisite or step failed."""


@dataclass(frozen=True)
class PrerequisiteCheck:
    """Whether one build/runtime prerequisite is satisfiable, and why not."""

    available: bool
    detail: str | None = None


@dataclass(frozen=True)
class BuildResult:
    """One successfully built (or reused) whisper.cpp variant."""

    name: str
    executable: Path
    cmake_flags: tuple[str, ...]
    requires: tuple[str, ...] = ()
    build_seconds: float | None = None


def default_native_dir() -> Path:
    """Short home-relative default; `platformdirs.user_data_dir` gets long on Windows."""
    return resolve_data_paths().native


def resolve_native_dir(configured: Path | None = None) -> Path:
    """Resolve explicit config > UTTERAN_NATIVE_DIR > the short home default."""
    if configured is not None:
        return configured.expanduser()
    if environment := os.environ.get(_ENV_NATIVE_DIR):
        return Path(environment).expanduser()
    return default_native_dir()


def platform_key() -> str:
    """Return an `<os>-<arch>` key used to keep native builds OS-specific."""
    system = "win" if platform.system() == "Windows" else platform.system().lower()
    machine = platform.machine().lower()
    arch = "amd64" if machine in {"amd64", "x86_64"} else machine
    return f"{system}-{arch}"


class ProcessRunner:
    """Thin subprocess wrapper so tests can substitute a fake runner."""

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run one command, always capturing text output and never raising on exit code.

        cmake/git/vswhere output is decoded as UTF-8 with lossy replacement
        rather than `text=True`'s locale-dependent default: on a Japanese
        (cp932) Windows console, that default fails with `UnicodeDecodeError`
        deep inside a subprocess reader thread the moment the child writes
        any byte sequence cp932 can't parse (observed with a real MSVC/CMake
        build - see AISTATE.md Step 5), silently losing the process's output
        without raising in the calling thread.
        """
        return subprocess.run(
            list(command),
            cwd=str(cwd) if cwd is not None else None,
            env=dict(env) if env is not None else None,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )


def probe_glslc() -> PrerequisiteCheck:
    """Check the Vulkan shader compiler required to *build* the vulkan variant.

    This is a build-time prerequisite distinct from `probe_vulkan_runtime()`
    below. A machine can have a usable Vulkan driver (`vulkaninfo` succeeds)
    without the Vulkan SDK's `glslc` installed, and vice versa - confirmed
    on the Phase 3a investigation machine (see AISTATE.md I-3).
    """
    executable = shutil.which("glslc") or shutil.which("glslc.exe")
    if executable is None:
        return PrerequisiteCheck(
            False,
            "glslcが見つかりません。Vulkan buildに必要なheaders、vulkan-1 library、glslcを含む"
            "LunarG Vulkan SDKを https://vulkan.lunarg.com/sdk/home から導入し、"
            "新しいターミナルで再試行してください。GPUドライバ同梱のVulkan Runtimeだけでは"
            "ビルドできません。",
        )
    return PrerequisiteCheck(True)


def probe_vulkan_runtime(
    runner: ProcessRunner | None = None,
) -> tuple[PrerequisiteCheck, str | None]:
    """Check whether a Vulkan device is usable at runtime, and its name."""
    check, device, _count = probe_vulkan_runtime_devices(runner)
    return check, device


def probe_vulkan_runtime_devices(
    runner: ProcessRunner | None = None,
) -> tuple[PrerequisiteCheck, str | None, int | None]:
    """Vulkan runtime check, display label and number of non-CPU Vulkan devices.

    vulkaninfo's order is not tied to any GPU selection and whisper.cpp is always given
    ggml's ``--device 0``. With exactly one Vulkan GPU the label is its name; with more,
    no specific GPU is claimed (H2C-ADD-02) because device 0 is not attested to any of them.
    Software (CPU-type) Vulkan devices are not counted.
    """
    executable = shutil.which("vulkaninfo") or shutil.which("vulkaninfo.exe")
    if executable is None:
        return PrerequisiteCheck(False, "vulkaninfo が見つかりません。"), None, None
    result = (runner or ProcessRunner()).run([executable, "--summary"], timeout=15)
    if result.returncode != 0:
        return (
            PrerequisiteCheck(False, f"vulkaninfo が失敗しました (exit={result.returncode})"),
            None,
            None,
        )
    # vulkaninfo --summary prints deviceType *before* deviceName inside each "GPUn:"
    # block, so keys are grouped per device record, never attached to a neighbour.
    records: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        if re.match(r"^\s*GPU\d+\s*:\s*$", line):
            records.append({})
            continue
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or key not in {"deviceName", "deviceType"}:
            continue
        if not records or key in records[-1]:
            records.append({})  # no headers: a repeated key starts the next device
        records[-1][key] = value.strip()
    devices = [record for record in records if "deviceName" in record]
    if len(devices) != len([record for record in records if record]):
        # A device without a name: the listing is ambiguous, so claim nothing.
        return PrerequisiteCheck(True), None, None
    names = [record["deviceName"] for record in devices]
    cpu_type = [record.get("deviceType", "").upper().endswith("TYPE_CPU") for record in devices]
    gpus = [name for name, is_cpu in zip(names, cpu_type, strict=True) if not is_cpu]
    if not names:
        return PrerequisiteCheck(True), None, 0
    if len(gpus) == 1:
        return PrerequisiteCheck(True), gpus[0], 1
    if not gpus:
        # Only software devices: keep the historical first-name report, never a GPU claim.
        return PrerequisiteCheck(True), names[0], 0
    return PrerequisiteCheck(True), f"Vulkan GPU 0 (個体未確認, {len(gpus)}台検出)", len(gpus)


def probe_openvino_gpu() -> tuple[PrerequisiteCheck, str | None]:
    """Check whether the openvino package can see a GPU-class device."""
    if importlib.util.find_spec("openvino") is None:
        return PrerequisiteCheck(False, "openvino パッケージがありません。"), None
    try:
        import openvino as ov

        core = ov.Core()
        gpu_devices = [name for name in core.available_devices if name.upper().startswith("GPU")]
        if not gpu_devices:
            return PrerequisiteCheck(False, "OpenVINOからGPUが認識されていません。"), None
        try:
            full_name = str(core.get_property(gpu_devices[0], "FULL_DEVICE_NAME"))
        except Exception:  # device plugins expose different property sets
            full_name = gpu_devices[0]
        return PrerequisiteCheck(True), full_name
    except Exception as exc:  # report any OpenVINO init failure as unavailable
        return PrerequisiteCheck(False, f"OpenVINO初期化に失敗しました: {exc}"), None


def _probe_openvino_package() -> PrerequisiteCheck:
    """Compile-only check: the openvino package is importable (no device needed)."""
    if importlib.util.find_spec("openvino") is None:
        return PrerequisiteCheck(False, "openvino パッケージがありません。")
    return PrerequisiteCheck(True)


def resolve_openvino_cmake_dir() -> Path | None:
    """Resolve the openvino pip package's CMake config directory.

    `openvino.get_cmake_path()` does not exist on every openvino release
    (confirmed absent in 2026.2.1 - see AISTATE.md Step 0); fall back to the
    package-relative `cmake/` directory the reference implementation uses,
    and verify `OpenVINOConfig.cmake` is actually there before trusting it.
    """
    try:
        import openvino
    except ImportError:
        return None
    package_dir = Path(openvino.__file__).resolve().parent
    get_cmake_path = getattr(openvino, "get_cmake_path", None)
    cmake_dir = (
        Path(get_cmake_path()).resolve() if callable(get_cmake_path) else package_dir / "cmake"
    )
    if not (cmake_dir / "OpenVINOConfig.cmake").is_file():
        return None
    return cmake_dir


def resolve_openvino_runtime_dirs() -> tuple[Path, ...]:
    """Resolve the openvino runtime DLL/so directories from the *current* venv.

    Never persisted to the manifest: see the module docstring.
    """
    try:
        import openvino
    except ImportError:
        return ()
    package_dir = Path(openvino.__file__).resolve().parent
    candidates = (package_dir / "libs", package_dir.parent / "openvino" / "libs")
    return tuple(dict.fromkeys(path for path in candidates if path.is_dir()))


def resolve_runtime_library_dirs(name: str) -> tuple[Path, ...]:
    """Resolve one variant's runtime library directories from this environment."""
    if name in {"openvino", "openvino_vulkan"}:
        return resolve_openvino_runtime_dirs()
    return ()


def _patch_whisper_cpp_token_json(source_dir: Path) -> None:
    """Make v1.9.2 full JSON use its original-timeline VAD token getters."""
    cli_path = source_dir / "examples" / "cli" / "cli.cpp"
    try:
        source = cli_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise NativeBuildError(f"whisper.cpp CLI sourceを読めません: {exc}") from exc
    if _TOKEN_JSON_CURRENT_NEW in source and _TOKEN_JSON_NEXT_NEW in source:
        return
    if source.count(_TOKEN_JSON_CURRENT_OLD) != 1 or source.count(_TOKEN_JSON_NEXT_OLD) != 1:
        raise NativeBuildError(
            "whisper.cpp token JSON patchの適用位置が期待したv1.9.2 sourceと一致しません。"
        )
    patched = source.replace(_TOKEN_JSON_CURRENT_OLD, _TOKEN_JSON_CURRENT_NEW).replace(
        _TOKEN_JSON_NEXT_OLD, _TOKEN_JSON_NEXT_NEW
    )
    try:
        cli_path.write_text(patched, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise NativeBuildError(f"whisper.cpp token JSON patchを書き込めません: {exc}") from exc


_PRIVATE_CLI_ANCHOR = "    if (whisper_params_parse(argc, argv, params) == false) {"
_PRIVATE_CLI_CODE = r"""    // Bounded NUL-delimited UTF-8 arguments through the worker pipe.
    std::vector<std::string> utteran_args;
    std::vector<char *> utteran_argv;
    const bool utteran_private = argc == 2 && std::string(argv[1]) == "--utteran-stdin";
    if (utteran_private) {
        size_t gpus = 0;
        for (size_t i = 0; i < ggml_backend_dev_count(); ++i) {
            auto * device = ggml_backend_dev_get(i);
            auto type = ggml_backend_dev_type(device);
            if (type == GGML_BACKEND_DEVICE_TYPE_GPU || type == GGML_BACKEND_DEVICE_TYPE_IGPU) {
                ++gpus;
                fprintf(stderr, "utteran device %s|%s\n",
                    ggml_backend_dev_name(device), ggml_backend_dev_description(device));
            }
        }
        fprintf(stderr, "utteran gpu count %zu\n", gpus);
#if defined(_WIN32)
        if (_setmode(_fileno(stdin), _O_BINARY) == -1) {
            return 1;
        }
#endif
        utteran_args.emplace_back(argv[0]);
        std::string arg;
        size_t bytes = 0;
        int ch;
        while ((ch = fgetc(stdin)) != EOF) {
            if (++bytes > 1024 * 1024 || utteran_args.size() > 128) {
                return 1;
            }
            if (ch == 0) {
                utteran_args.push_back(std::move(arg));
                arg.clear();
            } else {
                arg.push_back(static_cast<char>(ch));
            }
        }
        if (ferror(stdin) || !arg.empty() || utteran_args.size() < 2) {
            return 1;
        }
        for (auto & value : utteran_args) {
            utteran_argv.push_back(&value[0]);
        }
        argc = static_cast<int>(utteran_argv.size());
        utteran_argv.push_back(nullptr);
        argv = utteran_argv.data();
    }

"""


def _patch_whisper_cpp_private_cli(source_dir: Path) -> None:
    cli_path = source_dir / "examples" / "cli" / "cli.cpp"
    source = cli_path.read_text(encoding="utf-8")
    if _PRIVATE_CLI_CODE in source:
        return
    if source.count(_PRIVATE_CLI_ANCHOR) != 1:
        raise NativeBuildError("whisper.cpp private CLI patch anchor mismatch")
    headers = "#if defined(_WIN32)\n#include <fcntl.h>\n#include <io.h>\n#endif\n"
    patched = headers + source.replace(_PRIVATE_CLI_ANCHOR, _PRIVATE_CLI_CODE + _PRIVATE_CLI_ANCHOR)
    cli_path.write_text(patched, encoding="utf-8", newline="\n")


def _replace_source(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    if text.count(old) != 1:
        raise NativeBuildError("whisper.cpp route patch anchor mismatch")
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def _patch_whisper_cpp_build_layout(source_dir: Path) -> None:
    # ExternalProject's default prefix nests the shader compiler's own MSVC
    # try-compile under ggml/src/ggml-vulkan. FileTracker still has a path limit
    # even when Python/CMake accept the managed data root's longer path.
    anchor = "    ExternalProject_Add(\n        vulkan-shaders-gen\n"
    _replace_source(
        source_dir / "ggml" / "src" / "ggml-vulkan" / "CMakeLists.txt",
        anchor,
        anchor + "        PREFIX ${CMAKE_BINARY_DIR}/sg\n",
    )


def _patch_whisper_cpp_routes(source_dir: Path) -> None:
    # The selected backend can fail or leave heavy operations on the CPU.
    # Observe the graph output's scheduled backend after successful execution.
    core = source_dir / "src" / "whisper.cpp"
    for tensor, anchor, label in (
        ("wstate.embd_enc", "    }\n\n    // cross\n", "encoder"),
        ("logits", "    }\n\n    logits_out.resize(n_tokens*n_vocab);", "decoder"),
    ):
        old = (
            "        if (!ggml_graph_compute_helper(sched, gf, n_threads)) {\n"
            "            return false;\n        }\n" + anchor
        )
        new = (
            "        if (!ggml_graph_compute_helper(sched, gf, n_threads, false)) {\n"
            "            return false;\n        }\n"
            '        if (getenv("UTTERAN_PRIVATE_NATIVE")) {\n'
            "            auto * route = ggml_backend_sched_get_tensor_backend(\n"
            f"                sched, {tensor});\n"
            "            bool mixed = false;\n"
            "            for (int i = 0; i < ggml_graph_n_nodes(gf); ++i) {\n"
            "                auto * node = ggml_graph_node(gf, i);\n"
            "                if (node->op == GGML_OP_MUL_MAT || node->op == GGML_OP_MUL_MAT_ID) {\n"
            "                    auto * actual = ggml_backend_sched_get_tensor_backend(\n"
            "                        sched, node);\n"
            "                    mixed |= actual != route;\n"
            "                }\n"
            "            }\n"
            f'            WHISPER_LOG_INFO("utteran {label} %s\\n",\n'
            '                route && !mixed ? ggml_backend_name(route) : "unknown");\n'
            "        }\n"
            "        ggml_backend_sched_reset(sched);\n" + anchor
        )
        _replace_source(core, old, new)
    _replace_source(
        core,
        "            whisper_openvino_encode(wstate.ctx_openvino, mel, wstate.embd_enc);",
        "            if (!whisper_openvino_encode(wstate.ctx_openvino, mel, wstate.embd_enc)) {\n"
        "                return false;\n            }",
    )
    ov = source_dir / "src" / "openvino" / "whisper-openvino-encoder.cpp"
    _replace_source(
        ov,
        "    ov::InferRequest inferRequest;",
        "    ov::InferRequest inferRequest;\n    bool gpu = false;",
    )
    previous_route_check = (
        '        if (const char * expected = getenv("UTTERAN_PRIVATE_NATIVE")) {\n'
        "            const auto routes = compiledModel.get_property(ov::execution_devices);\n"
        "            const auto devices = core.get_available_devices();\n"
        "            size_t gpu_count = 0;\n"
        "            for (const auto & candidate : devices) {\n"
        '                if (candidate == "GPU" || candidate.rfind("GPU.", 0) == 0) {\n'
        "                    ++gpu_count;\n"
        "                }\n"
        "            }\n"
        "            context->gpu = gpu_count == 1 && routes.size() == 1 &&\n"
        '                (routes[0] == "GPU" || routes[0] == "GPU.0") &&\n'
        "                core.get_property(routes[0], ov::device::full_name) == expected;\n"
        "        }\n"
        "        context->inferRequest = compiledModel.create_infer_request();"
    )
    route_check = previous_route_check.replace(
        "            context->gpu = gpu_count == 1 && routes.size() == 1 &&\n"
        '                (routes[0] == "GPU" || routes[0] == "GPU.0") &&\n'
        "                core.get_property(routes[0], ov::device::full_name) == expected;\n",
        "            if (gpu_count == 1 && routes.size() == 1 &&\n"
        '                (routes[0] == "GPU" || routes[0] == "GPU.0")) {\n'
        '                const char * expected_luid = getenv("UTTERAN_PRIVATE_NATIVE_LUID");\n'
        "                const auto luid = core.get_property(routes[0], ov::device::luid);\n"
        "                std::string actual_luid;\n"
        '                const char * hex = "0123456789abcdef";\n'
        "                for (auto byte : luid.luid) {\n"
        "                    actual_luid += hex[byte >> 4];\n"
        "                    actual_luid += hex[byte & 15];\n"
        "                }\n"
        "                context->gpu = expected_luid && actual_luid == expected_luid &&\n"
        "                    core.get_property(routes[0], ov::device::full_name) == expected;\n"
        "            }\n",
    )
    _replace_source(
        ov,
        previous_route_check
        if previous_route_check in ov.read_text(encoding="utf-8")
        else "        context->inferRequest = compiledModel.create_infer_request();",
        route_check,
    )
    _replace_source(
        ov,
        "        ctx->inferRequest.infer();",
        "        ctx->inferRequest.infer();\n"
        '        if (getenv("UTTERAN_PRIVATE_NATIVE")) {\n'
        '            const char * route = ctx->gpu ? "OpenVINO-GPU" : "unknown";\n'
        '            fprintf(stderr, "utteran encoder %s\\n", route);\n'
        "        }",
    )


DIST_MANIFEST_NAME = "manifest.json"


def _sha256_path(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def distribution_tree_intact(directory: Path, files: Any, manifest_sha256: Any) -> bool:
    """True only if ``directory`` holds exactly the listed files (plus the archive manifest).

    Every entry must be a regular file (no link, junction or extra folder) with the
    recorded size and SHA-256. Anything missing, changed or added makes it False.
    """
    if not isinstance(files, list) or not files or not isinstance(manifest_sha256, str):
        return False
    expected: dict[str, tuple[Any, Any]] = {DIST_MANIFEST_NAME: (None, manifest_sha256)}
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            return False
        expected[item["path"]] = (item.get("size"), item.get("sha256"))
    try:
        if directory.is_symlink() or not directory.is_dir():
            return False
        found: set[str] = set()
        for root, folders, names in os.walk(directory, followlinks=False):
            base = Path(root)
            for name in folders:
                folder = base / name
                if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
                    return False
            for name in names:
                path = base / name
                if path.is_symlink() or not path.is_file():
                    return False
                found.add(path.relative_to(directory).as_posix())
        if found != set(expected):
            return False
        for name, (size, sha256) in expected.items():
            path = directory / name
            if size is not None and path.stat().st_size != size:
                return False
            if _sha256_path(path) != sha256:
                return False
    except OSError:
        return False
    return True


class NativeBuilder:
    """Fetch whisper.cpp once and build the requested variants beside it."""

    def __init__(self, native_dir: Path, *, runner: ProcessRunner | None = None) -> None:
        self.native_dir = native_dir
        self.runner = runner or ProcessRunner()
        self.platform = platform_key()
        self.platform_dir = native_dir / self.platform
        self.source_dir = self.platform_dir / "src"
        self.manifest_path = self.platform_dir / "manifest.json"

    def build_dir(self, variant: str) -> Path:
        """Return the short on-disk build directory for one variant."""
        return self.platform_dir / _BUILD_DIR_SLUGS[variant]

    def load_manifest(self) -> dict[str, Any]:
        """Read a manifest matching the pinned whisper.cpp commit, else {}."""
        if not self.manifest_path.is_file():
            return {}
        try:
            with self.manifest_path.open(encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        whisper_cpp = data.get("whisper_cpp")
        if (
            not isinstance(whisper_cpp, dict)
            or whisper_cpp.get("commit") != WHISPER_CPP_COMMIT
            or whisper_cpp.get("patch_level")
            not in {
                LEGACY_WHISPER_CPP_PATCH_LEVEL,
                PREVIOUS_PRIVATE_PATCH_LEVEL,
                WHISPER_CPP_PATCH_LEVEL,
            }
        ):
            return {}
        return data

    def local_executable(self, manifest: Mapping[str, Any], variant: str) -> Path | None:
        """The recorded binary when its path/patch level fit; no prebuilt trust check."""
        if variant not in VARIANT_NAMES:
            return None
        backends = manifest.get("backends")
        entry = backends.get(variant) if isinstance(backends, dict) else None
        if not isinstance(entry, dict) or entry.get("patch_level") != WHISPER_CPP_PATCH_LEVEL:
            return None
        path = Path(str(entry.get("executable", "")))
        if (
            not path.is_absolute()
            or not path.is_file()
            or not path.resolve().is_relative_to(self.build_dir(variant).resolve())
            or path.name not in {"whisper-cli.exe", "whisper-cli"}
        ):
            return None
        return path

    def worker_executable(self, manifest: Mapping[str, Any], variant: str) -> Path | None:
        """Resolve a runnable binary; the single entry check for every run path.

        A local build keeps its existing checks. A prebuilt entry (#8 H7) is used only
        when it is exactly the asset pinned in the shipped catalog: pinned archive and
        manifest digests, the exact file set, the executable and this host's
        compatibility (AVX2, OpenVINO version). A developer fixture catalog is never
        trusted here, so a fixture install is not runnable (fail closed).
        """
        path = self.local_executable(manifest, variant)
        if path is None:
            return None
        entry = manifest["backends"][variant]
        if "distribution" not in entry:
            return path
        from utteran import native_dist
        from utteran_contracts.native_catalog import native_asset

        asset = native_asset(self.platform, variant)
        if asset is None or not native_dist.distribution_runnable(self, variant, entry, asset):
            return None
        return path

    def build_all(
        self,
        *,
        variants: Sequence[str] = VARIANT_NAMES,
        force: bool = False,
        distribution: bool = False,
    ) -> dict[str, Any]:
        """Build every requested, prerequisite-satisfying variant; skip the rest.

        ``distribution`` is the explicit developer/CI compile-only path (#8 H7):
        it skips the build-time OpenVINO *GPU* probe (CI has no GPU; the package
        and its CMake config are still required) and builds for the portable CPU
        baseline. Runtime device/route/readiness checks are untouched.
        """
        self._ensure_source(force=force)
        extra = DIST_CMAKE_FLAGS if distribution else ()
        cmake = self._find_cmake()
        existing = self.load_manifest()
        results: dict[str, BuildResult] = {}
        errors: dict[str, str] = {}
        requested = set(variants)

        if "cpu" in requested:
            try:
                results["cpu"] = self._build_variant(
                    "cpu",
                    cmake,
                    ("-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=OFF", *extra),
                    force=force,
                    existing=existing,
                )
            except NativeBuildError as exc:
                errors["cpu"] = str(exc)

        openvino_ok = False
        if "openvino" in requested or "openvino_vulkan" in requested:
            check = _probe_openvino_package() if distribution else probe_openvino_gpu()[0]
            openvino_dir = resolve_openvino_cmake_dir() if check.available else None
            if not check.available:
                errors["openvino"] = check.detail or "OpenVINOが利用できません。"
            elif openvino_dir is None:
                errors["openvino"] = "OpenVINOのCMake構成が見つかりません。"
            elif "openvino" in requested:
                try:
                    results["openvino"] = self._build_variant(
                        "openvino",
                        cmake,
                        (
                            "-DWHISPER_OPENVINO=ON",
                            "-DGGML_VULKAN=OFF",
                            f"-DOpenVINO_DIR={openvino_dir}",
                            *extra,
                        ),
                        force=force,
                        existing=existing,
                        requires=("openvino",),
                    )
                    openvino_ok = True
                except NativeBuildError as exc:
                    errors["openvino"] = str(exc)
            else:
                openvino_ok = True
        else:
            openvino_dir = None

        vulkan_ok = False
        if "vulkan" in requested or "openvino_vulkan" in requested:
            glslc_check = probe_glslc()
            if not glslc_check.available:
                errors["vulkan"] = glslc_check.detail or "glslc が見つかりません。"
            elif "vulkan" in requested:
                try:
                    results["vulkan"] = self._build_variant(
                        "vulkan",
                        cmake,
                        ("-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=ON", *extra),
                        force=force,
                        existing=existing,
                        requires=("vulkan",),
                    )
                    vulkan_ok = True
                except NativeBuildError as exc:
                    errors["vulkan"] = str(exc)
            else:
                vulkan_ok = True

        if "openvino_vulkan" in requested:
            if openvino_dir is not None and openvino_ok and vulkan_ok:
                try:
                    results["openvino_vulkan"] = self._build_variant(
                        "openvino_vulkan",
                        cmake,
                        (
                            "-DWHISPER_OPENVINO=ON",
                            "-DGGML_VULKAN=ON",
                            f"-DOpenVINO_DIR={openvino_dir}",
                            *extra,
                        ),
                        force=force,
                        existing=existing,
                        requires=("openvino", "vulkan"),
                    )
                except NativeBuildError as exc:
                    errors["openvino_vulkan"] = str(exc)
            elif "openvino_vulkan" not in errors:
                errors["openvino_vulkan"] = "OpenVINOまたはVulkanの前提条件が揃っていません。"

        existing_backends = existing.get("backends", {})
        preserved_backends = (
            {
                name: {
                    **entry,
                    "patch_level": entry.get("patch_level", existing["whisper_cpp"]["patch_level"]),
                    "cmake_flags": list(
                        _portable_cmake_flags(
                            tuple(str(flag) for flag in entry.get("cmake_flags", []))
                        )
                    ),
                }
                for name, entry in existing_backends.items()
                if name not in requested and isinstance(entry, dict)
            }
            if isinstance(existing_backends, dict)
            else {}
        )
        preserved_backends.update(
            {
                name: {
                    "executable": str(result.executable),
                    "patch_level": WHISPER_CPP_PATCH_LEVEL,
                    "cmake_flags": list(_portable_cmake_flags(result.cmake_flags)),
                    "requires": list(result.requires),
                }
                for name, result in results.items()
            }
        )
        existing_errors = existing.get("errors", {})
        preserved_errors = (
            {name: detail for name, detail in existing_errors.items() if name not in requested}
            if isinstance(existing_errors, dict)
            else {}
        )
        preserved_errors.update(errors)

        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "platform": self.platform,
            "whisper_cpp": {
                "tag": WHISPER_CPP_TAG,
                "commit": WHISPER_CPP_COMMIT,
                "patch_level": WHISPER_CPP_PATCH_LEVEL,
            },
            "built_at": _now(),
            "backends": preserved_backends,
            "errors": preserved_errors,
        }
        self._write_manifest(manifest)
        return manifest

    def status(self) -> dict[str, Any]:
        """Report the manifest plus whether each backend is runnable right now."""
        manifest = self.load_manifest()
        backends = manifest.get("backends", {})
        runnable: dict[str, bool] = {}
        if isinstance(backends, dict):
            for name, entry in backends.items():
                if not isinstance(entry, dict):
                    continue
                if "distribution" in entry:
                    runnable[name] = self.worker_executable(manifest, name) is not None
                    continue
                executable = entry.get("executable")
                runnable[name] = bool(executable) and Path(str(executable)).is_file()
        return {"manifest": manifest, "runnable": runnable}

    def clean(self, *, variant: str | None = None) -> None:
        """Remove one build directory, or the whole platform tree when None."""
        if variant is None:
            if self.platform_dir.is_dir():
                shutil.rmtree(self.platform_dir)
            return
        build_dir = self.build_dir(variant)
        if build_dir.is_dir():
            shutil.rmtree(build_dir)
        manifest = self.load_manifest()
        backends = manifest.get("backends", {})
        if isinstance(backends, dict) and variant in backends:
            del backends[variant]
            self._write_manifest(manifest)

    def _find_cmake(self) -> str:
        """Locate cmake on PATH, falling back to the active venv's console script."""
        executable = shutil.which("cmake")
        if executable:
            return executable
        import sys

        python_dir = Path(sys.executable).parent
        for candidate in (python_dir / "cmake", python_dir / "cmake.exe"):
            if candidate.is_file():
                return str(candidate)
        raise NativeBuildError(
            "cmake が見つかりません。`uv sync --extra whisper-cpp` を実行してください。"
        )

    def _ensure_source(self, *, force: bool) -> None:
        """Clone or update whisper.cpp to the pinned tag/commit and verify HEAD."""
        git = shutil.which("git")
        if not git:
            raise NativeBuildError(
                "git が見つからないため whisper.cpp を取得できません。"
                "https://git-scm.com/download/win からGit for Windowsを導入してください。"
            )
        if (self.source_dir / ".git").is_dir():
            result = self.runner.run([git, "-C", str(self.source_dir), "rev-parse", "HEAD"])
            if result.returncode == 0 and result.stdout.strip() == WHISPER_CPP_COMMIT and not force:
                _patch_whisper_cpp_token_json(self.source_dir)
                _patch_whisper_cpp_private_cli(self.source_dir)
                _patch_whisper_cpp_routes(self.source_dir)
                _patch_whisper_cpp_build_layout(self.source_dir)
                return
            fetch = self.runner.run(
                [
                    git,
                    "-C",
                    str(self.source_dir),
                    "fetch",
                    "--depth",
                    "1",
                    "origin",
                    "tag",
                    WHISPER_CPP_TAG,
                ]
            )
            if fetch.returncode != 0:
                raise NativeBuildError(f"whisper.cppの取得に失敗しました: {_tail(fetch.stderr)}")
            checkout = self.runner.run(
                [git, "-C", str(self.source_dir), "checkout", "--detach", WHISPER_CPP_COMMIT]
            )
            if checkout.returncode != 0:
                raise NativeBuildError(
                    f"whisper.cppのcheckoutに失敗しました: {_tail(checkout.stderr)}"
                )
        else:
            self.source_dir.parent.mkdir(parents=True, exist_ok=True)
            result = self.runner.run(
                [
                    git,
                    "clone",
                    "--branch",
                    WHISPER_CPP_TAG,
                    "--depth",
                    "1",
                    WHISPER_CPP_REPOSITORY,
                    str(self.source_dir),
                ]
            )
            if result.returncode != 0:
                raise NativeBuildError(f"whisper.cppのcloneに失敗しました: {_tail(result.stderr)}")
        verify = self.runner.run([git, "-C", str(self.source_dir), "rev-parse", "HEAD"])
        if verify.returncode != 0 or verify.stdout.strip() != WHISPER_CPP_COMMIT:
            raise NativeBuildError("取得したwhisper.cppのコミットが期待値と一致しません。")
        _patch_whisper_cpp_token_json(self.source_dir)
        _patch_whisper_cpp_private_cli(self.source_dir)
        _patch_whisper_cpp_routes(self.source_dir)
        _patch_whisper_cpp_build_layout(self.source_dir)

    def _build_variant(
        self,
        name: str,
        cmake: str,
        flags: tuple[str, ...],
        *,
        force: bool,
        existing: dict[str, Any],
        requires: tuple[str, ...] = (),
    ) -> BuildResult:
        """Reuse an identical prior build, or configure+build fresh."""
        existing_backends = existing.get("backends", {})
        if isinstance(existing_backends, dict) and not force:
            current = existing_backends.get(name)
            if isinstance(current, dict):
                executable = Path(str(current.get("executable", "")))
                current_flags = tuple(str(flag) for flag in current.get("cmake_flags", []))
                if (
                    current.get("patch_level", existing.get("whisper_cpp", {}).get("patch_level"))
                    == WHISPER_CPP_PATCH_LEVEL
                    and executable.is_file()
                    and _portable_cmake_flags(current_flags) == _portable_cmake_flags(flags)
                ):
                    return BuildResult(name, executable, flags, requires)

        build_dir = self.build_dir(name)
        # Keep this name even shorter than the final slug: ggml's nested Vulkan
        # shader build is close to Windows FileTracker's path limit.
        staging_dir = build_dir.with_name(f"n-{_BUILD_DIR_SLUGS[name]}")
        if staging_dir.is_dir():
            removed_files, removed_bytes = _tree_size(staging_dir)
            shutil.rmtree(staging_dir)
            self._write_cleanup_log(name, removed_files, removed_bytes)
        staging_dir.mkdir(parents=True, exist_ok=False)
        started = time.monotonic()
        configure = [
            cmake,
            "-S",
            str(self.source_dir),
            "-B",
            str(staging_dir),
            *self._generator_args(),
            "-DCMAKE_BUILD_TYPE=Release",
            "-DWHISPER_BUILD_TESTS=OFF",
            "-DWHISPER_BUILD_EXAMPLES=ON",
            "-DWHISPER_BUILD_SERVER=OFF",
            *flags,
        ]
        try:
            result = self.runner.run(configure, timeout=600)
        except subprocess.TimeoutExpired as exc:
            log_path = self._write_timeout_log(name, "configure", configure, exc)
            removed_files, removed_bytes = _tree_size(staging_dir)
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise NativeBuildError(
                f"whisper.cpp {name}版のCMake構成が600秒でタイムアウトしました。"
                f"ログ: {log_path}。部分成果物 {removed_files}個 / "
                f"{removed_bytes} bytes を削除しました。"
            ) from exc
        if result.returncode != 0:
            log_path = self._write_failure_log(name, "configure", configure, result)
            removed_files, removed_bytes = _tree_size(staging_dir)
            shutil.rmtree(staging_dir, ignore_errors=True)
            detail = _configure_failure_detail(result.stderr or result.stdout)
            raise NativeBuildError(
                f"whisper.cpp {name}版のCMake構成に失敗しました。"
                f"ログ: {log_path}。部分成果物 {removed_files}個 / "
                f"{removed_bytes} bytes を削除しました: "
                f"{detail}"
            )
        build_command = [
            cmake,
            "--build",
            str(staging_dir),
            "--config",
            "Release",
            "--target",
            "whisper-cli",
        ]
        try:
            build = self.runner.run(build_command, timeout=3600)
        except subprocess.TimeoutExpired as exc:
            log_path = self._write_timeout_log(name, "build", build_command, exc)
            removed_files, removed_bytes = _tree_size(staging_dir)
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise NativeBuildError(
                f"whisper.cpp {name}版のビルドが3600秒でタイムアウトしました。"
                f"ログ: {log_path}。部分成果物 {removed_files}個 / "
                f"{removed_bytes} bytes を削除しました。"
            ) from exc
        if build.returncode != 0:
            log_path = self._write_failure_log(name, "build", build_command, build)
            removed_files, removed_bytes = _tree_size(staging_dir)
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise NativeBuildError(
                f"whisper.cpp {name}版のビルドに失敗しました。"
                f"ログ: {log_path}。部分成果物 {removed_files}個 / "
                f"{removed_bytes} bytes を削除しました: "
                f"{_tail(build.stderr or build.stdout)}"
            )
        try:
            self._find_whisper_cli(staging_dir)
        except NativeBuildError as exc:
            missing_result = subprocess.CompletedProcess(
                build_command, 1, stdout=build.stdout, stderr=str(exc)
            )
            log_path = self._write_failure_log(name, "verify", build_command, missing_result)
            removed_files, removed_bytes = _tree_size(staging_dir)
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise NativeBuildError(
                f"whisper.cpp {name}版の成果物検証に失敗しました。"
                f"ログ: {log_path}。部分成果物 {removed_files}個 / "
                f"{removed_bytes} bytes を削除しました: {exc}"
            ) from exc
        try:
            if build_dir.is_dir():
                shutil.rmtree(build_dir)
            staging_dir.replace(build_dir)
            executable = self._find_whisper_cli(build_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
        elapsed = time.monotonic() - started
        return BuildResult(name, executable, flags, requires, build_seconds=elapsed)

    def _write_failure_log(
        self,
        variant: str,
        step: str,
        command: Sequence[str],
        result: subprocess.CompletedProcess[str],
    ) -> Path:
        """Persist complete subprocess diagnostics outside disposable partial output."""
        log_dir = self.platform_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"native-build-{variant}-{step}-{int(time.time())}.log"
        path.write_text(
            "command: " + subprocess.list2cmdline(list(command)) + "\n"
            f"exit_code: {result.returncode}\n\n"
            "stdout:\n" + result.stdout + "\n\nstderr:\n" + result.stderr + "\n",
            encoding="utf-8",
        )
        return path

    def _write_timeout_log(
        self,
        variant: str,
        step: str,
        command: Sequence[str],
        error: subprocess.TimeoutExpired,
    ) -> Path:
        result = subprocess.CompletedProcess(
            command,
            -1,
            stdout=_subprocess_text(error.stdout),
            stderr=_subprocess_text(error.stderr),
        )
        return self._write_failure_log(variant, f"{step}-timeout", command, result)

    def _write_cleanup_log(self, variant: str, files: int, size: int) -> Path:
        """Record recovery cleanup left by an interrupted prior build."""
        log_dir = self.platform_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"native-build-{variant}-recovery-{int(time.time())}.log"
        path.write_text(
            f"前回中断時の部分成果物 {files}個 / {size} bytes を削除しました。\n",
            encoding="utf-8",
        )
        return path

    def _generator_args(self) -> tuple[str, ...]:
        """Prefer a generator that needs no pre-sourced compiler environment."""
        if platform.system() == "Windows":
            return ("-G", "Visual Studio 17 2022", "-A", "x64")
        return ()

    @staticmethod
    def _find_whisper_cli(build_dir: Path) -> Path:
        """Locate the built CLI under either a flat or per-config bin layout."""
        candidates = [
            path
            for path in build_dir.glob("bin/**/whisper-cli*")
            if path.is_file() and path.suffix.lower() not in {".pdb", ".lib", ".exp"}
        ]
        if not candidates:
            raise NativeBuildError(f"構築後のwhisper-cliが見つかりません: {build_dir}")
        preferred = [path for path in candidates if path.name in {"whisper-cli", "whisper-cli.exe"}]
        return (preferred or candidates)[0].resolve()

    def _write_manifest(self, manifest: Mapping[str, Any]) -> None:
        """Atomically persist the manifest via a same-directory temp file."""
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(dir=self.manifest_path.parent, suffix=".tmp")
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            temporary.replace(self.manifest_path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise


def _now() -> str:
    """Return an unambiguous local timestamp."""
    from datetime import datetime

    return datetime.now().astimezone().isoformat()


def _tree_size(path: Path) -> tuple[int, int]:
    """Return the number and total bytes of regular files below ``path``."""
    files = 0
    size = 0
    try:
        for candidate in path.rglob("*"):
            if candidate.is_file():
                files += 1
                size += candidate.stat().st_size
    except OSError:
        # Cleanup still proceeds; the report is explicitly the measurable lower bound.
        pass
    return files, size


def _subprocess_text(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _configure_failure_detail(output: str) -> str:
    """Add an actionable MSVC prerequisite message to CMake's diagnostic tail."""
    folded = output.casefold()
    if platform.system() == "Windows" and (
        "could not find any instance of visual studio" in folded
        or "is not able to compile a simple test program" in folded
        or "no c compiler could be found" in folded
    ):
        return (
            "MSVC C++ Build Toolsが利用できません。Visual Studio Installerで"
            "「C++によるデスクトップ開発」を導入してください。 " + _tail(output)
        )
    return _tail(output)


def _tail(text: str, lines: int = 20) -> str:
    """Return the last few lines of subprocess output for a compact error."""
    return "\n".join(text.strip().splitlines()[-lines:])
