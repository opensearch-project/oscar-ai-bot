# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests for OSCAR Security Monitoring stack."""

import json
import os

import pytest
from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template

from agents.jenkins import JenkinsAgent
from agents.metrics import MetricsAgent
from stacks.permissions_stack import OscarPermissionsStack
from stacks.secrets_stack import OscarSecretsStack
from stacks.security_monitoring_stack import (CORE_MONITORING,
                                              RUNTIME_LOG_RETENTION_DAYS,
                                              RUNTIME_MONITORING,
                                              WEBHOOK_MONITORING,
                                              OscarSecurityMonitoringStack)
from stacks.storage_stack import OscarStorageStack

ALL_AGENTS = [JenkinsAgent(), MetricsAgent()]
ENV = Environment(account="123456789012", region="us-east-1")
RUNTIME_LOG_GROUP = "/aws/bedrock-agentcore/runtimes/oscar_dev-abc123-LIVE"


@pytest.fixture(scope="module")
def template():
    os.environ["CDK_DEFAULT_ACCOUNT"] = "123456789012"
    os.environ["CDK_DEFAULT_REGION"] = "us-east-1"

    app = App(context={"aws:cdk:bundling-stacks": []})

    permissions = OscarPermissionsStack(
        app, "MonPerms", environment="dev", agents=ALL_AGENTS, env=ENV,
    )
    secrets = OscarSecretsStack(
        app, "MonSecrets", environment="dev", agents=ALL_AGENTS, env=ENV,
    )
    storage = OscarStorageStack(app, "MonStorage", environment="dev", env=ENV)

    stack = OscarSecurityMonitoringStack(
        app, "TestSecurityMonitoring",
        environment="dev",
        permissions_stack=permissions,
        secrets_stack=secrets,
        storage_stack=storage,
        agents=ALL_AGENTS,
        runtime_log_group_name=RUNTIME_LOG_GROUP,
        env=ENV,
    )
    return Template.from_stack(stack)


class TestSecurityMonitoringStack:

    def test_sns_topic_created(self, template):
        template.has_resource_properties("AWS::SNS::Topic", {
            "TopicName": "oscar-security-alerts-dev",
        })

    def test_metric_filter_count(self, template):
        """Total metric filters = core + webhook + all agent-declared configs."""
        expected = len(CORE_MONITORING) + len(RUNTIME_MONITORING) + len(WEBHOOK_MONITORING) + sum(
            len(a.get_monitoring_config()) for a in ALL_AGENTS
        )
        template.resource_count_is("AWS::Logs::MetricFilter", expected)

    def test_alarm_count_matches_filters(self, template):
        """Each metric filter has exactly one alarm."""
        expected = len(CORE_MONITORING) + len(RUNTIME_MONITORING) + len(WEBHOOK_MONITORING) + sum(
            len(a.get_monitoring_config()) for a in ALL_AGENTS
        )
        template.resource_count_is("AWS::CloudWatch::Alarm", expected)

    def test_all_alarms_have_sns_action(self, template):
        alarms = template.find_resources("AWS::CloudWatch::Alarm")
        for alarm in alarms.values():
            actions = alarm["Properties"].get("AlarmActions", [])
            assert len(actions) == 1

    def test_unauthorized_dm_filter(self, template):
        template.has_resource_properties("AWS::Logs::MetricFilter", {
            "FilterPattern": Match.string_like_regexp("UNAUTHORIZED_DM_ATTEMPT"),
        })

    def test_guardrail_filter_reads_the_runtime_logs(self, template):
        """The AgentCore container logs guardrail blocks, so the alarm must watch its log group."""
        filters = [f["Properties"] for f in template.find_resources("AWS::Logs::MetricFilter").values()
                   if "GUARDRAIL_INTERVENED" in f["Properties"]["FilterPattern"]]
        assert [f["LogGroupName"] for f in filters] == [RUNTIME_LOG_GROUP]
        template.has_resource_properties("AWS::CloudWatch::Alarm", {
            "AlarmName": "oscar-runtime-guardrail_intervened-dev",
        })

    def test_runtime_logs_have_retention(self, template):
        resources = template.find_resources("Custom::AWS")
        calls = " ".join(json.dumps(r["Properties"]) for r in resources.values())
        assert "putRetentionPolicy" in calls
        assert f'\\"retentionInDays\\":{RUNTIME_LOG_RETENTION_DAYS}' in calls.replace(" ", "")

    def test_every_monitored_log_group_is_created_if_missing(self, template):
        """On a new account, Lambda/AgentCore log groups don't exist until first use."""
        creates = [r for r in template.find_resources("Custom::AWS").values()
                   if "createLogGroup" in json.dumps(r["Properties"])]
        assert len(creates) == 1 + 1 + 1 + sum(1 for a in ALL_AGENTS if a.get_monitoring_config())
        assert all("ResourceAlreadyExistsException" in json.dumps(r["Properties"]) for r in creates)

    def test_prompt_injection_filter(self, template):
        template.has_resource_properties("AWS::Logs::MetricFilter", {
            "FilterPattern": Match.string_like_regexp("PROMPT_INJECTION_DETECTED"),
        })

    def test_dashboard_created(self, template):
        template.resource_count_is("AWS::CloudWatch::Dashboard", 1)

    def test_dashboard_name(self, template):
        template.has_resource_properties("AWS::CloudWatch::Dashboard", {
            "DashboardName": "oscar-security-dev",
        })

    @pytest.mark.parametrize("pattern, log_group", [
        ("AGENTCORE_INVOKE_FAILED", "/aws/lambda/oscar-supervisor-agent-dev"),
        ("AGENTCORE_SLOW_RESPONSE", "/aws/lambda/oscar-supervisor-agent-dev"),
        ("SPECIALIST_FAILED", RUNTIME_LOG_GROUP),
    ])
    def test_agentcore_error_and_latency_alarms(self, template, pattern, log_group):
        filters = [f["Properties"] for f in template.find_resources("AWS::Logs::MetricFilter").values()
                   if pattern in f["Properties"]["FilterPattern"]]
        assert [f["LogGroupName"] for f in filters] == [log_group]
