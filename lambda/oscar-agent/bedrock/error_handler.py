#!/usr/bin/env python3
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""
Error Handler Module for OSCAR Agent.

Turns AgentCore invocation errors into user-friendly messages.
"""

import logging

from bedrock.agent_invoker import (AgentRequestRejectedError,
                                   RuntimeNotReadyError)
from botocore.exceptions import ClientError, ReadTimeoutError

logger = logging.getLogger(__name__)

UPGRADING_MESSAGE = (
    "OSCAR is being upgraded right now. Please try again in about 15 minutes."
)
TIMEOUT_MESSAGE = (
    "Your query is taking longer than expected. If you asked for an action, check whether it ran "
    "before trying again. Otherwise, try a more specific question or try again later."
)


class AgentErrorHandler:
    """Handles error processing and user-friendly message generation for OSCAR agent."""

    @staticmethod
    def handle_agent_error(error: Exception, query: str) -> str:
        """
        Convert agent errors to user-friendly messages.

        Args:
            error: The exception that occurred
            query: The original query that failed

        Returns:
            A user-friendly error message
        """
        match error:
            case RuntimeNotReadyError():
                logger.warning("AgentCore runtime not ready: %s", error)
                return UPGRADING_MESSAGE
            case AgentRequestRejectedError():
                logger.warning("AgentCore rejected the request: %s", error)
                return "There was an issue with your query format. Please try rephrasing or shortening your question."
            case ReadTimeoutError() | TimeoutError():
                return TIMEOUT_MESSAGE
            case ClientError():
                match error.response['Error']['Code']:
                    case 'AccessDeniedException':
                        return "I don't have permission to access that information. Please contact your administrator."
                    case 'ThrottlingException' | 'ServiceQuotaExceededException':
                        return "I'm currently experiencing high load. Please wait a moment and try again."
                    case 'ValidationException':
                        return "There was an issue with your query format. Please try rephrasing your question."
                    case 'ServiceUnavailableException' | 'InternalServerException' | 'RuntimeClientError':
                        return "The service is temporarily unavailable. Please try again in a few minutes."
            case _ if 'throttl' in str(error).lower():
                return "I'm currently experiencing high load. Please wait a moment and try again."

        logger.error("Unexpected agent error: %s", error, exc_info=True)
        return "I encountered an unexpected error. Please try again or contact support if this continues."
