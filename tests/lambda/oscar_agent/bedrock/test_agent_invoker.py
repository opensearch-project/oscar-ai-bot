# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests for BedrockAgentCore."""

from unittest.mock import Mock, patch

import pytest
from botocore.exceptions import ClientError


@pytest.fixture
def agent_core():
    """Create a BedrockAgentCore with mocked config and boto3 client."""
    with patch('bedrock.agent_invoker.config') as mock_config, \
         patch('bedrock.agent_invoker.boto3') as mock_boto3:
        mock_config.region = 'us-east-1'
        mock_config.oscar_privileged_bedrock_agent_id = 'priv-agent'
        mock_config.oscar_privileged_bedrock_agent_alias_id = 'priv-alias'
        mock_config.oscar_limited_bedrock_agent_id = 'ltd-agent'
        mock_config.oscar_limited_bedrock_agent_alias_id = 'ltd-alias'
        mock_config.agent_timeout = 90
        mock_config.agent_max_retries = 2
        mock_config.log_query_preview_length = 100

        mock_client = Mock()
        mock_boto3.client.return_value = mock_client

        from bedrock.agent_invoker import BedrockAgentCore
        core = BedrockAgentCore(region='us-east-1')
        core.client = mock_client
        yield core, mock_client


class TestCreateAgentRequest:

    def test_privileged_uses_privileged_ids(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True)
        assert req['agentId'] == 'priv-agent'
        assert req['agentAliasId'] == 'priv-alias'

    def test_limited_uses_limited_ids(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=False)
        assert req['agentId'] == 'ltd-agent'
        assert req['agentAliasId'] == 'ltd-alias'

    def test_session_id_passthrough(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True, session_id='my-session')
        assert req['sessionId'] == 'my-session'

    def test_session_id_generated_when_none(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True)
        assert req['sessionId'].startswith('session-')
        assert len(req['sessionId']) == len('session-') + 32  # uuid4 hex is 32 chars

    def test_generated_session_ids_are_unique(self, agent_core):
        core, _ = agent_core
        ids = {core.create_agent_request('hello', privilege=True)['sessionId'] for _ in range(100)}
        assert len(ids) == 100

    def test_enable_trace_always_true(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True)
        assert req['enableTrace'] is True

    def test_input_text_matches_query(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('what is opensearch?', privilege=True)
        assert req['inputText'] == 'what is opensearch?'


class TestSessionAttributeInjection:
    """Validates Property 4: Session attribute injection correctness.

    For any invocation of create_agent_request(query, privilege, session_id):
    - If privilege is True, the request SHALL contain access_tier == "privileged"
    - If privilege is False, the request SHALL contain access_tier == "limited"

    _Requirements: 5.1, 5.2_
    """

    def test_privilege_true_sets_access_tier_privileged(self, agent_core):
        """privilege=True produces access_tier: 'privileged' in sessionState."""
        core, _ = agent_core
        req = core.create_agent_request('show CVEs', privilege=True)
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'privileged'

    def test_privilege_false_sets_access_tier_limited(self, agent_core):
        """privilege=False produces access_tier: 'limited' in sessionState."""
        core, _ = agent_core
        req = core.create_agent_request('show CVEs', privilege=False)
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'limited'

    def test_session_state_structure_present(self, agent_core):
        """Request always contains sessionState.sessionAttributes dict."""
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True)
        assert 'sessionState' in req
        assert 'sessionAttributes' in req['sessionState']
        assert isinstance(req['sessionState']['sessionAttributes'], dict)

    def test_privileged_preserves_other_request_fields(self, agent_core):
        """Session attribute injection does not break other request fields."""
        core, _ = agent_core
        req = core.create_agent_request('test query', privilege=True, session_id='sess-123')
        assert req['agentId'] == 'priv-agent'
        assert req['agentAliasId'] == 'priv-alias'
        assert req['inputText'] == 'test query'
        assert req['sessionId'] == 'sess-123'
        assert req['enableTrace'] is True
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'privileged'

    def test_limited_preserves_other_request_fields(self, agent_core):
        """Session attribute injection does not break other request fields."""
        core, _ = agent_core
        req = core.create_agent_request('test query', privilege=False, session_id='sess-456')
        assert req['agentId'] == 'ltd-agent'
        assert req['agentAliasId'] == 'ltd-alias'
        assert req['inputText'] == 'test query'
        assert req['sessionId'] == 'sess-456'
        assert req['enableTrace'] is True
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'limited'

    def test_access_tier_is_only_session_attribute(self, agent_core):
        """Only access_tier is set in sessionAttributes (no extra keys)."""
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True)
        assert req['sessionState']['sessionAttributes'] == {'access_tier': 'privileged'}

        req = core.create_agent_request('hello', privilege=False)
        assert req['sessionState']['sessionAttributes'] == {'access_tier': 'limited'}


class TestGlobalAccessTier:
    """access_tier follows is_global_admin when present, not the routing privilege."""

    def test_session_attributes_are_passed_through(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True, session_attributes={
            'is_global_admin': 'true', 'authorized_agents': 'jenkins', 'requester_user_id': 'U1',
        })
        attrs = req['sessionState']['sessionAttributes']
        assert attrs['authorized_agents'] == 'jenkins'
        assert attrs['requester_user_id'] == 'U1'

    def test_global_admin_is_privileged(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True, session_attributes={'is_global_admin': 'true'})
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'privileged'

    def test_agent_level_user_is_globally_limited(self, agent_core):
        """A jenkins-only user is routed to the privileged supervisor but is not
        globally privileged, so agents that read access_tier treat them as limited."""
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True, session_attributes={
            'is_global_admin': 'false', 'authorized_agents': 'jenkins',
        })
        assert req['agentId'] == 'priv-agent'
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'limited'

    def test_falls_back_to_routing_privilege_without_global_flag(self, agent_core):
        core, _ = agent_core
        req = core.create_agent_request('hello', privilege=True, session_attributes={'requester_user_id': 'U1'})
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'privileged'

        req = core.create_agent_request('hello', privilege=False, session_attributes={'requester_user_id': 'U1'})
        assert req['sessionState']['sessionAttributes']['access_tier'] == 'limited'


class TestInvokeAgent:

    def test_returns_assembled_text(self, agent_core):
        core, mock_client = agent_core
        mock_client.invoke_agent.return_value = {
            'completion': [
                {'chunk': {'bytes': b'Hello '}},
                {'chunk': {'bytes': b'world'}},
            ],
            'sessionId': 'sess-1',
        }
        text, session_id, saw_trace_confirmation = core.invoke_agent('hi', privilege=True)
        assert text == 'Hello world'
        assert session_id == 'sess-1'
        assert saw_trace_confirmation is False

    def test_session_id_from_top_level(self, agent_core):
        """Top-level sessionId takes precedence."""
        core, mock_client = agent_core
        mock_client.invoke_agent.return_value = {
            'completion': [{'chunk': {'bytes': b'response'}}],
            'sessionId': 'top-level-sess',
        }
        _, session_id, _ = core.invoke_agent('hi', privilege=True)
        assert session_id == 'top-level-sess'

    def test_session_id_from_request_when_not_in_response(self, agent_core):
        """Falls back to request session_id when response has none."""
        core, mock_client = agent_core
        mock_client.invoke_agent.return_value = {
            'completion': [{'chunk': {'bytes': b'response'}}],
        }
        _, session_id, _ = core.invoke_agent('hi', privilege=True, session_id='req-sess')
        assert session_id == 'req-sess'

    def test_client_error_reraised(self, agent_core):
        core, mock_client = agent_core
        mock_client.invoke_agent.side_effect = ClientError(
            {'Error': {'Code': 'ThrottlingException', 'Message': 'Rate exceeded'}},
            'InvokeAgent',
        )
        with pytest.raises(ClientError):
            core.invoke_agent('hi', privilege=True)

    def test_generic_exception_reraised(self, agent_core):
        core, mock_client = agent_core
        mock_client.invoke_agent.side_effect = RuntimeError('unexpected')
        with pytest.raises(RuntimeError):
            core.invoke_agent('hi', privilege=True)

    def test_empty_completion_returns_empty_string(self, agent_core):
        core, mock_client = agent_core
        mock_client.invoke_agent.return_value = {
            'completion': [],
            'sessionId': 'sess',
        }
        text, _, _ = core.invoke_agent('hi', privilege=True, session_id='sess')
        assert text == ''

    def test_approval_rejection_detected_from_action_group_trace(self, agent_core):
        """[CONFIRMATION_REQUIRED] in actionGroupInvocationOutput trace sets saw_confirmation_in_trace."""
        core, mock_client = agent_core
        mock_client.invoke_agent.return_value = {
            'completion': [
                {'trace': {'trace': {'orchestrationTrace': {'observation': {
                    'actionGroupInvocationOutput': {
                        'text': 'SECURITY ERROR: Self-approval is not permitted. [CONFIRMATION_REQUIRED]'
                    }
                }}}}},
                {'chunk': {'bytes': b'You cannot approve your own request.'}},
            ],
            'sessionId': 'sess-1',
        }
        text, session_id, saw_trace_confirmation = core.invoke_agent('yes', privilege=True)
        assert saw_trace_confirmation is True
        assert text == 'You cannot approve your own request.'

    def test_approval_rejection_not_detected_without_marker_in_trace(self, agent_core):
        """Normal tool result without [CONFIRMATION_REQUIRED] does not set the flag."""
        core, mock_client = agent_core
        mock_client.invoke_agent.return_value = {
            'completion': [
                {'trace': {'trace': {'orchestrationTrace': {'observation': {
                    'actionGroupInvocationOutput': {
                        'text': 'SUCCESS! Message sent to #general'
                    }
                }}}}},
                {'chunk': {'bytes': b'Message sent.'}},
            ],
            'sessionId': 'sess-1',
        }
        _, _, saw_trace_confirmation = core.invoke_agent('send it', privilege=True)
        assert saw_trace_confirmation is False
