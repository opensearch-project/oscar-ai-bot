"""Tests for QueryProcessor context/session handling and trace passthrough."""

from unittest.mock import Mock

import pytest
from bedrock.query_processor import QueryProcessor


@pytest.fixture
def qp():
    agent = Mock()
    eh = Mock()
    return QueryProcessor(agent, eh), agent, eh


class TestProcessQuery:

    def test_session_with_context_does_not_resend_context(self, qp):
        """A live session already holds history; prepending it duplicates turns."""
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', True)
        _, _, saw = proc.process_query('q', True, session_id='s', context_summary='c')
        assert saw is True
        args = agent.invoke_agent.call_args[0]
        assert 'Previous conversation context' not in args[0]
        assert args[1:] == (True, 's', None)

    def test_session_without_context(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', False)
        _, _, saw = proc.process_query('q', True, session_id='s', context_summary='')
        assert saw is False
        args = agent.invoke_agent.call_args[0]
        assert 'Previous conversation context' not in args[0]

    def test_fallback_to_context_on_session_failure(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.side_effect = [Exception(), ('r', 's2', True)]
        _, _, saw = proc.process_query('q', True, session_id='s', context_summary='c')
        assert saw is True
        first, second = [call[0] for call in agent.invoke_agent.call_args_list]
        assert 'Previous conversation context' not in first[0]
        assert 'Previous conversation context:\nc' in second[0]
        assert second[2] is None

    def test_fallback_to_plain_on_all_prior_failures(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.side_effect = [Exception(), Exception(), ('r', 's3', False)]
        _, _, saw = proc.process_query('q', True, session_id='s', context_summary='c')
        assert saw is False
        assert agent.invoke_agent.call_count == 3

    def test_all_fail_returns_false(self, qp):
        proc, agent, eh = qp
        agent.invoke_agent.side_effect = Exception()
        eh.handle_agent_error.return_value = 'err'
        _, _, saw = proc.process_query('q', True, session_id='s', context_summary='c')
        assert saw is False

    def test_no_session_no_context(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', True)
        _, _, saw = proc.process_query('q', True)
        assert saw is True
        args = agent.invoke_agent.call_args[0]
        assert 'Previous conversation context' not in args[0]
        assert args[2] is None

    def test_no_session_with_context(self, qp):
        proc, agent, _ = qp
        agent.invoke_agent.return_value = ('r', 's1', False)
        _, _, saw = proc.process_query('q', True, context_summary='c')
        assert saw is False
        args = agent.invoke_agent.call_args[0]
        assert 'Previous conversation context:\nc' in args[0]
        assert args[2] is None


class TestStripAdvisoryContent:

    def test_strips_advisory_assistant_turn_with_labeled_users(self):
        context = (
            '\nUser <U1>: show vulnerabilities'
            '\nAssistant: Here is CVE-2026-1234 detail'
            '\nUser <U2>: what next?'
            '\nAssistant: Safe answer.'
        )
        result = QueryProcessor._strip_advisory_content(context)
        assert 'CVE-2026-1234' not in result
        assert 'User <U2>: what next?' in result
        assert 'Assistant: Safe answer.' in result

    def test_strips_advisory_assistant_turn_with_legacy_users(self):
        context = (
            '\nUser: show vulnerabilities'
            '\nAssistant: Here is CVE-2026-1234 detail'
            '\nUser: what next?'
            '\nAssistant: Safe answer.'
        )
        result = QueryProcessor._strip_advisory_content(context)
        assert 'CVE-2026-1234' not in result
        assert 'User: what next?' in result
        assert 'Assistant: Safe answer.' in result

    def test_user_turn_is_not_swallowed_by_previous_assistant_block(self):
        context = (
            '\nAssistant: line one'
            '\nline two'
            '\nUser <U2>: next question'
            '\nAssistant: answer'
        )
        result = QueryProcessor._strip_advisory_content(context)
        assert 'line two' in result
        assert 'User <U2>: next question' in result
        assert 'Assistant: answer' in result
