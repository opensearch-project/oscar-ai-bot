# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""The AgentCore runtime resources in OscarAgentsStack."""

import json
import os

import pytest
from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template

from agents.github import GitHubAgent
from agents.jenkins import JenkinsAgent
from agents.metrics import MetricsAgent
from agents.SecurityAdvisories import SecurityAdvisoriesAgent
from stacks.bedrock_agents_stack import AGENTCORE_DIR, OscarAgentsStack
from stacks.lambda_stack import OscarLambdaStack
from stacks.permissions_stack import OscarPermissionsStack
from stacks.secrets_stack import OscarSecretsStack
from stacks.storage_stack import OscarStorageStack
from stacks.vpc_stack import OscarVpcStack

ENV = Environment(account="123456789012", region="us-east-1")
AGENTS = [JenkinsAgent(), MetricsAgent(), SecurityAdvisoriesAgent(), GitHubAgent()]
MODEL = "us.anthropic.claude-sonnet-5-5"


@pytest.fixture(scope="module")
def templates():
    for key, value in {
        "CDK_DEFAULT_ACCOUNT": "123456789012", "CDK_DEFAULT_REGION": "us-east-1",
        "REMEDIATION_WRITE_OWNER": "test-owner", "REMEDIATION_BASE_OWNER": "test-owner",
        "REMEDIATION_GIT_NAME": "test-bot", "REMEDIATION_GIT_EMAIL": "test-bot@users.noreply.github.com",
    }.items():
        os.environ.setdefault(key, value)
    app = App(context={"aws:cdk:bundling-stacks": []})  # skip Docker bundling
    permissions = OscarPermissionsStack(app, "Perms", environment="dev", agents=AGENTS, env=ENV)
    secrets = OscarSecretsStack(app, "Secrets", environment="dev", agents=AGENTS, env=ENV)
    storage = OscarStorageStack(app, "Storage", environment="dev", env=ENV)
    vpc = OscarVpcStack(app, "Vpc", env=ENV)
    lambda_stack = OscarLambdaStack(app, "Lambda", permissions_stack=permissions, secrets_stack=secrets,
                                    storage_stack=storage, vpc_stack=vpc, environment="dev",
                                    agents=AGENTS, env=ENV)
    stack = OscarAgentsStack(app, "Agents", permissions_stack=permissions, lambda_stack=lambda_stack,
                             environment="dev", agents=AGENTS, env=ENV)
    return Template.from_stack(stack), Template.from_stack(permissions)


@pytest.fixture(scope="module")
def template(templates):
    return templates[0]


def test_no_bedrock_agents_are_created(template):
    for resource_type in ("AWS::Bedrock::Agent", "AWS::Bedrock::AgentAlias"):
        template.resource_count_is(resource_type, 0)
    assert not [p for p in template.find_resources("AWS::SSM::Parameter").values()
                if "/bedrock/" in p["Properties"]["Name"]]


def test_bedrock_agent_role_export_is_kept_for_one_release(templates):
    """Previously deployed Bedrock agents import this export until the agents stack updates."""
    exports = [o["Export"]["Name"] for o in templates[1].to_json().get("Outputs", {}).values() if "Export" in o]
    assert any("BedrockAgentExecutionRole" in name for name in exports)


def _only(template, resource_type):
    resources = template.find_resources(resource_type)
    assert len(resources) == 1, resources
    return next(iter(resources.values()))["Properties"]


def test_runtime_is_public_http_iam_only_with_10_minute_idle_timeout(template):
    props = _only(template, "AWS::BedrockAgentCore::Runtime")
    assert props["AgentRuntimeName"] == "oscar_dev"
    assert props["NetworkConfiguration"] == {"NetworkMode": "PUBLIC"}
    assert props["ProtocolConfiguration"] == "HTTP"
    assert props["LifecycleConfiguration"]["IdleRuntimeSessionTimeout"] == 600
    assert "AuthorizerConfiguration" not in props  # inbound is IAM (SigV4) only


def test_runtime_gets_everything_the_container_reads(template):
    env = _only(template, "AWS::BedrockAgentCore::Runtime")["EnvironmentVariables"]
    assert set(env) == {"OSCAR_REGION", "OSCAR_LAMBDA_ARNS", "KNOWLEDGE_BASE_ID", "GUARDRAIL_ID", "GUARDRAIL_VERSION"}
    assert env["OSCAR_REGION"] == "us-east-1"


def test_runtime_runs_x86_64_on_platform_v2(template):
    # The architecture can't be changed after creation, and x86_64 needs platform V2.
    props = _only(template, "AWS::BedrockAgentCore::Runtime")
    assert props["PlatformVersion"] == "V2"
    assert props["CpuConfigurations"] == [{"Architecture": "X86_64"}]


def test_image_is_built_for_the_runtime_architecture():
    # Every build stage must match the runtime, or the container fails with "exec format error".
    from_lines = [
        line for line in (AGENTCORE_DIR / "Dockerfile").read_text().splitlines()
        if line.startswith("FROM ")
    ]
    assert from_lines
    assert all("--platform=linux/amd64" in line for line in from_lines), from_lines


def test_live_endpoint_and_ssm_address(template):
    assert _only(template, "AWS::BedrockAgentCore::RuntimeEndpoint")["Name"] == "LIVE"
    template.has_resource_properties("AWS::SSM::Parameter", {"Name": "/oscar/dev/agentcore/runtime-arn"})


def test_guardrail_is_shared_not_duplicated(template):
    template.resource_count_is("AWS::Bedrock::Guardrail", 1)


def test_role_is_assumable_only_by_agentcore_in_this_account(templates):
    _, permissions = templates
    permissions.has_resource_properties("AWS::IAM::Role", {
        "AssumeRolePolicyDocument": {"Statement": [Match.object_like({
            "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
            "Condition": Match.object_like({"StringEquals": {"aws:SourceAccount": "123456789012"}}),
        })]},
    })


def test_role_can_call_only_the_chosen_model(template):
    statements = [
        s for policy in template.find_resources("AWS::IAM::Policy").values()
        for s in policy["Properties"]["PolicyDocument"]["Statement"] if s.get("Sid") == "InvokeOscarModels"
    ]
    assert len(statements) == 1
    assert json.dumps(statements[0]["Resource"]).count("claude-sonnet-5-5") == 2
    assert "sonnet-4-5" not in json.dumps(statements[0]["Resource"])


def test_specs_are_exported_for_the_container(template):
    supervisors = json.loads((AGENTCORE_DIR / "specs" / "supervisors.json").read_text())
    assert {s["model_id"] for s in supervisors.values()} == {MODEL}
    for agent in AGENTS:
        assert json.loads((AGENTCORE_DIR / "specs" / f"{agent.name}.json").read_text())["model_id"] == MODEL
