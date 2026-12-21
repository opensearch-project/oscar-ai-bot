# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests for BedrockAgentCore (AgentCore runtime invocation)."""

import io
import json
from unittest.mock import Mock, patch

import pytest
from botocore.exceptions import ClientError

RUNTIME_ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/oscar_dev-abc123"


def _reply(body, session_id="session-" + "a" * 32):
    return {"response": io.BytesIO(json.dumps(body).encode()), "runtimeSessionId": session_id}


@pytest.fixture
def make_core():
    """Build a BedrockAgentCore with mocked config and boto3; returns (core, client, boto3_mock)."""
    with patch('bedrock.agent_invoker.config') as mock_config, \
         patch('bedrock.agent_invoker.boto3') as mock_boto3:
        mock_config.region = 'us-east-1'
        mock_config.timeout_threshold = 180
        mock_config.log_query_preview_length = 100

        def _make(runtime_arn=RUNTIME_ARN):
            mock_config.oscar_agentcore_runtime_arn = runtime_arn
            client = Mock()
            mock_boto3.client.return_value = client
            from bedrock.agent_invoker import BedrockAgentCore
            return BedrockAgentCore(region='us-east-1'), client, mock_boto3
        yield _make


class TestClientSettings:

    def test_waits_as_long_as_the_bot_and_never_retries(self, make_core):
        _, _, mock_boto3 = make_core()
        args, kwargs = mock_boto3.client.call_args
        assert args == ('bedrock-agentcore',)
        boto_config = kwargs['config']
        assert boto_config.read_timeout == 180
        assert boto_config.retries == {'total_max_attempts': 1, 'mode': 'standard'}


class TestPayload:

    def test_tier_and_identity_are_sent(self, make_core):
        core, _, _ = make_core()
        payload = core.create_payload('q', True, {'requester_user_id': 'U1'})
        assert payload == {'prompt': 'q', 'session_attributes': {'requester_user_id': 'U1',
                                                                 'access_tier': 'privileged'}}
        assert core.create_payload('q', False)['session_attributes'] == {'access_tier': 'limited'}

    def test_session_attributes_cannot_override_the_tier(self, make_core):
        core, _, _ = make_core()
        payload = core.create_payload('q', False, {'access_tier': 'privileged'})
        assert payload['session_attributes']['access_tier'] == 'limited'


class TestSessionId:

    def test_long_ids_are_kept(self, make_core):
        core, _, _ = make_core()
        sid = "session-" + "b" * 32
        assert core.runtime_session_id(sid) == sid

    def test_short_ids_are_lengthened_stably(self, make_core):
        core, _, _ = make_core()
        first, second = core.runtime_session_id("short"), core.runtime_session_id("short")
        assert first == second and len(first) >= 33

    def test_missing_ids_get_a_new_unique_one(self, make_core):
        core, _, _ = make_core()
        a, b = core.runtime_session_id(None), core.runtime_session_id(None)
        assert a != b and len(a) >= 33


class TestInvokeAgent:

    def test_round_trip(self, make_core):
        core, client, _ = make_core()
        client.invoke_agent_runtime.return_value = _reply({'text': ' hi ', 'needs_confirmation': False})
        text, session_id, needs_confirmation = core.invoke_agent('q', True, "session-" + "c" * 32, {'u': '1'})
        assert (text, needs_confirmation) == ('hi', False)
        assert session_id == "session-" + "a" * 32
        call = client.invoke_agent_runtime.call_args.kwargs
        assert call['agentRuntimeArn'] == RUNTIME_ARN
        assert call['qualifier'] == 'LIVE'
        assert call['runtimeSessionId'] == "session-" + "c" * 32
        assert json.loads(call['payload'])['session_attributes'] == {'u': '1', 'access_tier': 'privileged'}

    def test_confirmation_flag_is_returned(self, make_core):
        core, client, _ = make_core()
        client.invoke_agent_runtime.return_value = _reply({'text': 'ok', 'needs_confirmation': True})
        assert core.invoke_agent('q', True)[2] is True

    def test_missing_runtime_arn_means_not_ready(self, make_core):
        from bedrock.agent_invoker import RuntimeNotReadyError
        core, client, _ = make_core(runtime_arn=None)
        with pytest.raises(RuntimeNotReadyError):
            core.invoke_agent('q', True)
        client.invoke_agent_runtime.assert_not_called()

    def test_runtime_not_found_means_not_ready(self, make_core):
        from bedrock.agent_invoker import RuntimeNotReadyError
        core, client, _ = make_core()
        client.invoke_agent_runtime.side_effect = ClientError(
            {'Error': {'Code': 'ResourceNotFoundException', 'Message': 'no runtime'}}, 'InvokeAgentRuntime')
        with pytest.raises(RuntimeNotReadyError):
            core.invoke_agent('q', True)

    def test_other_client_errors_are_reraised(self, make_core):
        core, client, _ = make_core()
        client.invoke_agent_runtime.side_effect = ClientError(
            {'Error': {'Code': 'ThrottlingException', 'Message': 'slow down'}}, 'InvokeAgentRuntime')
        with pytest.raises(ClientError):
            core.invoke_agent('q', True)

    def test_runtime_rejection_is_raised(self, make_core):
        from bedrock.agent_invoker import AgentRequestRejectedError
        core, client, _ = make_core()
        client.invoke_agent_runtime.return_value = _reply({'error': 'prompt must be a non-empty string'})
        with pytest.raises(AgentRequestRejectedError, match='non-empty'):
            core.invoke_agent('q', True)

    def test_slow_answers_are_logged_for_the_latency_alarm(self, make_core, caplog):
        core, client, _ = make_core()
        client.invoke_agent_runtime.return_value = _reply({'text': 'ok'})
        with patch('bedrock.agent_invoker.time.monotonic', side_effect=[0.0, 75.0]):
            core.invoke_agent('q', True)
        assert 'AGENTCORE_SLOW_RESPONSE: 75.0s' in caplog.text

    def test_fast_answers_are_not_logged_as_slow(self, make_core, caplog):
        core, client, _ = make_core()
        client.invoke_agent_runtime.return_value = _reply({'text': 'ok'})
        with patch('bedrock.agent_invoker.time.monotonic', side_effect=[0.0, 5.0]):
            core.invoke_agent('q', True)
        assert 'AGENTCORE_SLOW_RESPONSE' not in caplog.text
