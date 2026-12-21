"""Tests for QueryProcessor: one attempt per query, context passthrough, error messages."""

from unittest.mock import Mock

import pytest
from bedrock.query_processor import QueryProcessor


@pytest.fixture
def qp():
    agent = Mock()
    eh = Mock()
    return QueryProcessor(agent, eh), agent, eh


class TestProcessQuery:

    def test_success_returns_confirmation_flag_and_session(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', True)
        assert proc.process_query('q', True, session_id='s') == ('r', 's1', True)

    def test_context_is_sent_with_the_session(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', False)
        proc.process_query('q', True, session_id='s', context_summary='User: hi')
        sent_query, privilege, session_id, _ = agent.invoke_agent.call_args.args
        assert 'Previous conversation context:\nUser: hi' in sent_query
        assert (privilege, session_id) == (True, 's')

    def test_no_context_sends_plain_query(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', False)
        proc.process_query('q', False)
        assert 'Previous conversation context' not in agent.invoke_agent.call_args.args[0]

    def test_failure_is_never_retried(self, qp):
        """A retry could run a write action twice."""
        proc, agent, eh = qp
        agent.invoke_agent.side_effect = Exception('timeout')
        eh.handle_agent_error.return_value = 'friendly error'
        assert proc.process_query('q', True, session_id='s', context_summary='c') == ('friendly error', 's', False)
        assert agent.invoke_agent.call_count == 1

    def test_failure_is_logged_for_the_error_alarm(self, qp, caplog):
        proc, agent, eh = qp
        agent.invoke_agent.side_effect = TimeoutError('read timed out')
        eh.handle_agent_error.return_value = 'friendly error'
        proc.process_query('q', True)
        assert 'AGENTCORE_INVOKE_FAILED: TimeoutError: read timed out' in caplog.text
