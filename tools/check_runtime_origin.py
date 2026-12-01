"""Which source tree does *this* interpreter actually run? (#101 / #102 P1-1)

Run it with the exact interpreter and flags that matter, before a Windows re-run:

    <GUI venv>\\Scripts\\python.exe -I -B tools\\check_runtime_origin.py --role gui \\
        --expect-root <clone>
    <profile venv>\\Scripts\\python.exe -I -B tools\\check_runtime_origin.py --role profile \\
        --expect-root <clone>

``-I -B`` is how the setup executor starts the B4 smoke child (no PYTHONPATH, no user
site, no script directory on ``sys.path``): only the venv's own ``site-packages`` - and
therefore its editable ``.pth`` - decides where ``utteran`` comes from. A venv synced from
an older clone keeps importing that clone even after a new clone exists.

Read only and dependency free: modules are *located* with ``importlib.util.find_spec``
(their parent packages' ``__init__`` run, the modules themselves do not), the source file
is read as text to find ``DIAGNOSTICS_REVISION``, and the clone's ``.git`` is read
directly (no ``git`` process). Prints one JSON object; exit 0 only when every module is
under ``<expect-root>/src`` and carries the expected revision, 1 otherwise, 2 on bad usage.
No path outside the reported module origins is printed.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

EXPECTED_REVISION = 3
ROLES: dict[str, tuple[tuple[str, str | None], ...]] = {
    # (module, file that must carry DIAGNOSTICS_REVISION or None)
    "gui": (
        ("utteran_gui", None),
        ("utteran_gui.setup_trace", "DIAGNOSTICS_REVISION"),
        ("utteran_gui.setup_executor", None),
        ("utteran_contracts", None),
        ("utteran_paths", None),
    ),
    "profile": (
        ("utteran", None),
        ("utteran.capabilities.smoke", "DIAGNOSTICS_REVISION"),
        ("utteran.asr.whisper_cpp", None),  # #101 private staging fix (revision 3)
        ("utteran_contracts", None),
        ("utteran_paths", None),
    ),
}
_REVISION = re.compile(r"^DIAGNOSTICS_REVISION\s*=\s*(\d+)\s*$", re.MULTILINE)
_SHA = re.compile(r"^[0-9a-f]{40}$")


def git_head(tree: Path) -> str | None:
    """The commit SHA checked out in ``tree`` (reads .git only; worktrees supported)."""
    git = tree / ".git"
    try:
        if git.is_file():  # a worktree / submodule: "gitdir: <path>"
            line = git.read_text(encoding="utf-8").strip()
            if not line.startswith("gitdir:"):
                return None
            git = (tree / line.split(":", 1)[1].strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if _SHA.fullmatch(head):
            return head
        if not head.startswith("ref: "):
            return None
        ref = head[5:].strip()
        common = git
        commondir = git / "commondir"
        if commondir.is_file():
            common = (git / commondir.read_text(encoding="utf-8").strip()).resolve()
        for base in (git, common):
            loose = base / ref
            if loose.is_file():
                value = loose.read_text(encoding="utf-8").strip()
                return value if _SHA.fullmatch(value) else None
        packed = common / "packed-refs"
        if packed.is_file():
            for entry in packed.read_text(encoding="utf-8").splitlines():
                parts = entry.split(" ")
                if len(parts) == 2 and parts[1] == ref and _SHA.fullmatch(parts[0]):
                    return parts[0]
    except OSError:
        return None
    return None


def locate(name: str) -> Path | None:
    try:
        spec = importlib.util.find_spec(name)
    except Exception:  # a broken parent package counts as "not found"
        return None
    if spec is None or not spec.origin or spec.origin in {"built-in", "frozen"}:
        return None
    return Path(spec.origin).resolve()


def check(role: str, expect_root: Path | None) -> tuple[dict[str, object], bool]:
    modules: dict[str, object] = {}
    ok = True
    roots: set[Path] = set()
    for name, marker in ROLES[role]:
        origin = locate(name)
        entry: dict[str, object] = {"origin": None if origin is None else str(origin)}
        if origin is None:
            ok = False
        else:
            top = name.split(".")[0]
            # .../src/<top>/... -> the tree that contains "src"
            parts = origin.parts
            if top in parts:
                index = len(parts) - 1 - parts[::-1].index(top)
                package_root = Path(*parts[:index])
                tree = package_root.parent if package_root.name == "src" else package_root
                roots.add(tree)
                entry["tree"] = str(tree)
            if expect_root is not None:
                inside = (expect_root / "src") in origin.parents
                entry["under_expected_root"] = inside
                ok = ok and inside
            if marker is not None:
                try:
                    text = origin.read_text(encoding="utf-8")
                except OSError:
                    text = ""
                found = _REVISION.search(text)
                revision = int(found.group(1)) if found else None
                entry["diagnostics_revision"] = revision
                ok = ok and revision == EXPECTED_REVISION
        modules[name] = entry
    report: dict[str, object] = {
        "role": role,
        "python": sys.executable,
        "prefix": sys.prefix,
        "version": ".".join(map(str, sys.version_info[:3])),
        "isolated": bool(sys.flags.isolated),
        "dont_write_bytecode": bool(sys.flags.dont_write_bytecode),
        "modules": modules,
        "trees": {str(tree): git_head(tree) for tree in sorted(roots)},
        "expected_revision": EXPECTED_REVISION,
    }
    if expect_root is not None:
        report["expected_root"] = str(expect_root)
        report["expected_head"] = git_head(expect_root)
    report["ok"] = ok and len(roots) == 1
    return report, bool(report["ok"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role", choices=sorted(ROLES), required=True)
    parser.add_argument("--expect-root", type=Path)
    args = parser.parse_args(argv)
    expect = None
    if args.expect_root is not None:
        expect = Path(os.path.realpath(args.expect_root))
        if not (expect / "src").is_dir():
            print(json.dumps({"ok": False, "error": "expect_root_has_no_src"}))
            return 2
    report, ok = check(args.role, expect)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
