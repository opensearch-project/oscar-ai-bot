#!/usr/bin/env python3
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""
Query Processor Module for OSCAR Agent.

This module handles query routing, context management, and the multi-attempt
query strategy for the OSCAR agent system.
"""

import logging
import re
from datetime import date
from typing import Dict, Optional, Tuple

from bedrock.agent_invoker import BedrockAgentCore
from bedrock.error_handler import AgentErrorHandler
from config import config

logger = logging.getLogger(__name__)

# Pattern to detect CVE/security advisory content in conversation context
_CVE_PATTERN = re.compile(r'CVE-\d{4}-\d+|GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}')


class QueryProcessor:
    """Processes queries with intelligent routing and context management."""

    def __init__(self, bedrock_agent: BedrockAgentCore, error_handler: AgentErrorHandler) -> None:
        """
        Initialize the query processor.

        Args:
            bedrock_agent: The Bedrock agent core instance
            error_handler: The error handler instance
        """
        self.bedrock_agent = bedrock_agent
        self.error_handler = error_handler

        logger.info("Initialized QueryProcessor")

    def process_query(
        self,
        query: str,
        privilege: bool,
        session_id: Optional[str] = None,
        context_summary: Optional[str] = None,
        session_attributes: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, Optional[str], bool]:
        """
        Process a query with intelligent routing and context management.

        Sends the query (with the thread's context summary, if any) to the AgentCore
        runtime once.

        Access tier separation is handled entirely at the supervisor agent level:
        - Privileged users are routed to the privileged supervisor (full capabilities)
        - Limited users are routed to the limited supervisor (no security advisories)
        The runtime picks the supervisor from the access tier the invoker sends.

        Args:
            query: The user's query to the agent
            privilege: Whether the user has privileged access
            session_id: Optional session ID for maintaining conversation context
            context_summary: Optional summary of previous conversation context
            session_attributes: Out-of-band session attributes (identity provenance)

        Returns:
            A tuple containing (response_text, session_id, needs_confirmation)
        """
        query = f"[TODAY: {date.today().isoformat()}] {query}"
        logger.info(f"AGENT_QUERY: Starting query - query_len={len(query)}, session_id='{session_id}', context_len={len(context_summary) if context_summary else 0}")
        logger.info(f"AGENT_QUERY: Query preview: {query[:config.log_query_preview_length]}...")

        # Store original session ID for context preservation
        original_session_id = session_id

        # Strip security advisory data from thread context for limited users.
        # In shared threads, a privileged user's prior CVE responses would be
        # visible in the context — the LLM can't reliably ignore them via
        # instruction alone, so we remove them before sending to the agent.
        if not privilege and context_summary:
            context_summary = self._strip_advisory_content(context_summary)

        if context_summary and context_summary.strip():
            query_to_send = f"Previous conversation context:\n{context_summary}\n\nCurrent question: {query}"
        else:
            query_to_send = query

        # One attempt only. A retry could repeat a write action (trigger a job, merge a PR)
        # that already ran. AgentCore starts a fresh session by itself when the old one has
        # expired, so Classic's session-expired fallbacks aren't needed.
        try:
            response, new_session_id, needs_confirmation = self.bedrock_agent.invoke_agent(
                query_to_send, privilege, session_id, session_attributes,
            )
        except Exception as e:
            # AGENTCORE_INVOKE_FAILED is counted by the security monitoring stack's error alarm.
            logger.error(f"AGENTCORE_INVOKE_FAILED: {type(e).__name__}: {e}", exc_info=True)
            return self.error_handler.handle_agent_error(e, query), original_session_id, False

        logger.info(f"AGENT_QUERY: Query succeeded, session_id={new_session_id}, response_len={len(response)}")
        return response, new_session_id, needs_confirmation

    @staticmethod
    def _strip_advisory_content(context_summary: str) -> str:
        """Remove security advisory data from conversation context.

        In shared Slack threads, a privileged user may have previously received
        CVE details. When a limited user messages in the same thread, those
        details are part of the context string. The LLM cannot reliably ignore
        data in its context via instruction alone, so we strip assistant turns
        that contain CVE/GHSA identifiers before passing context to the agent.

        Args:
            context_summary: Conversation context with User:/Assistant: turns.

        Returns:
            Context with advisory-containing assistant turns removed.
        """
        if not context_summary:
            return context_summary

        lines = context_summary.split('\n')
        cleaned_lines = []
        i = 0

        while i < len(lines):
            line = lines[i]

            if line.startswith('Assistant:'):
                # Collect the full assistant turn (may span multiple lines)
                block = [line]
                i += 1
                while i < len(lines) and not lines[i].startswith(('User:', 'Assistant:')):
                    block.append(lines[i])
                    i += 1

                # Only keep the turn if it doesn't contain CVE/GHSA data
                full_turn = '\n'.join(block)
                if _CVE_PATTERN.search(full_turn):
                    logger.info(
                        "AGENT_QUERY: Stripped advisory content from thread context "
                        f"({len(full_turn)} chars)"
                    )
                else:
                    cleaned_lines.extend(block)
            else:
                cleaned_lines.append(line)
                i += 1

        return '\n'.join(cleaned_lines)
