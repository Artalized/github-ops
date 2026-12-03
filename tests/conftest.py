# Copyright 2026 Dennis Logghe
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Shared test setup for this pack repository.

Two kinds of test live here:

- script tests, which run the node scripts directly against a stand-in `gh` and need
  nothing but git and Python;
- engine tests, which need `artalized_pipeline` importable (install artalized, or
  `uv pip install -e <artalized checkout>/pipeline`) and skip without it.

Engine tests see this pack the way a workspace sees an installed pack: the pack content (the
exact file set the release archive carries) is copied into a scratch platform pack source,
which `ARTALIZED_PACK_SOURCE` points the engine at.
"""

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

PACK_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PACK_NAME = "github-ops"


def _load_module(name: str, path: Path) -> ModuleType:
    """Import a module by path (neither release/ nor the harness is a package here)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = _load_module("pack_release", PACK_ROOT / "release" / "release.py")


@pytest.fixture(scope="session")
def platform_root(tmp_path_factory) -> Path:
    """A scratch platform root whose `packs/<pack>/` holds exactly the released pack content."""
    root = tmp_path_factory.mktemp("platform")
    pack_copy = root / "packs" / PACK_NAME
    for relative in release.pack_files(PACK_ROOT):
        target = pack_copy / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PACK_ROOT / relative, target)
    return root


@pytest.fixture(autouse=True)
def _engine_sees_this_pack(platform_root, monkeypatch, tmp_path):
    """Point the engine at the scratch pack source, with a private pack cache per test.

    A placeholder API key lets the engine's pre-spawn session check pass; no real agent is
    ever spawned.
    """
    monkeypatch.setenv("ARTALIZED_PACK_SOURCE", str(platform_root / "packs"))
    monkeypatch.setenv("ARTALIZED_PACK_CACHE", str(tmp_path / "pack-cache"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "artalized-test-placeholder")
