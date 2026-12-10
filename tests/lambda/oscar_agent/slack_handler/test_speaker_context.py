# SPDX-License-Identifier: Apache-2.0
"""Tests for speaker-labelled agent input and session reuse."""

from unittest.mock import Mock

from slack_handler.message_processor import MessageProcessor


def _make_processor(**overrides):
    defaults = dict(
        storage=Mock(),
        oscar_agent=Mock(),
        reaction_manager=Mock(),
        timeout_handler=Mock(),
    )
    defaults.update(overrides)
    return MessageProcessor(**defaults)


def _setup(user_id='U1', stored_context=None):
    storage = Mock()
    storage.get_context.return_value = stored_context
    storage.get_context_for_query.return_value = ''
    timeout_handler = Mock()
    timeout_handler.query_agent_with_timeout.return_value = ('ok', 's2', False)
    mp = _make_processor(
        storage=storage,
        reaction_manager=Mock(),
        timeout_handler=timeout_handler,
    )
    mp._has_identity_mapping = Mock(return_value=True)
    mp._get_identity_record = Mock(return_value={
        "github_handle": "gh-user", "is_org_maintainer": False,
    })
    mp.process_message('C', 't', user_id, '<@BOT> hello', Mock(), message_ts='m')
    return storage, timeout_handler


class TestSpeakerContext:

    def test_agent_input_includes_authenticated_speaker(self):
        _, timeout_handler = _setup(user_id='U1')
        args = timeout_handler.query_agent_with_timeout.call_args[0]
        assert args[1] == 'User <U1>: hello'

    def test_raw_query_is_stored_separately(self):
        storage, _ = _setup(user_id='U1')
        call = storage.update_context.call_args
        assert call[0][1] == 'hello'
        assert call.kwargs['user_id'] == 'U1'

    def test_session_reused_for_same_privilege_tier(self):
        _, timeout_handler = _setup(
            user_id='U_ADMIN',
            stored_context={'session_id': 'sess1', 'session_privilege': True},
        )
        args = timeout_handler.query_agent_with_timeout.call_args[0]
        assert args[3] == 'sess1'

    def test_session_not_reused_for_different_privilege_tier(self):
        _, timeout_handler = _setup(
            user_id='U_NOBODY',
            stored_context={'session_id': 'sess1', 'session_privilege': True},
        )
        args = timeout_handler.query_agent_with_timeout.call_args[0]
        assert args[3] is None

    def test_legacy_session_without_tier_is_not_reused(self):
        _, timeout_handler = _setup(
            user_id='U_ADMIN',
            stored_context={'session_id': 'sess1'},
        )
        args = timeout_handler.query_agent_with_timeout.call_args[0]
        assert args[3] is None
