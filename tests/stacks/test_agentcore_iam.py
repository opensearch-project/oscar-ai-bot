# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Least-privilege IAM for the AgentCore runtime role and the Slack bot's access to it."""

import pytest

from stacks.policy_definitions import OscarPolicyDefinitions

ACCOUNT, REGION = "123456789012", "us-east-1"
MODEL = "us.anthropic.claude-sonnet-5-5"
GUARDRAIL = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:guardrail/abc123"
LAMBDAS = [f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:oscar-{n}-dev" for n in ("jenkins", "metrics")]
RUNTIME = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/oscar_dev-*"
IMAGE_REPO = f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/cdk-assets"


def _as_list(value):
    return value if isinstance(value, list) else [value]


def _by_sid(policies):
    return {s.to_statement_json()["Sid"]: s.to_statement_json() for s in policies}


@pytest.fixture
def definitions():
    return OscarPolicyDefinitions(ACCOUNT, REGION, "dev")


@pytest.fixture
def runtime_statements(definitions):
    return _by_sid(definitions.get_agentcore_runtime_policies(
        model_ids=[MODEL, MODEL], guardrail_arn=GUARDRAIL, knowledge_base_id="KB123", lambda_arns=LAMBDAS,
        image_repository_arn=IMAGE_REPO,
    ))


@pytest.fixture
def bot_statements(definitions):
    return _by_sid(definitions.get_lambda_base_policies())


class TestRuntimeRole:

    def test_models_are_limited_to_oscars_model(self, runtime_statements):
        assert sorted(_as_list(runtime_statements["InvokeOscarModels"]["Resource"])) == sorted([
            f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/{MODEL}",
            "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5",
        ])

    def test_guardrail_kb_and_lambdas_are_exact_resources(self, runtime_statements):
        assert _as_list(runtime_statements["ApplyOscarGuardrail"]["Resource"]) == [GUARDRAIL]
        assert _as_list(runtime_statements["RetrieveFromOscarKnowledgeBase"]["Resource"]) == [
            f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/KB123"]
        assert _as_list(runtime_statements["InvokeOscarToolLambdas"]["Resource"]) == LAMBDAS
        assert _as_list(runtime_statements["PullOscarImage"]["Resource"]) == [IMAGE_REPO]

    def test_no_wildcard_access_to_models_kb_lambdas_or_agents(self, runtime_statements):
        for sid in ("InvokeOscarModels", "ApplyOscarGuardrail", "RetrieveFromOscarKnowledgeBase",
                    "InvokeOscarToolLambdas", "PullOscarImage"):
            assert "*" not in _as_list(runtime_statements[sid]["Resource"])
        actions = [a for s in runtime_statements.values() for a in _as_list(s["Action"])]
        assert not any(a.startswith(("bedrock:InvokeAgent", "bedrock-agentcore:GetWorkloadAccessToken"))
                       for a in actions)

    def test_metrics_are_scoped_to_agentcore_namespace(self, runtime_statements):
        assert runtime_statements["RuntimeMetrics"]["Condition"] == {
            "StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}


class TestSlackBotAccess:

    def test_bot_can_invoke_only_oscars_runtime(self, bot_statements):
        stmt = bot_statements["InvokeOscarAgentCoreRuntime"]
        assert _as_list(stmt["Action"]) == ["bedrock-agentcore:InvokeAgentRuntime"]
        assert sorted(_as_list(stmt["Resource"])) == sorted([RUNTIME, f"{RUNTIME}/runtime-endpoint/*"])

    def test_bot_cannot_invoke_bedrock_agents(self, bot_statements):
        actions = [a for s in bot_statements.values() for a in _as_list(s["Action"])]
        assert not any("InvokeAgent" == a.split(":")[1] for a in actions)
        assert "BedrockAgentInvocation" not in bot_statements
        assert "BedrockModelInvocation" not in bot_statements

    def test_bot_reads_only_the_agentcore_ssm_path(self, bot_statements):
        assert _as_list(bot_statements["SSMParameterAccess"]["Resource"]) == [
            f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/oscar/dev/agentcore/*"]


@pytest.mark.parametrize("env, name", [("dev", "oscar_dev"), ("pre-prod", "oscar_pre_prod")])
def test_runtime_name_uses_only_allowed_characters(env, name):
    assert OscarPolicyDefinitions(ACCOUNT, REGION, env).agentcore_runtime_name == name
