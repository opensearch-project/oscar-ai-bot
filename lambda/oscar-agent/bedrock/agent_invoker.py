#!/usr/bin/env python3
# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""
AgentCore invocation for the OSCAR agent.

Sends each query to the OSCAR AgentCore runtime (InvokeAgentRuntime) with the
caller's access tier and identity attributes, and returns the runtime's answer.
"""

import hashlib
import json
import logging
import time
import uuid
from typing import Any, Dict, Optional, Tuple

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError
from config import config
from oscar_shared.approval_guard import CONFIRMATION_MARKER

logger = logging.getLogger(__name__)

AGENTCORE_QUALIFIER = "LIVE"
MIN_SESSION_ID_LENGTH = 33  # AgentCore rejects shorter runtimeSessionId values
SLOW_RESPONSE_SECONDS = 60  # answers slower than this are logged for the latency alarm


class RuntimeNotReadyError(RuntimeError):
    """The AgentCore runtime isn't available yet, e.g. while a cutover deploy is creating it."""


class AgentRequestRejectedError(ValueError):
    """The runtime rejected the request (for example, the prompt was too long)."""


class BedrockAgentCore:
    """Invokes the OSCAR AgentCore runtime."""

    def __init__(self, region: Optional[str] = None) -> None:
        self.region = region or config.region
        self.runtime_arn = config.oscar_agentcore_runtime_arn
        # Wait as long as the bot waits for an answer, and never retry: a retried
        # request could run a write action (trigger a job, merge a PR) twice.
        self.client = boto3.client(
            'bedrock-agentcore',
            region_name=self.region,
            config=BotoConfig(
                connect_timeout=10,
                read_timeout=config.timeout_threshold,
                retries={'total_max_attempts': 1, 'mode': 'standard'},
            ),
        )
        logger.info(f"Initialized BedrockAgentCore - Runtime: {self.runtime_arn}, Region: {self.region}")

    @staticmethod
    def runtime_session_id(session_id: Optional[str]) -> str:
        """AgentCore needs a 33+ character session ID; keep existing IDs stable when shorter."""
        if not session_id:
            return f"session-{uuid.uuid4().hex}"
        if len(session_id) >= MIN_SESSION_ID_LENGTH:
            return session_id
        return f"session-{hashlib.sha256(session_id.encode('utf-8')).hexdigest()[:32]}"

    @staticmethod
    def create_payload(
        query: str,
        privilege: bool,
        session_attributes: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Build the runtime request: the query plus the caller's tier and identity attributes."""
        attrs = dict(session_attributes or {})
        # Set last so nothing in session_attributes can change the caller's tier.
        attrs['access_tier'] = "privileged" if privilege else "limited"
        return {'prompt': query, 'session_attributes': attrs}

    def invoke_agent(
        self,
        query: str,
        privilege: bool,
        session_id: Optional[str] = None,
        session_attributes: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, bool]:
        """
        Invoke the OSCAR AgentCore runtime.

        Returns:
            (response_text, session_id, needs_confirmation)

        Raises:
            RuntimeNotReadyError: the runtime isn't deployed yet
            AgentRequestRejectedError: the runtime rejected the request
            ClientError: any other AgentCore error
        """
        if not self.runtime_arn:
            raise RuntimeNotReadyError("AgentCore runtime ARN is not available yet")
        runtime_session_id = self.runtime_session_id(session_id)
        payload = self.create_payload(query, privilege, session_attributes)
        logger.info(f"Invoking AgentCore runtime: session={runtime_session_id}, "
                    f"tier={payload['session_attributes']['access_tier']}")
        logger.info(f"Query: {query[:config.log_query_preview_length]}...")
        start = time.monotonic()
        try:
            response = self.client.invoke_agent_runtime(
                agentRuntimeArn=self.runtime_arn,
                qualifier=AGENTCORE_QUALIFIER,
                runtimeSessionId=runtime_session_id,
                contentType='application/json',
                accept='application/json',
                payload=json.dumps(payload).encode('utf-8'),
            )
            body = json.loads(response['response'].read())
        except ClientError as e:
            error_code = e.response['Error']['Code']
            logger.error(f"AgentCore error ({error_code}): {e.response['Error']['Message']}")
            if error_code == 'ResourceNotFoundException':
                raise RuntimeNotReadyError(f"AgentCore runtime not found: {self.runtime_arn}") from e
            raise

        elapsed = time.monotonic() - start
        if elapsed > SLOW_RESPONSE_SECONDS:
            # Counted by the security monitoring stack's latency alarm.
            logger.warning(f"AGENTCORE_SLOW_RESPONSE: {elapsed:.1f}s for session {runtime_session_id}")
        if 'error' in body:
            raise AgentRequestRejectedError(str(body['error']))
        needs_confirmation = bool(body.get('needs_confirmation'))
        if needs_confirmation:
            logger.info("APPROVAL_TRACE: runtime reported %s", CONFIRMATION_MARKER)
        text = str(body.get('text', '')).strip()
        logger.info(f"Agent response received, length: {len(text)} characters")
        return text, response.get('runtimeSessionId') or runtime_session_id, needs_confirmation
