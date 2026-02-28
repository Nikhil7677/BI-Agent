import os
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

_PLACEHOLDERS = {
    "your_monday_api_token_here",
    "your_gemini_api_key_here",
    "your_work_orders_board_id_here",
    "your_deals_board_id_here",
}


_SECRETS_PATHS = [
    os.path.expanduser("~/.streamlit/secrets.toml"),
    os.path.join(os.path.dirname(__file__), ".streamlit", "secrets.toml"),
]
_HAS_SECRETS_FILE = any(os.path.isfile(p) for p in _SECRETS_PATHS)


def _get(key: str) -> str:
    """Resolve a config value from Streamlit secrets (Cloud), then env vars."""
    # Only consult st.secrets if a secrets.toml actually exists — avoids
    # noisy "No secrets found" warnings on local development machines.
    if _HAS_SECRETS_FILE:
        try:
            val = st.secrets.get(key, "")
            if val and val not in _PLACEHOLDERS:
                return val
        except Exception:
            pass

    val = os.getenv(key, "")
    if not val or val in _PLACEHOLDERS:
        raise RuntimeError(
            f"**{key}** is not configured. "
            "Please add it to your `.env` file or Streamlit secrets."
        )
    return val


MONDAY_API_TOKEN: str = _get("MONDAY_API_TOKEN")
GEMINI_API_KEY: str = _get("GEMINI_API_KEY")
WORK_ORDERS_BOARD_ID: str = _get("WORK_ORDERS_BOARD_ID")
DEALS_BOARD_ID: str = _get("DEALS_BOARD_ID")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
