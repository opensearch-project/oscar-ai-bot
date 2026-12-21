# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Base agent definition for OSCAR modules."""

import importlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List

from aws_cdk import aws_iam as iam

from agentcore.tools import ActionGroupSpec
from utils.foundation_models import FoundationModels


@dataclass
class MonitoringConfig:
    """A metric filter + alarm for an agent's Lambda log group."""
    pattern: str
    alarm_threshold: int
    period_minutes: int = 5
    description: str = ""


@dataclass
class SecretConfig:
    """A secret that an agent needs created in AWS Secrets Manager.

    The full secret name is derived as: oscar-{agent.name}-{name_suffix}-{env}
    """
    name_suffix: str
    description: str
    env_var: str


@dataclass
class LambdaConfig:
    """Configuration for an agent's Lambda function."""
    entry: str
    index: str = "lambda_function.py"
    handler: str = "lambda_handler"
    timeout_seconds: int = 120
    memory_size: int = 512
    reserved_concurrency: int = 10
    environment_variables: Dict[str, str] = field(default_factory=dict)
    needs_vpc: bool = False


class OscarAgent(ABC):
    """Base class for all OSCAR agent modules.

    Each agent encapsulates everything needed for a Bedrock collaborator agent:
    IAM policies, Lambda config, action groups, and agent instructions.
    """

    _NAME_PATTERN = re.compile(r'^[a-z]+$|^[A-Z][a-zA-Z]+$')

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if getattr(cls.name, '__isabstractmethod__', False):
            return
        name = cls.name.fget(None) if isinstance(cls.name, property) else cls.name
        if not OscarAgent._NAME_PATTERN.match(name):
            raise ValueError(
                f"Agent name '{name}' must be a single lowercase word "
                f"(e.g. 'jenkins') or CamelCase (e.g. 'SecurityAdvisories')."
            )

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique module name, e.g. 'jenkins', 'SecurityAdvisories'."""
        ...

    @abstractmethod
    def get_lambda_config(self) -> LambdaConfig:
        """Lambda function configuration."""
        ...

    @abstractmethod
    def get_iam_policies(self, account_id: str, region: str, env: str) -> List[iam.PolicyStatement]:
        """IAM policy statements for this module's Lambda role."""
        ...

    def get_tool_groups(self) -> List[ActionGroupSpec]:
        """This agent's tools from agents/<name>/tool_specs.py, as [{name, description, functions}].

        The group name is sent to the Lambda as the event's actionGroup, so keep it stable.
        """
        specs = importlib.import_module(f"agents.{self.name}.tool_specs")
        if hasattr(specs, "ACTION_GROUPS"):
            return specs.ACTION_GROUPS
        return [{
            "name": specs.ACTION_GROUP_NAME,
            "description": specs.ACTION_GROUP_DESCRIPTION,
            "functions": specs.FUNCTIONS,
        }]

    @abstractmethod
    def get_agent_instruction(self) -> str:
        """Bedrock agent instruction prompt."""
        ...

    @abstractmethod
    def get_collaborator_instruction(self) -> str:
        """Instruction the supervisor uses when routing to this collaborator."""
        ...

    @abstractmethod
    def get_collaborator_name(self) -> str:
        """Display name for the collaborator, e.g. 'Jenkins-Specialist'."""
        ...

    def get_access_level(self) -> str:
        """Which supervisor(s) get this collaborator: 'privileged', 'limited', or 'both'.
        Default: 'limited' (available to limited supervisor only).
        Override to 'privileged' for privileged-only or 'both' for both supervisors."""
        return "limited"

    def get_managed_policies(self) -> List[str]:
        """AWS managed policy names for the Lambda role."""
        return ["service-role/AWSLambdaBasicExecutionRole"]

    def uses_knowledge_base(self) -> bool:
        """Whether to attach the knowledge base to this agent."""
        return True

    def get_secrets(self) -> List[SecretConfig]:
        """Secrets this agent needs in AWS Secrets Manager.
        Override to declare agent-specific secrets. Default: none."""
        return []

    def get_foundation_model(self) -> str:
        """Foundation model ID."""
        return FoundationModels.CLAUDE_5_5_SONNET.value

    def get_monitoring_config(self) -> List['MonitoringConfig']:
        """Metric filters and alarms for this agent's Lambda log group.
        Override to declare agent-specific monitoring. Default: none."""
        return []
