from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

logger = logging.getLogger(__name__)


@dataclass
class ToolTrace:
    """Record of a single MCP tool invocation."""
    tool_name: str
    arguments: dict[str, Any]
    result: Any = None
    error: str | None = None
    duration_ms: float = 0.0


@dataclass
class MondayMCPClient:
    """Async wrapper around the official Monday.com MCP server.

    Launches the server via npx as a subprocess, discovers available tools,
    and provides call_tool / get_openai_tools helpers for the agent layer.
    """

    monday_token: str
    enable_dynamic_api: bool = True
    _session: ClientSession | None = field(default=None, init=False, repr=False)
    _exit_stack: AsyncExitStack = field(default_factory=AsyncExitStack, init=False, repr=False)
    _tools: list = field(default_factory=list, init=False, repr=False)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @staticmethod
    def _find_mcp_binary() -> tuple[str, list[str]]:
        """Locate the Monday MCP server binary.

        Preference order:
        1. Globally installed `mcp-server-monday-api` via Node v20 (nvm)
        2. Any `mcp-server-monday-api` on PATH
        3. npx fallback (downloads on demand)
        """
        import shutil

        # NVM Node v20 install path (most reliable after `nvm use 20`)
        nvm_v20_bin = os.path.expanduser("~/.nvm/versions/node/v20.20.0/bin")
        candidate = os.path.join(nvm_v20_bin, "mcp-server-monday-api")
        if os.path.isfile(candidate):
            return candidate, []

        # Fallback: any version installed in nvm
        nvm_root = os.path.expanduser("~/.nvm/versions/node")
        if os.path.isdir(nvm_root):
            for version_dir in sorted(os.listdir(nvm_root), reverse=True):
                c = os.path.join(nvm_root, version_dir, "bin", "mcp-server-monday-api")
                if os.path.isfile(c):
                    return c, []

        # Fallback: system PATH
        found = shutil.which("mcp-server-monday-api")
        if found:
            return found, []

        # Last resort: npx (will download on first run)
        npx = shutil.which("npx") or "npx"
        return npx, ["@mondaydotcomorg/monday-api-mcp@latest"]

    async def connect(self) -> list[str]:
        """Start the Monday MCP server and perform the MCP handshake.

        Returns the list of discovered tool names.
        """
        command, base_args = self._find_mcp_binary()

        args = list(base_args)
        # Pass token via CLI flag (required by the official binary)
        args += ["--token", self.monday_token]
        if self.enable_dynamic_api:
            args += ["--enable-dynamic-api-tools", "true"]

        # Include the Node v20 bin in PATH so the MCP process resolves
        # its own node dependencies correctly.
        nvm_v20_bin = os.path.expanduser("~/.nvm/versions/node/v20.20.0/bin")
        path_parts = [nvm_v20_bin, os.environ.get("PATH", "")]
        env = {
            "MONDAY_TOKEN": self.monday_token,
            "PATH": ":".join(p for p in path_parts if p),
            "HOME": os.environ.get("HOME", ""),
        }

        logger.info("Starting MCP server: %s %s", command, args)
        server_params = StdioServerParameters(
            command=command,
            args=args,
            env={k: v for k, v in env.items() if v},
        )

        transport = await self._exit_stack.enter_async_context(
            stdio_client(server_params)
        )
        read_stream, write_stream = transport
        self._session = await self._exit_stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )
        await self._session.initialize()

        resp = await self._session.list_tools()
        self._tools = resp.tools
        names = [t.name for t in self._tools]
        logger.info("MCP connected – tools: %s", names)
        return names

    async def disconnect(self) -> None:
        await self._exit_stack.aclose()
        self._session = None
        self._tools = []

    @property
    def connected(self) -> bool:
        return self._session is not None

    @property
    def tool_names(self) -> list[str]:
        return [t.name for t in self._tools]

    # ------------------------------------------------------------------
    # Tool discovery  →  OpenAI function-calling format
    # ------------------------------------------------------------------

    def get_openai_tools(self) -> list[dict]:
        """Convert discovered MCP tools into OpenAI-compatible tool defs."""
        openai_tools: list[dict] = []
        for tool in self._tools:
            schema = tool.inputSchema or {}
            schema = self._sanitize_schema(schema)
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or "",
                        "parameters": schema,
                    },
                }
            )
        return openai_tools

    @staticmethod
    def _sanitize_schema(schema: dict) -> dict:
        """Fix common schema issues that cause OpenAI to reject tools.

        OpenAI requires:
        - type "object" schemas must have a "properties" key
        - No extra keys OpenAI doesn't understand (like $schema)
        """
        import copy
        schema = copy.deepcopy(schema)

        # Ensure top-level is a valid object schema
        if not schema.get("type"):
            schema["type"] = "object"
        if schema.get("type") == "object" and "properties" not in schema:
            schema["properties"] = {}

        # Recursively fix nested object schemas
        def _fix(node):
            if not isinstance(node, dict):
                return node
            if node.get("type") == "object" and "properties" not in node:
                node["properties"] = {}
            for v in node.values():
                if isinstance(v, dict):
                    _fix(v)
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, dict):
                            _fix(item)
            # Remove keys OpenAI doesn't accept at the parameter level
            node.pop("$schema", None)
            node.pop("$id", None)
            node.pop("$defs", None)
            return node

        _fix(schema)
        return schema

    # ------------------------------------------------------------------
    # Tool execution
    # ------------------------------------------------------------------

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolTrace:
        """Call an MCP tool and return a ToolTrace with timing info."""
        if not self._session:
            raise RuntimeError("MCP client is not connected")

        trace = ToolTrace(tool_name=name, arguments=arguments)
        t0 = time.perf_counter()
        try:
            result = await self._session.call_tool(name, arguments)
            content_parts = []
            for block in result.content:
                if hasattr(block, "text"):
                    content_parts.append(block.text)
                else:
                    content_parts.append(str(block))
            trace.result = "\n".join(content_parts)
        except Exception as exc:
            trace.error = str(exc)
            logger.exception("MCP tool %s failed", name)
        finally:
            trace.duration_ms = (time.perf_counter() - t0) * 1000
        return trace


# ---------------------------------------------------------------------------
# Synchronous helpers (for use inside Streamlit where top-level is sync)
# ---------------------------------------------------------------------------

def _get_or_create_loop() -> asyncio.AbstractEventLoop:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop


def run_sync(coro):
    """Run an async coroutine from synchronous Streamlit code."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()
