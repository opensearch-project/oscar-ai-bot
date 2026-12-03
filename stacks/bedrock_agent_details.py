#!/usr/bin/env python
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""
SSM Parameter Store paths for OSCAR's agent configuration.

The agents stack writes the AgentCore runtime ARN here; the Slack bot reads it.
"""

from typing import Dict


def get_ssm_param_paths(env: str) -> Dict[str, str]:
    """Get SSM parameter paths for the given environment (e.g. 'dev', 'prod')."""
    return {
        "agentcore_runtime_arn": f"/oscar/{env}/agentcore/runtime-arn",
    }
