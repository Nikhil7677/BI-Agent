"""BI Agent – Gemini function-calling loop on top of Monday.com MCP tools."""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import types

from data_utils import clean_board_response, summarize_data_quality
from mcp_client import MondayMCPClient, ToolTrace

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 10

SYSTEM_PROMPT_TEMPLATE = """\
You are a senior Business Intelligence analyst integrated with monday.com.
Your job is to answer founder-level questions about the company's operations
by querying live monday.com boards.

## Available boards
- **Work Orders** board  (board_id: {work_orders_id})
- **Deals** board         (board_id: {deals_id})

## How to work
1. When you receive a question, decide which board(s) and columns are relevant.
2. If you are unsure about the board structure, call `get_board_schema` first
   to discover columns and groups.
3. Use `get_board_items_by_name` for keyword searches on a single board.
4. For complex or cross-board queries (aggregations, joins, filters by
   multiple columns), prefer the `all_monday_api` tool which lets you write
   arbitrary GraphQL.  Refer to the monday.com API v2 GraphQL schema.
5. After receiving raw data, analyse it and produce a clear, concise answer.

## Data quality
The data can be messy: inconsistent date/number formats, missing values,
variant status labels. When you notice quality issues, acknowledge them
briefly ("Note: 3 of 25 deals are missing a close date").

## Response style
- Lead with the key insight or number.
- Use bullet points or short tables for breakdowns.
- Keep answers concise — executives are busy.
- If the query is ambiguous, ask ONE short clarifying question before querying.
- Always cite how many records you analysed so the user can judge coverage.

## Important rules
- NEVER fabricate data. If the boards don't contain the answer, say so.
- Every answer MUST be based on a live API call — do NOT use cached data.
- If a tool call fails, explain the error and try an alternative approach.
"""


@dataclass
class AgentResponse:
    """Container for the final answer + action traces."""
    answer: str
    traces: list[ToolTrace] = field(default_factory=list)
    data_quality: dict[str, Any] = field(default_factory=dict)


class BIAgent:
    """Orchestrates Gemini function-calling with Monday.com MCP tools."""

    def __init__(
        self,
        gemini_api_key: str,
        model: str,
        mcp: MondayMCPClient,
        work_orders_board_id: str,
        deals_board_id: str,
    ):
        self.client = genai.Client(api_key=gemini_api_key)
        self.model_name = model
        self.mcp = mcp
        self.work_orders_board_id = work_orders_board_id
        self.deals_board_id = deals_board_id
        self.system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            work_orders_id=work_orders_board_id,
            deals_id=deals_board_id,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def answer(
        self,
        user_message: str,
        history: list[dict[str, str]] | None = None,
    ) -> AgentResponse:
        """Run the full agent loop and return an AgentResponse."""
        gemini_tools = self._build_gemini_tools()
        config = types.GenerateContentConfig(
            system_instruction=self.system_prompt,
            tools=gemini_tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            ),
        )

        contents: list[types.Content] = self._build_contents(user_message, history)
        traces: list[ToolTrace] = []
        quality: dict[str, Any] = {}

        import asyncio
        for _ in range(MAX_TOOL_ROUNDS):
            for attempt in range(8):
                try:
                    response = await self.client.aio.models.generate_content(
                        model=self.model_name,
                        contents=contents,
                        config=config,
                    )
                    break
                except Exception as e:
                    if ("429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)) and attempt < 7:
                        # With 15 req/min, exponential spacing should extend over minutes
                        wait_sec = 20 + (10 * attempt)
                        logger.warning(f"Rate limited (429). Waiting {wait_sec}s before retry (attempt {attempt+1}/8)...")
                        await asyncio.sleep(wait_sec)
                    else:
                        raise

            candidate = response.candidates[0]
            if not candidate.content or not candidate.content.parts:
                logger.warning(f"Empty candidate content. Finish reason: {candidate.finish_reason}")
                break
                
            contents.append(candidate.content)

            fn_calls = [
                p.function_call
                for p in candidate.content.parts
                if p.function_call and p.function_call.name
            ]

            if not fn_calls:
                break

            tool_response_parts: list[types.Part] = []
            for fn_call in fn_calls:
                args = dict(fn_call.args) if fn_call.args else {}
                trace = await self.mcp.call_tool(fn_call.name, args)
                traces.append(trace)

                tool_output = trace.result if trace.result else trace.error or "No output"
                dq = summarize_data_quality(tool_output)
                if dq:
                    quality = dq
                cleaned = clean_board_response(tool_output)

                tool_response_parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            name=fn_call.name,
                            response={"result": _truncate(cleaned, max_chars=4_000)},
                        )
                    )
                )

            contents.append(
                types.Content(role="user", parts=tool_response_parts)
            )

        if candidate and candidate.content and candidate.content.parts:
            answer_text = "".join(
                p.text
                for p in candidate.content.parts
                if hasattr(p, "text") and p.text
            )
        else:
            answer_text = ""
        if not answer_text:
            answer_text = "I was unable to generate an answer. Please try rephrasing your question."

        return AgentResponse(answer=answer_text, traces=traces, data_quality=quality)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_gemini_tools(self) -> list[types.Tool]:
        """Convert MCP tool definitions into Gemini FunctionDeclarations."""
        openai_tools = self.mcp.get_openai_tools()
        declarations: list[types.FunctionDeclaration] = []
        for tool in openai_tools:
            fn = tool["function"]
            schema = _json_schema_to_gemini(fn.get("parameters", {}))
            try:
                declarations.append(
                    types.FunctionDeclaration(
                        name=fn["name"],
                        description=(fn.get("description") or "")[:500],
                        parameters=schema,
                    )
                )
            except Exception as exc:
                logger.warning("Skipping tool %s – schema error: %s", fn["name"], exc)
        return [types.Tool(function_declarations=declarations)]

    @staticmethod
    def _build_contents(
        user_message: str,
        history: list[dict[str, str]] | None,
    ) -> list[types.Content]:
        """Build the Gemini contents list from flat message history."""
        contents: list[types.Content] = []
        if history:
            for msg in history:
                role = "model" if msg["role"] == "assistant" else "user"
                contents.append(
                    types.Content(role=role, parts=[types.Part(text=msg["content"])])
                )
        contents.append(
            types.Content(role="user", parts=[types.Part(text=user_message)])
        )
        return contents


# ------------------------------------------------------------------
# Schema conversion: JSON Schema → google.genai types.Schema
# ------------------------------------------------------------------

_TYPE_MAP = {
    "string": types.Type.STRING,
    "number": types.Type.NUMBER,
    "integer": types.Type.INTEGER,
    "boolean": types.Type.BOOLEAN,
    "array": types.Type.ARRAY,
    "object": types.Type.OBJECT,
}

_UNSUPPORTED_KEYS = {
    "$schema", "$id", "$defs", "$ref", "definitions",
    "additionalProperties", "examples", "default",
    "title", "allOf", "oneOf", "not",
}


def _json_schema_to_gemini(schema: dict) -> types.Schema:
    """Recursively convert a JSON Schema dict to a google.genai types.Schema."""
    if not isinstance(schema, dict):
        return types.Schema(type=types.Type.STRING)

    schema = copy.deepcopy(schema)
    any_of = schema.pop("anyOf", None)

    for key in list(schema.keys()):
        if key in _UNSUPPORTED_KEYS:
            del schema[key]

    kwargs: dict[str, Any] = {}

    if any_of:
        kwargs["any_of"] = [_json_schema_to_gemini(sub_schema) for sub_schema in any_of]

    if "type" in schema or not any_of:
        raw_type = schema.get("type", "object")
        if isinstance(raw_type, list):
            raw_type = next((t for t in raw_type if t != "null"), "string")
        gemini_type = _TYPE_MAP.get(str(raw_type).lower(), types.Type.OBJECT)
        kwargs["type"] = gemini_type
    else:
        gemini_type = None

    if desc := schema.get("description"):
        kwargs["description"] = str(desc)[:500]

    if gemini_type == types.Type.OBJECT:
        props = schema.get("properties", {})
        kwargs["properties"] = {k: _json_schema_to_gemini(v) for k, v in props.items()}
        if req := schema.get("required"):
            kwargs["required"] = req

    elif gemini_type == types.Type.ARRAY:
        if items := schema.get("items"):
            kwargs["items"] = _json_schema_to_gemini(items)

    elif gemini_type == types.Type.STRING:
        if enum := schema.get("enum"):
            kwargs["enum"] = [str(e) for e in enum]

    return types.Schema(**kwargs)


def _truncate(text: str, max_chars: int = 4_000) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n... [truncated – {len(text)} chars total]"
