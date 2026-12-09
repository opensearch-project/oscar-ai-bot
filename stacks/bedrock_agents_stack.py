#!/usr/bin/env python
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
#
# The OpenSearch Contributors require contributions made to
# this file be licensed under the Apache-2.0 license or a
# compatible open source license.
"""
Bedrock agents stack for OSCAR CDK automation.

OSCAR runs on Amazon Bedrock AgentCore Runtime. This stack defines:
- The guardrail shared by the supervisors and the GitHub specialist
- The AgentCore Runtime that runs agentcore/ (a supervisor per access tier, with
  the Jenkins, metrics, GitHub and SecurityAdvisories specialists as tools)
- Its LIVE endpoint, execution role, container image and the SSM parameter that
  holds the runtime ARN for the Slack bot
"""
import logging
from pathlib import Path
from typing import Any, List, Optional

from aws_cdk import Fn, Stack
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from utils.agentcore_export import SUPERVISOR_MODEL, write_specs
from utils.guardrail import create_guardrail

from .bedrock_agent_details import get_ssm_param_paths
from .policy_definitions import OscarPolicyDefinitions

logger = logging.getLogger(__name__)
AGENTCORE_DIR = Path(__file__).resolve().parents[1] / "agentcore"
AGENTCORE_IDLE_SESSION_TIMEOUT_SECONDS = 600
AGENTCORE_ENDPOINT_NAME = "LIVE"  # the Slack bot invokes this endpoint (qualifier)


class OscarAgentsStack(Stack):
    """Bedrock agents infrastructure for OSCAR."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        permissions_stack: Any,
        environment: str,
        lambda_stack: Any,
        agents: Optional[List] = None,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.permissions_stack = permissions_stack
        self.lambda_stack = lambda_stack
        self.knowledge_base_id = Fn.import_value("OscarKnowledgeBaseId")
        self.env_name = environment

        # Same construct IDs as before, so CloudFormation keeps the existing guardrail.
        self.guardrail, self.guardrail_version = create_guardrail(self, self.env_name)

        self._create_agentcore_runtime(agents or [])

    # -----------------------AgentCore--------------------------------------
    def _create_agentcore_runtime(self, agents: List) -> None:
        """Create the AgentCore Runtime that runs agentcore/ (supervisors + specialists)."""
        # Prompts and tools for the container, exported from the agent definitions at synth time.
        write_specs(agents, AGENTCORE_DIR / "specs")
        image = ecr_assets.DockerImageAsset(
            self, "OscarAgentCoreImage",
            directory=str(AGENTCORE_DIR),
            platform=ecr_assets.Platform.LINUX_AMD64,
        )

        policy_definitions = OscarPolicyDefinitions(self.account, self.region, self.env_name)
        lambda_arns = {agent.name: self.lambda_stack.lambda_functions[agent.name].function_arn for agent in agents}
        lambda_arns["communication"] = self.lambda_stack.lambda_functions[
            self.lambda_stack.get_communication_handler_lambda_function_name(self.env_name)
        ].function_arn

        role = iam.Role(
            self, "OscarAgentCoreRuntimeRole",
            assumed_by=iam.ServicePrincipal(
                "bedrock-agentcore.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:*"},
                },
            ),
            description=f"Execution role for the OSCAR AgentCore runtime ({self.env_name})",
        )
        for statement in policy_definitions.get_agentcore_runtime_policies(
            model_ids=sorted({agent.get_foundation_model() for agent in agents} | {SUPERVISOR_MODEL}),
            guardrail_arn=self.guardrail.attr_guardrail_arn,
            knowledge_base_id=self.knowledge_base_id,
            lambda_arns=list(lambda_arns.values()),
        ):
            role.add_to_policy(statement)
        image.repository.grant_pull(role)

        runtime = agentcore.CfnRuntime(
            self, "OscarAgentCoreRuntime",
            agent_runtime_name=policy_definitions.agentcore_runtime_name,
            description=f"OSCAR supervisors and specialists ({self.env_name})",
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(
                    container_uri=image.image_uri,
                ),
            ),
            role_arn=role.role_arn,
            # PUBLIC: AgentCore-managed outbound access. Inbound stays IAM (SigV4) only:
            # no authorizer is configured, so callers need bedrock-agentcore:InvokeAgentRuntime.
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(network_mode="PUBLIC"),
            protocol_configuration="HTTP",
            lifecycle_configuration=agentcore.CfnRuntime.LifecycleConfigurationProperty(
                idle_runtime_session_timeout=AGENTCORE_IDLE_SESSION_TIMEOUT_SECONDS,
            ),
            environment_variables={
                "OSCAR_REGION": self.region,
                "OSCAR_LAMBDA_ARNS": self.to_json_string(lambda_arns),
                "KNOWLEDGE_BASE_ID": self.knowledge_base_id,
                "GUARDRAIL_ID": self.guardrail.attr_guardrail_id,
                "GUARDRAIL_VERSION": self.guardrail_version.attr_version,
            },
        )
        # x86_64 runs only on platform version V2, and the architecture can't be changed
        # after the runtime is created. CDK 2.235.0 has no fields for these yet.
        runtime.add_property_override("PlatformVersion", "V2")
        runtime.add_property_override("CpuConfigurations", [{"Architecture": "X86_64"}])
        runtime.node.add_dependency(role)  # permissions must exist before the runtime starts

        agentcore.CfnRuntimeEndpoint(
            self, "OscarAgentCoreLiveEndpoint",
            agent_runtime_id=runtime.attr_agent_runtime_id,
            agent_runtime_version=runtime.attr_agent_runtime_version,
            name=AGENTCORE_ENDPOINT_NAME,
            description=f"Live endpoint for the OSCAR AgentCore runtime ({self.env_name})",
        )
        # Where AgentCore writes the container's stdout/stderr for this endpoint
        # (/aws/bedrock-agentcore/runtimes/<runtime-id>-<endpoint-name>). The security
        # monitoring stack attaches the guardrail alarm here.
        self.runtime_log_group_name = Fn.join("", [
            "/aws/bedrock-agentcore/runtimes/", runtime.attr_agent_runtime_id, f"-{AGENTCORE_ENDPOINT_NAME}",
        ])

        ssm.StringParameter(
            self, "AgentCoreRuntimeArnParam",
            parameter_name=get_ssm_param_paths(self.env_name)["agentcore_runtime_arn"],
            string_value=runtime.attr_agent_runtime_arn,
            description=f"OSCAR AgentCore runtime ARN for {self.env_name}",
        )
