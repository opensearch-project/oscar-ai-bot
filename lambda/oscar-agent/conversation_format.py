# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Canonical formatting for speaker-labelled conversation turns.

The same format is used for the per-turn agent input and for stored context, so
the Bedrock session transcript and the fallback context agree on who said what.
User IDs come from authenticated Slack event metadata; they are sanitized here
because they become structural delimiters in the model's transcript.
"""

import re

_SAFE_USER_ID = re.compile(r'[^A-Za-z0-9_-]')
_USER_TURN = re.compile(r'^User(?: <[^>]+>)?:')


def speaker_label(user_id: str) -> str:
    """Return the transcript label for an authenticated user ID."""
    safe_id = _SAFE_USER_ID.sub('', str(user_id or ''))
    return f'User <{safe_id}>' if safe_id else 'User'


def format_user_turn(user_id: str, text: str) -> str:
    """Format one user turn for the agent transcript.

    Continuation lines are indented so a multi-line message cannot forge a new
    role turn at the start of a line.
    """
    return f'{speaker_label(user_id)}: {_indent_continuations(text)}'


def format_assistant_turn(text: str) -> str:
    """Format one assistant turn for the agent transcript."""
    return f'Assistant: {_indent_continuations(text)}'


def _indent_continuations(text: str) -> str:
    normalized = str(text).replace('\r\n', '\n').replace('\r', '\n')
    return normalized.replace('\n', '\n  ')


def is_user_turn(line: str) -> bool:
    """Whether a line starts a user turn (current or legacy format)."""
    return bool(_USER_TURN.match(line))


def is_assistant_turn(line: str) -> bool:
    """Whether a line starts an assistant turn."""
    return line.startswith('Assistant:')


def is_turn_start(line: str) -> bool:
    """Whether a line starts any conversation turn."""
    return is_user_turn(line) or is_assistant_turn(line)
