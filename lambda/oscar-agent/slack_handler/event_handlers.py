#!/usr/bin/env python3
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""
Event handlers for Slack Handler.
"""

import logging
from typing import Any, Callable, Dict

from config import config

logger = logging.getLogger(__name__)


class EventHandlers:
    """Handles different types of Slack events."""

    def __init__(self, message_processor) -> None:
        """Initialize with message processor.

        Args:
            message_processor: MessageProcessor instance
        """
        self.message_processor = message_processor

    def handle_app_mention(self, event: Dict[str, Any], say: Callable) -> None:
        """Handle app_mention events.

        Args:
            event: Slack event data
            say: Function to send a message to the channel
        """
        # Extract message details
        channel = event.get("channel")
        if channel not in config.channel_allow_list:
            logger.info(f"Channel {channel} not in allow list, ignoring event")
            return
        thread_ts = event.get("thread_ts") or event.get("ts")
        user_id = event.get("user")
        text = event.get("text")
        event_ts = event.get("ts")  # Use ts for the specific message, not thread_ts

        if not user_id:
            logger.info("Ignoring app_mention with no user (ts=%s)", event_ts)
            return

        logger.info(f"Processing app_mention event: channel={channel}, ts={event_ts}, thread_ts={thread_ts}")

        # Process the message
        self.message_processor.process_message(channel, thread_ts, user_id, text, say, message_ts=event_ts)

    def handle_message(self, message: Dict[str, Any], say: Callable) -> None:
        """Handle direct message events.

        Args:
            message: Slack message data
            say: Function to send a message to the channel
        """
        # Only process DM messages
        channel_type = message.get("channel_type")
        if channel_type != "im":
            return

        # Extract message details
        channel = message.get("channel")
        thread_ts = message.get("thread_ts") or message.get("ts")
        user_id = message.get("user")
        text = message.get("text")
        event_ts = message.get("ts")  # Use ts for the specific message

        # DM access is restricted to global admins (keyed by the user's linked
        # GitHub handle; agent-level users cannot DM) OR to Slack users on the
        # explicit dm_authorized_users allowlist. Start a fresh identity cache so
        # the check never reads a record cached by a previous message, then
        # reuse it in process_message to avoid a second identity query.
        self.message_processor.reset_identity_cache()
        if not self.message_processor.is_global_admin(user_id) and user_id not in config.dm_authorized_users:
            logger.warning(f"UNAUTHORIZED_DM_ATTEMPT: user={user_id}")
            return

        logger.info(f"Processing DM message event: channel={channel}, ts={event_ts}, thread_ts={thread_ts}")

        # Process the message
        self.message_processor.process_message(channel, thread_ts, user_id, text, say, message_ts=event_ts,
                                               reset_identity_cache=False)
