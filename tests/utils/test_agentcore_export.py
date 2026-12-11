# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""The AgentCore export carries every agent's prompts, tools and access level."""

import json

import pytest

from agents.github import GitHubAgent
from agents.jenkins import JenkinsAgent
from agents.metrics import MetricsAgent
from agents.SecurityAdvisories import SecurityAdvisoriesAgent
from agents.supervisor_prompts import (LIMITED_SUPERVISOR_INSTRUCTION,
                                       PRIVILEGED_SUPERVISOR_ACTION_GROUPS,
                                       PRIVILEGED_SUPERVISOR_INSTRUCTION)
from utils.agentcore_export import (build_agent_spec, build_supervisor_specs,
                                    write_specs)

ALL_AGENTS = [JenkinsAgent(), MetricsAgent(), SecurityAdvisoriesAgent(), GitHubAgent()]


@pytest.mark.parametrize("agent", ALL_AGENTS, ids=[a.name for a in ALL_AGENTS])
class TestAgentSpecExport:

    def test_prompts_and_routing_are_exported(self, agent):
        spec = build_agent_spec(agent)
        assert spec["name"] == agent.name
        assert spec["model_id"] == agent.get_foundation_model()
        assert spec["instruction"] == agent.get_agent_instruction()
        assert spec["collaborator_name"] == agent.get_collaborator_name()
        assert spec["collaborator_instruction"] == agent.get_collaborator_instruction()
        assert spec["access_level"] == agent.get_access_level()
        assert spec["uses_knowledge_base"] == agent.uses_knowledge_base()

    def test_spec_survives_json_round_trip(self, agent):
        spec = build_agent_spec(agent)
        assert json.loads(json.dumps(spec)) == spec


def test_supervisor_specs_use_shared_prompts():
    specs = build_supervisor_specs()
    assert specs["privileged"]["instruction"] == PRIVILEGED_SUPERVISOR_INSTRUCTION
    assert specs["limited"]["instruction"] == LIMITED_SUPERVISOR_INSTRUCTION


def test_only_privileged_supervisor_can_send_messages():
    specs = build_supervisor_specs()
    assert specs["privileged"]["action_groups"] == PRIVILEGED_SUPERVISOR_ACTION_GROUPS
    assert [f["name"] for f in specs["privileged"]["action_groups"][0]["functions"]] == ["send_automated_message"]
    assert specs["limited"]["action_groups"] == []


def test_write_specs_writes_one_file_per_agent_plus_supervisors(tmp_path):
    written = write_specs(ALL_AGENTS, tmp_path)
    assert sorted(p.name for p in written) == sorted(
        [f"{a.name}.json" for a in ALL_AGENTS] + ["supervisors.json"]
    )
    jenkins = json.loads((tmp_path / "jenkins.json").read_text())
    assert jenkins == build_agent_spec(JenkinsAgent())


def test_write_specs_removes_specs_of_removed_agents(tmp_path):
    # A spec left over from a renamed or removed agent would become a ghost specialist.
    (tmp_path / "old-agent.json").write_text("{}")
    (tmp_path / "README.md").write_text("not a spec")
    write_specs(ALL_AGENTS, tmp_path)
    assert not (tmp_path / "old-agent.json").exists()
    assert (tmp_path / "README.md").exists()  # only *.json files are removed
