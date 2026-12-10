#!/usr/bin/env python
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
#
# The OpenSearch Contributors require contributions made to
# this file be licensed under the Apache-2.0 license or a
# compatible open source license.
"""
Permissions stack for OSCAR CDK automation.

This module defines IAM roles and policies for all OSCAR components including
Bedrock agents, Lambda functions, API Gateway, and cross-account access.
"""

from typing import Dict, List, Optional

from aws_cdk import Stack
from aws_cdk import aws_iam as iam
from constructs import Construct

from .policy_definitions import OscarPolicyDefinitions


class OscarPermissionsStack(Stack):
    """
    IAM permissions and roles for OSCAR infrastructure.
    This construct creates all necessary IAM roles and policies for OSCAR components
    with least-privilege access and proper security boundaries.
    """

    def __init__(self, scope: Construct, construct_id: str, environment: str, agents: Optional[List] = None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.account_id = self.env.account
        self.aws_region = self.env.region
        self.env_name = environment

        # Initialize policy definitions for core roles
        self.policy_definitions = OscarPolicyDefinitions(self.account_id, self.aws_region, self.env_name)

        # Create core IAM roles
        self.bedrock_agent_role = self._create_bedrock_agent_role()
        self.lambda_execution_roles = self._create_core_lambda_roles()
        self.api_gateway_role = self._create_api_gateway_role()
        self.alarm_notification_role = self._create_alarm_notification_role()

        # GitHub webhook handler role
        self.github_webhook_role = self._create_github_webhook_role()

        # Release notifier role
        self.release_notifier_role = self._create_release_notifier_role()

        # AgentCore runtime role (the agents stack attaches its policies)
        self.agentcore_runtime_role = self._create_agentcore_runtime_role()

        # Create agent roles
        self.agent_roles: Dict[str, iam.Role] = {}
        if agents:
            self.agent_roles = self._create_agent_roles(agents)

    def _create_bedrock_agent_role(self) -> iam.Role:
        role = iam.Role(
            self, "BedrockAgentExecutionRole",
            assumed_by=iam.ServicePrincipal("bedrock.amazonaws.com"),
            description="Execution role for OSCAR Bedrock agents"
        )
        for policy_statement in self.policy_definitions.get_bedrock_agent_policies():
            # Unused by AgentCore, but previously deployed Bedrock agents still import this
            # export until the agents stack updates. Keep it for one release; remove the role and
            # this export in the follow-up cleanup release.
            self.export_value(role.role_arn)
            role.add_to_policy(policy_statement)
        return role

    def _create_agentcore_runtime_role(self) -> iam.Role:
        """Role the OSCAR AgentCore runtime runs as.

        Its policies are attached in the agents stack, because they name resources created
        after this stack: the guardrail, the tool Lambdas and the image repository.
        """
        return iam.Role(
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

    def _create_core_lambda_roles(self) -> Dict[str, iam.Role]:
        """Create Lambda execution roles for core (non-agent) functions."""
        roles = {}

        # Base role for oscar-agent
        base_role = iam.Role(
            self, "BaseLambdaExecutionRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole")
            ],
            description="Base execution role for OSCAR Lambda functions"
        )
        for stmt in self.policy_definitions.get_lambda_base_policies():
            base_role.add_to_policy(stmt)
        roles["base"] = base_role

        # Communication handler role
        comm_role = iam.Role(
            self, "CommunicationHandlerRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole")
            ],
            description="Execution role for OSCAR communication handler Lambda"
        )
        for stmt in self.policy_definitions.get_communication_handler_policies():
            comm_role.add_to_policy(stmt)
        roles["communication"] = comm_role

        return roles

    def _create_agent_roles(self, agents) -> Dict[str, iam.Role]:
        """Create IAM roles for agents, deduplicating by Lambda entry path.

        Agents sharing the same Lambda entry directory share a single role.
        """
        roles = {}
        created_entries: Dict[str, iam.Role] = {}

        for agent in agents:
            entry = agent.get_lambda_config().entry
            if entry in created_entries:
                roles[agent.name] = created_entries[entry]
                continue

            role_prefix = entry.split("/")[1].title()  # e.g. "agents/metrics/lambda" → "Metrics"
            managed = [
                iam.ManagedPolicy.from_aws_managed_policy_name(p)
                for p in agent.get_managed_policies()
            ]
            role = iam.Role(
                self, f"{role_prefix}LambdaRole",
                assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
                managed_policies=managed,
                description=f"Execution role for OSCAR {role_prefix.lower()} Lambda"
            )
            for stmt in agent.get_iam_policies(self.account_id, self.aws_region, self.env_name):
                role.add_to_policy(stmt)
            roles[agent.name] = role
            created_entries[entry] = role
        return roles

    def _create_github_webhook_role(self) -> iam.Role:
        role = iam.Role(
            self, "GitHubWebhookHandlerRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole")
            ],
            description="Execution role for GitHub webhook handler Lambda",
        )
        for stmt in self.policy_definitions.get_github_webhook_handler_policies():
            role.add_to_policy(stmt)
        return role

    def _create_release_notifier_role(self) -> iam.Role:
        """Create the execution role for the scheduled release notifier Lambda.

        The notifier reads the central secret and the notify-state table, which the stacks
        owning those resources grant. Invoking the metrics Lambda is granted here instead,
        against the deterministic function name: granting it from the Lambda stack would make
        this stack depend on a Lambda ARN produced by a stack that already depends on this
        one, which CloudFormation rejects as a cyclic reference.
        """
        role = iam.Role(
            self, "ReleaseNotifierRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole")
            ],
            description="Execution role for OSCAR release notifier Lambda",
        )
        role.add_to_policy(iam.PolicyStatement(
            sid="InvokeMetricsLambda",
            actions=["lambda:InvokeFunction"],
            resources=[
                f"arn:aws:lambda:{self.aws_region}:{self.account_id}:function:oscar-metrics-{self.env_name}"
            ],
        ))
        return role

    def _create_api_gateway_role(self) -> iam.Role:
        role = iam.Role(
            self, "ApiGatewayExecutionRole",
            assumed_by=iam.ServicePrincipal("apigateway.amazonaws.com"),
            description="Execution role for OSCAR API Gateway"
        )
        for policy_statement in self.policy_definitions.get_api_gateway_policies():
            role.add_to_policy(policy_statement)
        return role

    def _create_alarm_notification_role(self) -> iam.Role:
        from stacks.secrets_stack import OscarSecretsStack

        role = iam.Role(
            self, "AlarmNotificationRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole"),
            ],
            description="Execution role for OSCAR alarm notification Lambda",
        )
        role.add_to_policy(iam.PolicyStatement(
            sid="CentralSecretsReadAccess",
            actions=["secretsmanager:GetSecretValue"],
            resources=[
                f"arn:aws:secretsmanager:{self.aws_region}:{self.account_id}:secret:{OscarSecretsStack.get_central_env_secret_name(self.env_name)}*"
            ],
        ))
        return role
