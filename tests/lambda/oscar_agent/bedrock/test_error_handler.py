"""Tests for AgentErrorHandler's user-facing messages."""

import pytest
from bedrock.agent_invoker import (AgentRequestRejectedError,
                                   RuntimeNotReadyError)
from bedrock.error_handler import (TIMEOUT_MESSAGE, UPGRADING_MESSAGE,
                                   AgentErrorHandler)
from botocore.exceptions import ClientError, ReadTimeoutError


def _client_error(code):
    return ClientError({'Error': {'Code': code, 'Message': 'x'}}, 'InvokeAgentRuntime')


@pytest.mark.parametrize("error, expected", [
    (RuntimeNotReadyError('not yet'), UPGRADING_MESSAGE),
    (ReadTimeoutError(endpoint_url='https://x'), TIMEOUT_MESSAGE),
    (AgentRequestRejectedError('too long'), "shortening"),
    (_client_error('ThrottlingException'), "high load"),
    (_client_error('AccessDeniedException'), "permission"),
    (_client_error('ServiceUnavailableException'), "temporarily unavailable"),
    (Exception('boom'), "unexpected error"),
])
def test_messages(error, expected):
    assert expected in AgentErrorHandler.handle_agent_error(error, 'q')


def test_timeout_warns_that_an_action_may_have_run():
    assert "check whether it ran" in TIMEOUT_MESSAGE
