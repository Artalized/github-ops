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
"""Startup and structure tests for the github-ops pack (REQ-PACK-023).

``github-open-pull-request`` resolves from the platform as a first-party pack
with no install, passes the real startup validator, declares the inputs and
outputs the requirement names, follows doc/pipeline-authoring.md (script nodes
only, each declaring exactly the capabilities it needs), and can be called from
another pipeline as ``github-ops:github-open-pull-request``.
"""

from pathlib import Path

import pytest
import yaml

pytest.importorskip("artalized_pipeline")

from artalized_pipeline.engine import NodeType, PipelineStartupError, validate_pipeline_startup
from artalized_pipeline.pack_resolution import pack_address, resolve_pack_address

PACK_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
_PIPELINE_ID = "github-open-pull-request"
_SOURCE = PACK_ROOT / "pipelines" / f"{_PIPELINE_ID}.yaml"

_EXPECTED_CAPABILITIES = {
    "check_preconditions": {
        "network": True,
        "credentials": ["GH_TOKEN"],
        "executables": ["gh", "git"],
        "fetch_origin": True,
    },
    "open_pull_request": {"network": True, "credentials": ["GH_TOKEN"], "executables": ["gh"]},
}

_PARENT_PIPELINE = """
pipeline:
  id: parent
  nodes:
    begin:
      uuid: 0b7f6f5e-1d2c-4e0a-9a43-6a3c1f7d2e10
      type: start
      run_lane: main
    call:
      uuid: 5f1a2b3c-4d5e-4f60-8a71-92b3c4d5e6f7
      type: pipeline
      pipeline: github-ops:github-open-pull-request
      input:
        upstream_output: "${nodes.begin.output}"
      inputs:
        head_branch: "feature/x"
        title: "feat: add x"
    report:
      uuid: 9e8d7c6b-5a49-4382-b1c0-d9e8f7a6b5c4
      type: script
      script: echo "opened"
      input:
        number: "${nodes.call.%(number_key)s}"
        url: "${nodes.call.pr_url}"
"""


def _workspace(tmp_path: Path) -> Path:
    """A bare workspace: the pack is first-party and needs no copy."""
    artalized_dir = tmp_path / ".artalized"
    artalized_dir.mkdir(parents=True, exist_ok=True)
    (artalized_dir / "llm_model_mapping.json").write_text(
        (FIXTURES_DIR / "llm_model_mapping.json").read_text()
    )
    return tmp_path


def _resolved_pipeline(workspace: Path) -> Path:
    address = pack_address("github-ops", "pipelines", f"{_PIPELINE_ID}.yaml")
    resolved = resolve_pack_address(workspace, address)
    assert resolved is not None, f"github-ops pipeline did not resolve: {address}"
    return resolved


def _source_pipeline() -> dict:
    return yaml.safe_load(_SOURCE.read_text())["pipeline"]


def _write_parent(workspace: Path, number_key: str) -> Path:
    parent = workspace / ".artalized" / "pipelines" / "parent.yaml"
    parent.parent.mkdir(parents=True, exist_ok=True)
    parent.write_text(_PARENT_PIPELINE % {"number_key": number_key})
    return parent


class TestStartup:
    def test_validates_from_the_platform_with_no_install(self, tmp_path: Path) -> None:
        workspace = _workspace(tmp_path)
        config = validate_pipeline_startup(workspace, _resolved_pipeline(workspace))
        assert config.id == _PIPELINE_ID

    def test_manifest_names_the_pack(self) -> None:
        manifest = yaml.safe_load((PACK_ROOT / "manifest.json").read_text())
        assert manifest["name"] == "github-ops"
        assert _source_pipeline()["pack"] == "artalized/github-ops"


class TestInputsAndOutputs:
    @pytest.mark.parametrize("name", ["head_branch", "title"])
    def test_required_inputs_are_external_with_no_default(self, name: str) -> None:
        spec = _source_pipeline()["inputs"][name]
        assert spec["source"] == "external"
        assert "default" not in spec

    @pytest.mark.parametrize(("name", "default"), [("base_branch", ""), ("body", ""), ("draft", False)])
    def test_optional_inputs_carry_their_defaults(self, name: str, default: object) -> None:
        spec = _source_pipeline()["inputs"][name]
        assert spec["source"] == "external"
        assert spec["default"] == default

    def test_declares_exactly_pr_number_and_pr_url(self) -> None:
        outputs = _source_pipeline()["outputs"]
        assert set(outputs) == {"pr_number", "pr_url"}
        assert outputs["pr_number"]["value"] == "${nodes.open_pull_request.pr_number}"
        assert outputs["pr_url"]["value"] == "${nodes.open_pull_request.pr_url}"


class TestStructure:
    def test_every_node_is_a_script_or_the_start_node(self, tmp_path: Path) -> None:
        workspace = _workspace(tmp_path)
        config = validate_pipeline_startup(workspace, _resolved_pipeline(workspace))
        assert all(node.type in (NodeType.SCRIPT, NodeType.START) for node in config.nodes)
        assert not any(spec.get("interactive") for spec in _source_pipeline()["nodes"].values())

    def test_refusals_precede_the_only_node_that_can_create(self) -> None:
        open_node = _source_pipeline()["nodes"]["open_pull_request"]
        assert all(
            "${nodes.check_preconditions." in value for key, value in open_node["input"].items()
            if key in ("head_branch", "base_branch", "repository")
        )
        creating = [
            name for name, spec in _source_pipeline()["nodes"].items()
            if "open_pull_request.py" in str(spec.get("script", ""))
        ]
        assert creating == ["open_pull_request"]

    @pytest.mark.parametrize("node_id", sorted(_EXPECTED_CAPABILITIES))
    def test_each_script_node_declares_exactly_its_capabilities(self, node_id: str) -> None:
        declared = _source_pipeline()["nodes"][node_id]["capabilities"]
        expected = _EXPECTED_CAPABILITIES[node_id]
        assert declared["network"] is expected["network"]
        assert sorted(declared["credentials"]) == sorted(expected["credentials"])
        assert sorted(declared["executables"]) == sorted(expected["executables"])
        assert declared.get("fetch_origin") == expected.get("fetch_origin")
        assert set(declared) == set(expected)

    def test_no_other_node_declares_capabilities(self) -> None:
        extra = [
            name for name, spec in _source_pipeline()["nodes"].items()
            if spec.get("capabilities") and name not in _EXPECTED_CAPABILITIES
        ]
        assert extra == []


class TestOriginAccess:
    """REQ-SECURITY-012: origin is reached only through the broker, so reads are declared."""

    def test_the_precondition_check_declares_read_only_origin_access(self) -> None:
        declared = _source_pipeline()["nodes"]["check_preconditions"]["capabilities"]
        assert declared["fetch_origin"] is True

    def test_the_node_that_calls_no_git_declares_no_origin_access(self) -> None:
        declared = _source_pipeline()["nodes"]["open_pull_request"]["capabilities"]
        assert "fetch_origin" not in declared
        assert "git" not in declared["executables"]

    def test_no_node_declares_publish_branch_because_the_pack_pushes_nothing(self) -> None:
        publishing = [
            name for name, spec in _source_pipeline()["nodes"].items()
            if "publish_branch" in (spec.get("capabilities") or {})
        ]
        assert publishing == []


class TestNestedCall:
    def test_a_parent_pipeline_calls_it_and_reads_its_outputs(self, tmp_path: Path) -> None:
        workspace = _workspace(tmp_path)
        config = validate_pipeline_startup(workspace, _write_parent(workspace, "pr_number"))
        assert config.id == "parent"

    def test_reading_an_undeclared_output_is_rejected(self, tmp_path: Path) -> None:
        workspace = _workspace(tmp_path)
        with pytest.raises(PipelineStartupError, match="declares no output 'bogus'"):
            validate_pipeline_startup(workspace, _write_parent(workspace, "bogus"))

    def test_a_call_omitting_a_required_input_is_rejected(self, tmp_path: Path) -> None:
        workspace = _workspace(tmp_path)
        parent = _write_parent(workspace, "pr_number")
        parent.write_text(parent.read_text().replace('        title: "feat: add x"\n', ""))
        with pytest.raises(PipelineStartupError, match="requires input 'title'"):
            validate_pipeline_startup(workspace, parent)
