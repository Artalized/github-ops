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

"""The files of this repository explain themselves in words, not by a tracker identifier.

A reader cannot open a requirement, a design note or a bug by its number, so a comment that
cites one explains nothing. The test searches every tracked file and fails on such an
identifier. Write the rule or the reason itself instead.
"""

import subprocess
from pathlib import Path

import pytest

PACK_ROOT = Path(__file__).resolve().parents[1]

# Requirement identifiers, and numbered design notes, bugs, acceptance criteria and test cases.
# The shapes are deliberately broad: reword any other text that happens to match.
IDENTIFIER_PATTERN = r"REQ-[A-Z]+-[0-9]+|\b(arch|bug|AC|TC)-[0-9]{3}\b"


def _search(directory: Path, *options: str) -> subprocess.CompletedProcess[str]:
    """Run the search in *directory*; git exits 0 on a match and 1 on none."""
    return subprocess.run(
        ["git", "grep", "-nIiE", *options, IDENTIFIER_PATTERN],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )


def test_no_tracked_file_names_a_tracker_identifier():
    if not (PACK_ROOT / ".git").exists():
        pytest.skip("the search covers the files git tracks, and this is not a git checkout")
    result = _search(PACK_ROOT)
    assert result.returncode == 1, (
        "say in words what these identifiers stand for:\n" + result.stdout + result.stderr
    )


@pytest.mark.parametrize(
    "parts",
    [
        ("REQ", "PACK", "015"),
        ("req", "pipeline", "35"),
        ("arch", "002"),
        ("bug", "010"),
        ("AC", "005"),
        ("TC", "001"),
    ],
)
def test_the_search_finds_an_identifier(parts, tmp_path):
    (tmp_path / "sample.txt").write_text(f"# see {'-'.join(parts)} for the reason\n")
    result = _search(tmp_path, "--no-index")
    assert result.returncode == 0, result.stderr
    assert "sample.txt" in result.stdout


@pytest.mark.parametrize("text", ["a 3-way merge", "sha-256", "task/login-form", "v0.1.0"])
def test_the_search_leaves_ordinary_text_alone(text, tmp_path):
    (tmp_path / "sample.txt").write_text(text + "\n")
    assert _search(tmp_path, "--no-index").returncode == 1
