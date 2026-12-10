#!/usr/bin/env python
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
#
# The OpenSearch Contributors require contributions made to
# this file be licensed under the Apache-2.0 license or a
# compatible open source license.
"""
Least-privilege policy definitions for OSCAR components.

This module defines granular IAM policies with resource-specific access
and principle of least privilege for all OSCAR components.
"""

from typing import List

from aws_cdk import aws_iam as iam

from .lambda_stack import OscarLambdaStack
from .secrets_stack import OscarSecretsStack
from .storage_stack import OscarStorageStack


class OscarPolicyDefinitions:
    """
    Centralized policy definitions for OSCAR components.
    This class provides least-privilege IAM policy statements for different
    OSCAR components with resource-specific access controls.
    """

    def __init__(self, account_id: str, region: str, env_name: str) -> None:
        """
        Initialize policy definitions.
        Args:
            account_id: AWS account ID
            region: AWS region
        """
        self.account_id = account_id
        self.region = region
        self.env_name = env_name

    def get_bedrock_agent_policies(self) -> List[iam.PolicyStatement]:
        """
        Get least-privilege policies for Bedrock agents.
        Returns:
            List of IAM policy statements for Bedrock agents
        """
        return [
            # Lambda invocation for action groups
            iam.PolicyStatement(
                sid="InvokeActionGroupLambdas",
                effect=iam.Effect.ALLOW,
                actions=["lambda:InvokeFunction"],
                resources=[
                    f"arn:aws:lambda:{self.region}:{self.account_id}:function:*oscar*{self.env_name}"
                ]
            ),

            # Knowledge Base retrieval
            iam.PolicyStatement(
                sid="KnowledgeBaseRetrieval",
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:Retrieve",
                    "bedrock:RetrieveAndGenerate"
                ],
                resources=["*"]
            ),

            # Guardrail invocation
            iam.PolicyStatement(
                sid="GuardrailAccess",
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:ApplyGuardrail",
                    "bedrock:GetGuardrail",
                ],
                resources=[
                    f"arn:aws:bedrock:{self.region}:{self.account_id}:guardrail/*"
                ]
            ),

            # Foundation model access
            iam.PolicyStatement(
                sid="FoundationModelAccess",
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                    "bedrock:CreateInferenceProfile",
                    "bedrock:GetInferenceProfile",
                    "bedrock:GetFoundationModel"
                ],
                resources=["*"]
            ),

            iam.PolicyStatement(
                sid="AmazonBedrockAgentInferencProfilePolicy2",
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:GetInferenceProfile",
                    "bedrock:ListInferenceProfiles",
                    "bedrock:DeleteInferenceProfile",
                    "bedrock:TagResource",
                    "bedrock:UntagResource",
                    "bedrock:ListTagsForResource"
                ],
                resources=[
                    "arn:aws:bedrock:*:*:inference-profile/*",
                    "arn:aws:bedrock:*:*:application-inference-profile/*"
                ]
            ),

            iam.PolicyStatement(
                sid="AmazonBedrockAgentsMultiAgentsPoliciesProd",
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:GetAgentAlias",
                    "bedrock:InvokeAgent"
                ],
                resources=[
                    "arn:aws:bedrock:*:*:agent/*",
                    "arn:aws:bedrock:*:*:agent-alias/*"
                ]
            )
        ]

    def get_lambda_base_policies(self) -> List[iam.PolicyStatement]:
        """
        Get base policies for Lambda functions.
        Returns:
            List of IAM policy statements for base Lambda functions
        """
        return [
            # Call OSCAR's AgentCore runtime, and no other runtime
            iam.PolicyStatement(
                sid="InvokeOscarAgentCoreRuntime",
                effect=iam.Effect.ALLOW,
                actions=["bedrock-agentcore:InvokeAgentRuntime"],
                resources=[
                    self.agentcore_runtime_arn_pattern(),
                    f"{self.agentcore_runtime_arn_pattern()}/runtime-endpoint/*",
                ]
            ),

            iam.PolicyStatement(
                sid="DynamoDBContextAccess",
                effect=iam.Effect.ALLOW,
                actions=[
                    "dynamodb:GetItem",
                    "dynamodb:PutItem",
                    "dynamodb:UpdateItem",
                    "dynamodb:Query",
                    "dynamodb:Scan"
                ],
                resources=[
                    f"arn:aws:dynamodb:{self.region}:{self.account_id}:table/{OscarStorageStack.get_dynamodb_table_name(self.env_name)}"
                ]
            ),

            # Secrets Manager access for central environment
            iam.PolicyStatement(
                sid="CentralSecretsAccess",
                effect=iam.Effect.ALLOW,
                actions=["secretsmanager:GetSecretValue"],
                resources=[
                    f"arn:aws:secretsmanager:{self.region}:{self.account_id}:secret:{OscarSecretsStack.get_central_env_secret_name(self.env_name)}"
                ]
            ),

            # Bedrock model access for direct invocation
            iam.PolicyStatement(
                sid="BedrockModelInvocation",
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:InvokeModel"
                ],
                resources=[
                    f"arn:aws:bedrock:{self.region}::foundation-model/*",
                    f"arn:aws:bedrock:{self.region}:{self.account_id}:inference-profile/*"
                ]
            ),

            # Lambda self-invocation for async processing
            iam.PolicyStatement(
                sid="LambdaSelfInvocation",
                effect=iam.Effect.ALLOW,
                actions=["lambda:InvokeFunction"],
                resources=[
                    f"arn:aws:lambda:{self.region}:{self.account_id}:function:oscar*{self.env_name}"
                ]
            ),

            # SSM Parameter Store access for the AgentCore runtime's address
            iam.PolicyStatement(
                sid="SSMParameterAccess",
                effect=iam.Effect.ALLOW,
                actions=["ssm:GetParameter"],
                resources=[
                    f"arn:aws:ssm:{self.region}:{self.account_id}:parameter/oscar/{self.env_name}/agentcore/*"
                ]
            )
        ]

    def get_communication_handler_policies(self) -> List[iam.PolicyStatement]:
        """
        Get policies for communication handler Lambda.
        Returns:
            List of IAM policy statements for communication handler
        """
        return [
            # DynamoDB access for message routing and context
            iam.PolicyStatement(
                sid="MessageRoutingDynamoDBAccess",
                effect=iam.Effect.ALLOW,
                actions=[
                    "dynamodb:GetItem",
                    "dynamodb:PutItem",
                    "dynamodb:UpdateItem",
                    "dynamodb:Query"
                ],
                resources=[
                    f"arn:aws:dynamodb:{self.region}:{self.account_id}:table/oscar-sessions*",
                    f"arn:aws:dynamodb:{self.region}:{self.account_id}:table/{OscarStorageStack.get_dynamodb_table_name(self.env_name)}"
                ]
            ),

            # Secrets Manager access for Slack credentials
            iam.PolicyStatement(
                sid="SlackSecretsAccess",
                effect=iam.Effect.ALLOW,
                actions=["secretsmanager:GetSecretValue"],
                resources=[
                    f"arn:aws:secretsmanager:{self.region}:{self.account_id}:secret:{OscarSecretsStack.get_central_env_secret_name(self.env_name)}"
                ]
            ),

            # Lambda invocation for other OSCAR functions
            iam.PolicyStatement(
                sid="InvokeOscarLambdas",
                effect=iam.Effect.ALLOW,
                actions=["lambda:InvokeFunction"],
                resources=[
                    f"arn:aws:lambda:{self.region}:{self.account_id}:function:{OscarLambdaStack.get_supervisor_agent_function_name(self.env_name)}"
                ]
            )
        ]

    def get_github_webhook_handler_policies(self) -> List[iam.PolicyStatement]:
        """Get policies for the GitHub webhook handler Lambda."""
        return [
            iam.PolicyStatement(
                sid="WebhookSecretsAccess",
                effect=iam.Effect.ALLOW,
                actions=["secretsmanager:GetSecretValue"],
                resources=[
                    f"arn:aws:secretsmanager:{self.region}:{self.account_id}:secret:oscar-github-webhook-{self.env_name}*",
                ],
            ),
        ]

    def get_api_gateway_policies(self) -> List[iam.PolicyStatement]:
        """
        Get policies for API Gateway.
        Returns:
            List of IAM policy statements for API Gateway
        """
        return [
            # Lambda invocation for Slack webhooks
            iam.PolicyStatement(
                sid="SlackWebhookLambdaInvocation",
                effect=iam.Effect.ALLOW,
                actions=["lambda:InvokeFunction"],
                resources=[
                    f"arn:aws:lambda:{self.region}:{self.account_id}:function:*oscar*{self.env_name}"
                ]
            ),

            # CloudWatch Logs for API Gateway
            iam.PolicyStatement(
                sid="ApiGatewayLogsAccess",
                effect=iam.Effect.ALLOW,
                actions=[
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:DescribeLogGroups",
                    "logs:DescribeLogStreams"
                ],
                resources=[
                    f"arn:aws:logs:{self.region}:{self.account_id}:log-group:/aws/apigateway/oscar-*"
                ]
            )
        ]

    # --------------------------AgentCore-----------------------------------
    @property
    def agentcore_runtime_name(self) -> str:
        """AgentCore runtime names allow only letters, digits and underscores."""
        return f"oscar_{self.env_name}".replace("-", "_")

    def agentcore_runtime_arn_pattern(self) -> str:
        """ARN of OSCAR's runtime. AgentCore appends a random suffix to the name."""
        return f"arn:aws:bedrock-agentcore:{self.region}:{self.account_id}:runtime/{self.agentcore_runtime_name}-*"

    def get_agentcore_runtime_policies(
        self,
        model_ids: List[str],
        guardrail_arn: str,
        knowledge_base_id: str,
        lambda_arns: List[str],
        image_repository_arn: str,
    ) -> List[iam.PolicyStatement]:
        """
        Least-privilege policies for the OSCAR AgentCore Runtime execution role.

        Based on the AgentCore Runtime execution role in the AWS docs, narrowed to
        OSCAR's own model(s), guardrail, knowledge base, tool Lambdas and image
        repository. Workload identity
        (GetWorkloadAccessToken*) is omitted because OSCAR uses no OAuth integrations.
        """
        runtime_log_groups = f"arn:aws:logs:{self.region}:{self.account_id}:log-group:/aws/bedrock-agentcore/runtimes"
        model_resources: List[str] = []
        for model_id in model_ids:
            # Cross-region inference profiles (us./eu./apac./global.) route to the base model in several regions.
            prefix, _, rest = model_id.partition(".")
            base_model = rest if prefix in ("us", "eu", "apac", "global") else model_id
            model_resources.append(f"arn:aws:bedrock:{self.region}:{self.account_id}:inference-profile/{model_id}")
            model_resources.append(f"arn:aws:bedrock:*::foundation-model/{base_model}")
        return [
            iam.PolicyStatement(
                sid="InvokeOscarModels",
                actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                resources=sorted(set(model_resources)),
            ),
            iam.PolicyStatement(
                sid="ApplyOscarGuardrail",
                actions=["bedrock:ApplyGuardrail"],
                resources=[guardrail_arn],
            ),
            iam.PolicyStatement(
                sid="RetrieveFromOscarKnowledgeBase",
                actions=["bedrock:Retrieve"],
                resources=[f"arn:aws:bedrock:{self.region}:{self.account_id}:knowledge-base/{knowledge_base_id}"],
            ),
            iam.PolicyStatement(
                sid="PullOscarImage",
                actions=["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
                resources=[image_repository_arn],
            ),
            iam.PolicyStatement(
                sid="GetEcrAuthorizationToken",
                actions=["ecr:GetAuthorizationToken"],
                resources=["*"],
            ),
            iam.PolicyStatement(
                sid="InvokeOscarToolLambdas",
                actions=["lambda:InvokeFunction"],
                resources=lambda_arns,
            ),
            iam.PolicyStatement(
                sid="RuntimeLogGroups",
                actions=["logs:DescribeLogStreams", "logs:CreateLogGroup"],
                resources=[f"{runtime_log_groups}/*"],
            ),
            iam.PolicyStatement(
                sid="DescribeLogGroups",
                actions=["logs:DescribeLogGroups"],
                resources=[f"arn:aws:logs:{self.region}:{self.account_id}:log-group:*"],
            ),
            iam.PolicyStatement(
                sid="RuntimeLogEvents",
                actions=["logs:CreateLogStream", "logs:PutLogEvents"],
                resources=[f"{runtime_log_groups}/*:log-stream:*"],
            ),
            iam.PolicyStatement(
                sid="RuntimeTracing",
                actions=["xray:PutTraceSegments", "xray:PutTelemetryRecords",
                         "xray:GetSamplingRules", "xray:GetSamplingTargets"],
                resources=["*"],
            ),
            iam.PolicyStatement(
                sid="RuntimeMetrics",
                actions=["cloudwatch:PutMetricData"],
                resources=["*"],
                conditions={"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
            ),
        ]
