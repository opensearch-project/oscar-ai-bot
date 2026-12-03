#!/usr/bin/env python
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""
Security monitoring stack for OSCAR.

Creates CloudWatch metric filters and alarms from:
1. Core Slack bot monitoring (unauthorized access, prompt injection, identity spoofing)
2. AgentCore runtime monitoring (guardrail interventions, logged by agentcore/app.py)
3. Agent-declared monitoring via get_monitoring_config()
"""

from typing import Any, List, Optional

from aws_cdk import Duration, Stack
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subs
from aws_cdk import custom_resources as cr
from aws_cdk.aws_lambda_python_alpha import PythonFunction
from constructs import Construct

from agents.base_agent import MonitoringConfig

CORE_MONITORING = [
    MonitoringConfig(
        pattern="UNAUTHORIZED_DM_ATTEMPT",
        alarm_threshold=5,
        description="Multiple unauthorized DM attempts detected",
    ),
    MonitoringConfig(
        pattern="PROMPT_INJECTION_DETECTED",
        alarm_threshold=3,
        description="Prompt injection attempts detected",
    ),
    MonitoringConfig(
        pattern="IDENTITY_SPOOFING_ATTEMPT",
        alarm_threshold=3,
        description="USER_ID marker injection attempts detected",
    ),
    # Logged by the Slack bot's AgentCore invoker (lambda/oscar-agent/bedrock/).
    MonitoringConfig(
        pattern="AGENTCORE_INVOKE_FAILED",
        alarm_threshold=5,
        period_minutes=15,
        description="OSCAR answers are failing (AgentCore errors, throttling or timeouts)",
    ),
    MonitoringConfig(
        pattern="AGENTCORE_SLOW_RESPONSE",
        alarm_threshold=5,
        period_minutes=15,
        description="OSCAR answers are slow (over 60 seconds)",
    ),
]

# Logged by the AgentCore container (agentcore/app.py).
RUNTIME_MONITORING = [
    MonitoringConfig(
        pattern="GUARDRAIL_INTERVENED",
        alarm_threshold=10,
        description="High rate of guardrail interventions",
    ),
    MonitoringConfig(
        pattern="SPECIALIST_FAILED",
        alarm_threshold=5,
        period_minutes=15,
        description="OSCAR specialists are failing inside the AgentCore runtime",
    ),
]
RUNTIME_LOG_RETENTION_DAYS = 90  # runtime logs can contain user prompts; don't keep them forever

WEBHOOK_MONITORING = [
    MonitoringConfig(
        pattern="WEBHOOK_REPLAY_REJECTED",
        alarm_threshold=10,
        description="Webhook replay attack attempts detected",
    ),
]


class OscarSecurityMonitoringStack(Stack):
    """CloudWatch metric filters and alarms for OSCAR security events."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        environment: str,
        permissions_stack: Any,
        secrets_stack: Any,
        storage_stack: Any = None,
        agents: Optional[List[Any]] = None,
        runtime_log_group_name: Optional[str] = None,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.env_name = environment

        self.alert_topic = sns.Topic(
            self, "OscarSecurityAlerts",
            topic_name=f"oscar-security-alerts-{environment}",
            display_name="OSCAR Security Monitoring Alerts",
        )

        # Notification Lambda — posts alarm messages to Slack
        notification_lambda = self._create_notification_lambda(permissions_stack, environment)
        self.alert_topic.add_subscription(subs.LambdaSubscription(notification_lambda))

        # Also subscribe to storage alerts if available
        if storage_stack and hasattr(storage_stack, 'alert_topic'):
            storage_stack.alert_topic.add_subscription(subs.LambdaSubscription(notification_lambda))

        # Core Slack bot monitoring
        supervisor_log_group = self._ensure_log_group(
            "SupervisorLogs", f"/aws/lambda/oscar-supervisor-agent-{environment}",
        )
        for config in CORE_MONITORING:
            self._create_filter_and_alarm("core", supervisor_log_group, config)

        # AgentCore runtime monitoring
        if runtime_log_group_name:
            runtime_log_group = self._ensure_log_group(
                "RuntimeLogs", runtime_log_group_name, retention_days=RUNTIME_LOG_RETENTION_DAYS,
            )
            for config in RUNTIME_MONITORING:
                self._create_filter_and_alarm("runtime", runtime_log_group, config)

        # Webhook handler monitoring
        webhook_log_group = self._ensure_log_group(
            "WebhookHandlerLogs", f"/aws/lambda/oscar-github-webhook-handler-{environment}",
        )
        for config in WEBHOOK_MONITORING:
            self._create_filter_and_alarm("webhook", webhook_log_group, config)

        # Agent-declared monitoring
        for agent in (agents or []):
            monitoring_configs = agent.get_monitoring_config()
            if not monitoring_configs:
                continue
            log_group = self._ensure_log_group(
                f"{agent.name.title()}Logs", f"/aws/lambda/oscar-{agent.name}-{environment}",
            )
            for config in monitoring_configs:
                self._create_filter_and_alarm(agent.name, log_group, config)

        # Dashboard
        self._create_dashboard(environment, agents or [])

    def _ensure_log_group(
        self, construct_id: str, log_group_name: str, retention_days: Optional[int] = None,
    ) -> logs.ILogGroup:
        """Return the log group, creating it first if it doesn't exist yet.

        Lambda and AgentCore create their log groups on first use, so on a new account they
        don't exist yet and attaching a metric filter fails the deploy. Groups that already
        exist are left alone (the create call ignores "already exists"), and nothing is
        deleted with this stack.
        """
        arn = f"arn:aws:logs:{self.region}:{self.account}:log-group:{log_group_name}"
        policy = cr.AwsCustomResourcePolicy.from_statements([iam.PolicyStatement(
            actions=["logs:CreateLogGroup", "logs:PutRetentionPolicy"], resources=[arn, f"{arn}:*"],
        )])
        create = cr.AwsCustomResource(
            self, f"{construct_id}Create",
            on_create=cr.AwsSdkCall(
                service="CloudWatchLogs", action="createLogGroup",
                parameters={"logGroupName": log_group_name},
                physical_resource_id=cr.PhysicalResourceId.of(log_group_name),
                ignore_error_codes_matching="ResourceAlreadyExistsException",
            ),
            policy=policy,
            install_latest_aws_sdk=False,
        )
        if retention_days:
            retention_call = cr.AwsSdkCall(
                service="CloudWatchLogs", action="putRetentionPolicy",
                parameters={"logGroupName": log_group_name, "retentionInDays": retention_days},
                physical_resource_id=cr.PhysicalResourceId.of(f"{log_group_name}-retention"),
            )
            retention = cr.AwsCustomResource(
                self, f"{construct_id}Retention",
                on_create=retention_call, on_update=retention_call,
                policy=policy, install_latest_aws_sdk=False,
            )
            retention.node.add_dependency(create)
        log_group = logs.LogGroup.from_log_group_name(self, construct_id, log_group_name)
        log_group.node.add_dependency(create)
        return log_group

    def _create_filter_and_alarm(
        self, source: str, log_group: logs.ILogGroup, config: MonitoringConfig
    ) -> None:
        """Create a metric filter and alarm from a MonitoringConfig."""
        metric_name = f"{source}-{config.pattern.replace(' ', '-')}"
        construct_prefix = f"{source.title()}{config.pattern.replace(' ', '').replace('_', '')}"

        metric_filter = logs.MetricFilter(
            self, f"{construct_prefix}Filter",
            log_group=log_group,
            filter_pattern=logs.FilterPattern.literal(config.pattern),
            metric_namespace="OSCAR/Security",
            metric_name=metric_name,
            metric_value="1",
        )
        metric_filter.node.add_dependency(log_group)  # the log group must exist first

        alarm = cloudwatch.Alarm(
            self, f"{construct_prefix}Alarm",
            alarm_name=f"oscar-{source}-{config.pattern.replace(' ', '-').lower()}-{self.env_name}",
            alarm_description=config.description,
            metric=cloudwatch.Metric(
                namespace="OSCAR/Security",
                metric_name=metric_name,
                statistic=cloudwatch.Stats.SUM,
                period=Duration.minutes(config.period_minutes),
            ),
            threshold=config.alarm_threshold,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        alarm.add_alarm_action(cw_actions.SnsAction(self.alert_topic))

    def _create_dashboard(self, environment: str, agents: List[Any]) -> None:
        """Create a CloudWatch dashboard with OSCAR security metrics."""
        dashboard = cloudwatch.Dashboard(
            self, "OscarDashboard",
            dashboard_name=f"oscar-security-{environment}",
        )

        # Core security metrics
        security_widgets = []
        for config in CORE_MONITORING + RUNTIME_MONITORING + WEBHOOK_MONITORING:
            source = ("webhook" if config in WEBHOOK_MONITORING
                      else "runtime" if config in RUNTIME_MONITORING else "core")
            metric_name = f"{source}-{config.pattern.replace(' ', '-')}"
            security_widgets.append(cloudwatch.GraphWidget(
                title=config.description or config.pattern,
                left=[cloudwatch.Metric(
                    namespace="OSCAR/Security",
                    metric_name=metric_name,
                    statistic=cloudwatch.Stats.SUM,
                    period=Duration.minutes(5),
                )],
                width=8,
            ))
        dashboard.add_widgets(*security_widgets)

        # Agent metrics
        for agent in agents:
            configs = agent.get_monitoring_config()
            if not configs:
                continue
            agent_widgets = []
            for config in configs:
                metric_name = f"{agent.name}-{config.pattern.replace(' ', '-')}"
                agent_widgets.append(cloudwatch.GraphWidget(
                    title=f"{agent.name}: {config.description or config.pattern}",
                    left=[cloudwatch.Metric(
                        namespace="OSCAR/Security",
                        metric_name=metric_name,
                        statistic=cloudwatch.Stats.SUM,
                        period=Duration.minutes(5),
                    )],
                    width=8,
                ))
            dashboard.add_widgets(*agent_widgets)

    def _create_notification_lambda(self, permissions_stack: Any, environment: str) -> PythonFunction:
        """Create the SNS-to-Slack notification Lambda."""
        from stacks.secrets_stack import OscarSecretsStack

        return PythonFunction(
            self, "NotificationHandler",
            function_name=f"oscar-notification-handler-{environment}",
            runtime=lambda_.Runtime.PYTHON_3_12,
            entry="lambda/oscar-notification-handler",
            index="lambda_function.py",
            handler="lambda_handler",
            timeout=Duration.seconds(30),
            memory_size=256,
            role=permissions_stack.alarm_notification_role,
            environment={
                "CENTRAL_SECRET_NAME": OscarSecretsStack.get_central_env_secret_name(environment),
            },
        )
