# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""
OSCAR on Bedrock AgentCore Runtime.

Replaces the Classic supervisor/collaborator agents with Strands agents:
a supervisor per access tier (privileged / limited) that calls each specialist
(Jenkins, metrics, GitHub, SecurityAdvisories) as a tool. Prompts and tools come
from agentcore/specs/*.json, exported from the same code the Classic stack uses.

Request payload (sent by the Slack bot's agent_invoker):
    {"prompt": "<user query>", "session_attributes": {"access_tier": "...", ...}}
Response:
    {"text": "<answer>", "needs_confirmation": <bool>}
"""

import json
import logging
import os
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from agentcore.tools import (ToolFunction, load_specs, make_action_tool,
                             make_kb_tool)

logger = logging.getLogger(__name__)

TIERS = ("privileged", "limited")
DEFAULT_TIER = "limited"  # unknown or missing tier gets the least access
MAX_PROMPT_CHARS = 20_000
MAX_CACHED_SESSIONS = 100
DEFAULT_MAX_TOKENS = 8192  # room for the model's thinking plus the answer
SPECIALIST_GUARDRAIL = {"github"}  # Classic attached the guardrail only to this specialist

# Tool Lambdas run for up to 180 s. Wait longer than that, and never retry:
# a retried call could run a write action (trigger a job, merge a PR) twice.
LAMBDA_CONNECT_TIMEOUT_SECONDS = 10
LAMBDA_READ_TIMEOUT_SECONDS = 200

GUARDRAIL_STOP_REASON = "guardrail_intervened"

SessionKey = Tuple[str, str]
AgentFactory = Callable[..., Any]
ModelFactory = Callable[[str, bool], Any]


def guardrail_intervened(result: Any, agent_name: str, session_id: str) -> bool:
    """Log a guardrail block in the format the guardrail alarm searches for."""
    if getattr(result, "stop_reason", None) != GUARDRAIL_STOP_REASON:
        return False
    logger.warning("GUARDRAIL_INTERVENED: agent=%s session=%s", agent_name, session_id)
    return True


class OscarRuntime:
    """Builds and runs the OSCAR supervisors and specialists for each request."""

    def __init__(
        self,
        specs_dir: Path,
        lambda_arns: Dict[str, str],
        knowledge_base_id: str,
        lambda_client: Any,
        agent_runtime_client: Any,
        model_factory: ModelFactory,
        agent_factory: AgentFactory,
        tool_factory: Callable[[Dict[str, Any], ToolFunction], Any],
    ) -> None:
        self.specialists, self.supervisors = load_specs(specs_dir)
        self.lambda_arns = lambda_arns
        self.knowledge_base_id = knowledge_base_id
        self.lambda_client = lambda_client
        self.agent_runtime_client = agent_runtime_client
        self.model_factory = model_factory
        self.agent_factory = agent_factory
        self.tool_factory = tool_factory
        self._sessions: "OrderedDict[SessionKey, Tuple[Any, threading.Lock]]" = OrderedDict()
        self._sessions_lock = threading.Lock()

    # ------------------------------------------------------------------ tools
    def _action_tools(self, action_groups: List[Dict[str, Any]], function_arn: str) -> List[Any]:
        return [
            self.tool_factory(*make_action_tool(self.lambda_client, function_arn, group["name"], fn))
            for group in action_groups
            for fn in group["functions"]
        ]

    def _kb_tool(self) -> Any:
        return self.tool_factory(*make_kb_tool(self.agent_runtime_client, self.knowledge_base_id))

    def _specialist_tool(self, spec: Dict[str, Any]) -> Any:
        """Wrap one specialist agent as a tool the supervisor can call."""
        name = spec["collaborator_name"]
        tool_spec = {
            "name": name,
            "description": spec["collaborator_instruction"],
            "inputSchema": {"json": {
                "type": "object",
                "properties": {"request": {
                    "type": "string",
                    "description": "The task for this specialist, including any details from the conversation it needs.",
                }},
                "required": ["request"],
            }},
        }

        def tool_function(tool_use: Dict[str, Any], **invocation_state: Any) -> Dict[str, Any]:
            request = str(tool_use.get("input", {}).get("request", "")).strip()
            if not request:
                return {"toolUseId": tool_use["toolUseId"], "status": "error",
                        "content": [{"text": "A non-empty request is required."}]}
            session_id = invocation_state.get("oscar_session_id", "")
            # A fresh dict: Strands writes invocation_state["agent"], which must not
            # overwrite the supervisor's entry.
            child_state = {
                "session_attributes": invocation_state.get("session_attributes", {}),
                "oscar_ctx": invocation_state.get("oscar_ctx", {}),
                "oscar_session_id": session_id,
            }
            try:
                answer = self._build_specialist(spec)(request, invocation_state=child_state)
            except Exception as exc:  # report to the supervisor instead of failing the request
                logger.exception("SPECIALIST_FAILED: %s", name)  # counted by the runtime error alarm
                return {"toolUseId": tool_use["toolUseId"], "status": "error",
                        "content": [{"text": f"{name} failed: {exc}"}]}
            guardrail_intervened(answer, spec["name"], session_id)
            return {"toolUseId": tool_use["toolUseId"], "status": "success",
                    "content": [{"text": str(answer).strip()}]}

        tool_function.__name__ = name
        return self.tool_factory(tool_spec, tool_function)

    # ----------------------------------------------------------------- agents
    def _build_specialist(self, spec: Dict[str, Any]) -> Any:
        """A new specialist per call: it sees only the supervisor's request, as in Classic."""
        tools = self._action_tools(spec["action_groups"], self.lambda_arns[spec["name"]])
        if spec["uses_knowledge_base"]:
            tools.append(self._kb_tool())
        model = self.model_factory(spec["model_id"], spec["name"] in SPECIALIST_GUARDRAIL)
        return self.agent_factory(model=model, system_prompt=spec["instruction"], tools=tools)

    def _build_supervisor(self, tier: str) -> Any:
        supervisor = self.supervisors[tier]
        tools = [
            self._specialist_tool(spec)
            for spec in self.specialists
            if spec["access_level"] in (tier, "both")
        ]
        tools.append(self._kb_tool())
        if supervisor["action_groups"]:
            tools += self._action_tools(supervisor["action_groups"], self.lambda_arns["communication"])
        model = self.model_factory(supervisor["model_id"], True)
        return self.agent_factory(model=model, system_prompt=supervisor["instruction"], tools=tools)

    # --------------------------------------------------------------- sessions
    def _supervisor_for(self, key: SessionKey) -> Tuple[Any, threading.Lock]:
        """One supervisor per (session, tier), so a session never mixes tiers' history."""
        with self._sessions_lock:
            if key in self._sessions:
                self._sessions.move_to_end(key)
                return self._sessions[key]
            entry = (self._build_supervisor(key[1]), threading.Lock())
            self._sessions[key] = entry
            while len(self._sessions) > MAX_CACHED_SESSIONS:
                self._sessions.popitem(last=False)
            return entry

    def _forget(self, key: SessionKey) -> None:
        """Drop a conversation so the next message in it starts fresh."""
        with self._sessions_lock:
            self._sessions.pop(key, None)

    # ---------------------------------------------------------------- request
    def handle(self, payload: Dict[str, Any], session_id: Optional[str]) -> Dict[str, Any]:
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return {"error": "prompt must be a non-empty string"}
        if len(prompt) > MAX_PROMPT_CHARS:
            return {"error": f"prompt exceeds {MAX_PROMPT_CHARS} characters"}
        raw_attrs = payload.get("session_attributes") or {}
        if not isinstance(raw_attrs, dict):
            return {"error": "session_attributes must be an object"}
        session_attributes = {str(k): str(v) for k, v in raw_attrs.items()}
        tier = session_attributes.get("access_tier")
        if tier not in TIERS:
            tier = DEFAULT_TIER
            session_attributes["access_tier"] = tier

        session_id = session_id or f"session-{uuid.uuid4().hex}"
        key = (session_id, tier)
        supervisor, lock = self._supervisor_for(key)
        oscar_ctx = {"needs_confirmation": False}
        with lock:  # one request at a time per conversation
            try:
                result = supervisor(prompt, invocation_state={
                    "session_attributes": session_attributes,
                    "oscar_ctx": oscar_ctx,
                    "oscar_session_id": session_id,
                })
            except Exception:
                # A failed turn can leave half-finished history behind.
                self._forget(key)
                raise
        if guardrail_intervened(result, f"{tier}-supervisor", session_id):
            # The blocked message would stay in history and block every later turn.
            self._forget(key)
        return {"text": str(result).strip(), "needs_confirmation": oscar_ctx["needs_confirmation"]}


# ---------------------------------------------------------------------- wiring
def runtime_from_env() -> OscarRuntime:
    """Build the runtime from environment variables set by the AgentCore CDK stack."""
    import boto3
    from botocore.config import Config
    from strands import Agent
    from strands.agent.conversation_manager import NullConversationManager
    from strands.models.bedrock import BedrockModel
    from strands.tools.tools import PythonAgentTool
    from strands.types.tools import ToolFunc, ToolSpec

    region = os.environ.get("OSCAR_REGION") or os.environ["AWS_REGION"]
    max_tokens = int(os.environ.get("OSCAR_MAX_TOKENS", DEFAULT_MAX_TOKENS))
    # Required: never run without the guardrail Classic had.
    guardrail_id = os.environ["GUARDRAIL_ID"]
    guardrail_version = os.environ["GUARDRAIL_VERSION"]

    lambda_config = Config(
        connect_timeout=LAMBDA_CONNECT_TIMEOUT_SECONDS,
        read_timeout=LAMBDA_READ_TIMEOUT_SECONDS,
        retries={"total_max_attempts": 1, "mode": "standard"},
    )

    def model_factory(model_id: str, with_guardrail: bool) -> Any:
        config: Dict[str, Any] = {"model_id": model_id, "max_tokens": max_tokens}
        if with_guardrail:
            # Don't rewrite history on a block; handle() drops the conversation instead.
            config.update(guardrail_id=guardrail_id, guardrail_version=guardrail_version,
                          guardrail_redact_input=False)
        return BedrockModel(region_name=region, **config)

    def agent_factory(**kwargs: Any) -> Any:
        # Append-only history: Strands' default manager trims old messages, and
        # newer Claude models reject edited conversation history.
        return Agent(callback_handler=None, conversation_manager=NullConversationManager(), **kwargs)

    return OscarRuntime(
        specs_dir=Path(os.environ.get("OSCAR_SPECS_DIR", Path(__file__).parent / "specs")),
        lambda_arns=json.loads(os.environ["OSCAR_LAMBDA_ARNS"]),
        knowledge_base_id=os.environ["KNOWLEDGE_BASE_ID"],
        lambda_client=boto3.client("lambda", region_name=region, config=lambda_config),
        agent_runtime_client=boto3.client("bedrock-agent-runtime", region_name=region),
        model_factory=model_factory,
        agent_factory=agent_factory,
        tool_factory=lambda spec, fn: PythonAgentTool(spec["name"], cast(ToolSpec, spec), cast(ToolFunc, fn)),
    )


def main() -> None:
    """Container entry point: serve /ping and /invocations for AgentCore Runtime."""
    from bedrock_agentcore.runtime import BedrockAgentCoreApp

    logging.basicConfig(level=logging.INFO)
    runtime = runtime_from_env()
    app = BedrockAgentCoreApp()

    @app.entrypoint
    def invoke(payload: Dict[str, Any], context: Any) -> Dict[str, Any]:
        return runtime.handle(payload, context.session_id)

    # Binds 127.0.0.1 outside a container and 0.0.0.0 inside one; AgentCore routes
    # traffic to the container internally and publishes no port.
    app.run()


if __name__ == "__main__":
    main()
