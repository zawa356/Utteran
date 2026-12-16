"""Build a research whisper-cli for one Intel-relevant ggml backend (Windows or Linux).

    uv run python tools/research/intel_asr/build_whisper_cpp.py \
        --source <whisper.cpp checkout> --variant vulkan [--with-pr3704] [--dry-run]

Variants (CMake flags verified against whisper.cpp master c331e9ca, 2026-12-11):

* ``cpu``      -- baseline, ``GGML_NATIVE=ON``.
* ``vulkan``   -- ``GGML_VULKAN=ON``; needs the Vulkan SDK (glslc).
* ``sycl``     -- ``GGML_SYCL=ON GGML_SYCL_F16=ON`` with icx/icpx; run inside the oneAPI
  environment (``setvars.sh`` / ``setvars.bat``).  On Windows use the Ninja generator.
* ``openvino`` -- ``WHISPER_OPENVINO=ON`` encoder offload (current Utteran route); needs
  ``OpenVINO_DIR`` from an OpenVINO archive or the ``openvino`` wheel's cmake dir.

``--with-pr3704`` applies the unmerged upstream PR #3704 (Flash Attention stays on for
the encoder/self-attention while DTW is enabled) with ``git apply --3way``; the PR's
diff is fetched by git from the upstream remote.  The checkout is modified, so use a
dedicated worktree.  Nothing is installed and Utteran's native build is not touched.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

PR3704_BASE = "30c5194c"  # merge-base of PR #3704 with master
VARIANTS: dict[str, list[str]] = {
    "cpu": ["-DGGML_NATIVE=ON"],
    "vulkan": ["-DGGML_VULKAN=ON"],
    "sycl": [
        "-DGGML_SYCL=ON",
        "-DGGML_SYCL_F16=ON",
        "-DCMAKE_C_COMPILER=icx",
        "-DCMAKE_CXX_COMPILER=icpx" if os.name != "nt" else "-DCMAKE_CXX_COMPILER=icx",
    ],
    "openvino": ["-DWHISPER_OPENVINO=ON"],
}
COMMON = ["-DCMAKE_BUILD_TYPE=Release", "-DWHISPER_BUILD_TESTS=OFF", "-DWHISPER_SDL2=OFF"]


def plan(source: Path, variant: str, build_dir: Path, *, pr3704: bool) -> list[list[str]]:
    steps: list[list[str]] = []
    if pr3704:
        steps.append(["git", "-C", str(source), "fetch", "origin", "pull/3704/head:pr3704"])
        steps.append(
            ["git", "-C", str(source), "diff", PR3704_BASE, "pr3704", "--output=pr3704.diff"]
        )
        steps.append(["git", "-C", str(source), "apply", "--3way", "pr3704.diff"])
    configure = ["cmake", "-S", str(source), "-B", str(build_dir), *COMMON, *VARIANTS[variant]]
    if variant == "sycl" and os.name == "nt":
        configure += ["-G", "Ninja"]
    steps.append(configure)
    steps.append(
        ["cmake", "--build", str(build_dir), "--config", "Release", "-j", "--target", "whisper-cli"]
    )
    return steps


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--variant", choices=sorted(VARIANTS), required=True)
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--with-pr3704", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="print the commands only")
    args = parser.parse_args(argv)
    build_dir = args.build_dir or args.source / f"build-{args.variant}"
    steps = plan(args.source, args.variant, build_dir, pr3704=args.with_pr3704)
    for step in steps:
        print("+ " + " ".join(step))
        if not args.dry_run:
            if shutil.which(step[0]) is None:
                raise SystemExit(f"{step[0]} not found on PATH")
            cwd = args.source if step[0] == "git" else None
            subprocess.run(step, check=True, cwd=cwd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
