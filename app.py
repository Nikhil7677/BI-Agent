"""Monday.com Business Intelligence Agent – Streamlit UI."""

from __future__ import annotations

import asyncio
import threading
import json
import time
from typing import Any

import streamlit as st

# ── Page config (must be first Streamlit call) ───────────────────────
st.set_page_config(
    page_title="Monday BI Agent",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

from agent import AgentResponse, BIAgent
from mcp_client import MondayMCPClient, ToolTrace

# ── Lazy config import (deferred so env can load first) ──────────────
def _load_config():
    import config as cfg
    return cfg

# =====================================================================
# Async ↔ Sync bridge
# =====================================================================

def _ensure_loop() -> asyncio.AbstractEventLoop:
    """Return a long-lived event loop running on a background daemon thread."""
    if "event_loop" not in st.session_state:
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        st.session_state["event_loop"] = loop
    return st.session_state["event_loop"]


def run_async(coro) -> Any:
    loop = _ensure_loop()
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    return future.result(timeout=120)

# =====================================================================
# MCP + Agent initialisation (cached in session_state)
# =====================================================================

def _init_mcp(cfg) -> MondayMCPClient:
    if "mcp_client" not in st.session_state:
        mcp = MondayMCPClient(monday_token=cfg.MONDAY_API_TOKEN, enable_dynamic_api=True)
        tool_names = run_async(mcp.connect())
        st.session_state["mcp_client"] = mcp
        st.session_state["mcp_tools"] = tool_names
    return st.session_state["mcp_client"]


def _init_agent(cfg, mcp: MondayMCPClient) -> BIAgent:
    if "agent" not in st.session_state:
        agent = BIAgent(
            gemini_api_key=cfg.GEMINI_API_KEY,
            model=cfg.GEMINI_MODEL,
            mcp=mcp,
            work_orders_board_id=cfg.WORK_ORDERS_BOARD_ID,
            deals_board_id=cfg.DEALS_BOARD_ID,
        )
        st.session_state["agent"] = agent
    return st.session_state["agent"]

# =====================================================================
# Sidebar
# =====================================================================

def _render_sidebar(cfg, connected: bool, tool_names: list[str]):
    with st.sidebar:
        st.title("📊 Monday BI Agent")
        st.caption("AI-powered business intelligence over live monday.com data")
        st.divider()

        if connected:
            st.success("MCP Connected", icon="✅")
        else:
            st.error("MCP Disconnected", icon="❌")

        st.markdown("**Boards**")
        st.markdown(f"- Work Orders: `{cfg.WORK_ORDERS_BOARD_ID}`")
        st.markdown(f"- Deals: `{cfg.DEALS_BOARD_ID}`")

        if tool_names:
            with st.expander("Available MCP tools", expanded=False):
                for name in tool_names:
                    st.code(name, language=None)

        st.divider()
        st.markdown("**Sample questions**")
        samples = [
            "How's our pipeline looking for the energy sector?",
            "What is total revenue from completed work orders?",
            "Show me deal breakdown by stage.",
            "Which sectors have the highest deal values?",
            "How many work orders are overdue?",
        ]
        for q in samples:
            if st.button(q, key=f"sample_{q}", use_container_width=True):
                st.session_state["pending_question"] = q

        st.divider()
        st.caption(f"Model: `{cfg.GEMINI_MODEL}`")

# =====================================================================
# Chat rendering helpers
# =====================================================================

def _render_traces(traces: list[ToolTrace]):
    """Render MCP tool-call traces inside an expander."""
    if not traces:
        return
    with st.expander(f"🔍 Action Trace  ({len(traces)} tool call{'s' if len(traces) != 1 else ''})", expanded=False):
        for i, t in enumerate(traces, 1):
            col1, col2 = st.columns([3, 1])
            with col1:
                st.markdown(f"**{i}. `{t.tool_name}`**")
            with col2:
                st.caption(f"{t.duration_ms:.0f} ms")

            st.json(t.arguments, expanded=False)

            if t.error:
                st.error(f"Error: {t.error}")
            elif t.result:
                preview = t.result[:2000] + ("…" if len(t.result) > 2000 else "")
                st.code(preview, language="json")
            st.divider()


def _render_data_quality(dq: dict[str, Any]):
    if not dq or dq.get("total_rows", 0) == 0:
        return
    with st.expander("📋 Data Quality Summary", expanded=False):
        st.metric("Rows analysed", dq.get("total_rows", "?"))
        st.metric("Completeness", f"{dq.get('completeness_pct', '?')}%")
        missing = dq.get("fields_with_missing_data", {})
        if missing:
            st.markdown("**Fields with missing data:**")
            for fld, cnt in missing.items():
                st.markdown(f"- `{fld}`: {cnt} missing")

# =====================================================================
# Main
# =====================================================================

def main():
    # Init
    try:
        cfg = _load_config()
    except RuntimeError as e:
        st.title("📊 Monday BI Agent — Setup Required")
        st.error(f"Configuration error: {e}")
        st.markdown("### Fill in your `.env` file with the following values:")
        st.code(
            "MONDAY_API_TOKEN=your_token      # monday.com → avatar → Developers → My access tokens\n"
            "GEMINI_API_KEY=AIza...           # aistudio.google.com/apikey\n"
            "WORK_ORDERS_BOARD_ID=1234567890  # from board URL: monday.com/boards/XXXXXXXXXX\n"
            "DEALS_BOARD_ID=9876543210        # from board URL: monday.com/boards/XXXXXXXXXX",
            language="bash",
        )
        st.info("After updating `.env`, refresh this page.")
        st.stop()

    # Connect MCP
    try:
        with st.spinner("Connecting to Monday.com MCP server…"):
            mcp = _init_mcp(cfg)
    except Exception as e:
        st.error(f"Failed to connect to MCP server: {e}")
        st.info(
            "Make sure Node.js (v20+) and npx are installed. "
            "The MCP server is started via: `npx @mondaydotcomorg/monday-api-mcp@latest`"
        )
        st.stop()

    agent = _init_agent(cfg, mcp)
    tool_names = st.session_state.get("mcp_tools", [])

    # Sidebar
    _render_sidebar(cfg, mcp.connected, tool_names)

    # Session state for messages
    if "messages" not in st.session_state:
        st.session_state["messages"] = []

    # Render existing chat history
    for msg in st.session_state["messages"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg["role"] == "assistant":
                if msg.get("traces"):
                    _render_traces(msg["traces"])
                if msg.get("data_quality"):
                    _render_data_quality(msg["data_quality"])

    # Determine user input — either from chat_input or a sidebar sample button
    user_input = st.chat_input("Ask a business question…")
    if "pending_question" in st.session_state:
        user_input = st.session_state.pop("pending_question")

    if not user_input:
        if not st.session_state["messages"]:
            st.markdown(
                "### Welcome! 👋\n\n"
                "I'm your **Monday.com BI Agent**. Ask me anything about your "
                "Work Orders or Deals boards.\n\n"
                "Try one of the sample questions in the sidebar, or type your own below."
            )
        return

    # Show user message
    st.session_state["messages"].append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    # Run agent
    with st.chat_message("assistant"):
        with st.spinner("Analysing…"):
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in st.session_state["messages"][:-1]
                if m["role"] in ("user", "assistant")
            ]
            try:
                resp: AgentResponse = run_async(agent.answer(user_input, history))
            except Exception as e:
                st.error(f"Agent error: {e}")
                return

        st.markdown(resp.answer)
        _render_traces(resp.traces)
        _render_data_quality(resp.data_quality)

    # Persist assistant message
    st.session_state["messages"].append(
        {
            "role": "assistant",
            "content": resp.answer,
            "traces": resp.traces,
            "data_quality": resp.data_quality,
        }
    )


if __name__ == "__main__":
    main()
