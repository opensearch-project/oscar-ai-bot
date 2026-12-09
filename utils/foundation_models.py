"""
Foundation model definitions for AWS Bedrock.
"""

from enum import Enum


class FoundationModels(Enum):
    """Supported foundation models for Bedrock."""
    AMAZON_TITAN_2_0 = "amazon.titan-embed-text-v2:0"
    CLAUDE_5_5_SONNET = "us.anthropic.claude-sonnet-5-5"
