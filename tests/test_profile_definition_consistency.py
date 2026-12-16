"""Cross-consistency of the profile -> extras definitions (H1-13).

The same table lives in several places that cannot share code: the core
package, the core-free GUI, the pre-uv PowerShell setup script, and the
backend table in ``utteran_contracts``. This test imports all of them (a test
may; the GUI itself must never import core ``utteran``) and fails on drift.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from utteran import profiles as core_profiles
from utteran_contracts.setup import PROFILE_BACKENDS
from utteran_gui import cli as gui_cli
from utteran_gui import settings as gui_settings

ROOT = Path(__file__).resolve().parents[1]


def _setup_ps1_extras() -> dict[str, tuple[str, ...]]:
    text = (ROOT / "setup.ps1").read_text(encoding="utf-8-sig")
    block = re.search(r"\$ProfileExtras\s*=\s*@\{(.*?)^\}", text, re.S | re.M)
    assert block is not None, "setup.ps1 $ProfileExtras table not found"
    table: dict[str, tuple[str, ...]] = {}
    for name, items in re.findall(r'"([\w-]+)"\s*=\s*@\(([^)]*)\)', block.group(1)):
        table[name] = tuple(re.findall(r'"([^"]+)"', items))
    return table


def test_gui_and_core_profile_tables_match() -> None:
    assert gui_cli.PROFILE_EXTRAS == core_profiles.PROFILE_EXTRAS
    assert gui_cli.PROFILE_NAMES == core_profiles.PROFILE_NAMES
    assert gui_settings.PROFILE_NAMES == core_profiles.PROFILE_NAMES


def test_setup_ps1_matches_core_profiles() -> None:
    ps1 = _setup_ps1_extras()
    # "gui" is the GUI venv, not a hardware profile.
    assert ps1.pop("gui") == ("gui",)
    assert ps1 == dict(core_profiles.PROFILE_EXTRAS)


def test_profile_extras_exist_in_pyproject_and_backends_cover_profiles() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(pyproject["project"]["optional-dependencies"])
    for profile, extras in core_profiles.PROFILE_EXTRAS.items():
        assert set(extras) <= declared, profile
    assert set(PROFILE_BACKENDS) == set(core_profiles.PROFILE_NAMES)
