# Monday.com Business Intelligence Agent

An AI-powered conversational agent that answers founder-level business intelligence queries by integrating with live monday.com boards (Work Orders & Deals) via the official Monday.com MCP server.

## Architecture

```
User → Streamlit Chat UI → AI Agent (Gemini 2.0 Flash) → Monday.com MCP Server → Monday.com API v2
```

- **Frontend**: Streamlit chat interface with action trace visibility
- **Agent**: Google Gemini 2.0 Flash function-calling loop with multi-step reasoning
- **Data layer**: Official Monday.com MCP server (`@mondaydotcomorg/monday-api-mcp`) providing live API tools
- **Data resilience**: Normalisation layer handles messy dates, currencies, statuses, sectors, and null values

## Prerequisites

- **Python 3.10+**
- **Node.js v20 LTS** — must be v20 specifically (v21+ breaks a native dependency). Install via [nvm](https://github.com/nvm-sh/nvm):
  ```bash
  nvm install 20
  nvm use 20
  ```
- **Monday.com API token** — [how to get one](https://developer.monday.com/api-reference/docs/authentication): monday.com → avatar (bottom-left) → Developers → My access tokens
- **Gemini API key** — [aistudio.google.com/apikey](https://aistudio.google.com/apikey) (free tier available)
- **Board IDs** for your Work Orders and Deals boards — visible in the board URL: `monday.com/boards/XXXXXXXXXX`

## Quick Start

### 1. Switch to Node.js v20 and install the Monday MCP server

```bash
nvm install 20
nvm use 20
npm install -g @mondaydotcomorg/monday-api-mcp@latest
```

Verify:
```bash
mcp-server-monday-api --help
# Should print: "Error: The following required arguments are missing: --token"
# (This is expected — it means the binary is installed correctly)
```

### 2. Clone and install Python dependencies

```bash
git clone <repo-url>
cd Monday-MCP
pip install -r requirements.txt
```

### 3. Configure environment

Copy the example file and fill in your credentials:

```bash
cp .env.example .env
```

Edit `.env`:

```
MONDAY_API_TOKEN=your_monday_api_token
GEMINI_API_KEY=AIza...
WORK_ORDERS_BOARD_ID=123456789
DEALS_BOARD_ID=987654321
```

### 4. Run

> **Important**: Make sure Node.js v20 is active before starting the app.

```bash
nvm use 20
streamlit run app.py
```

The app opens at `http://localhost:8501`.

---

## Docker

The Dockerfile uses a Python + Node.js base image, so no manual Node setup is needed:

```bash
docker build -t monday-bi-agent .
docker run -p 8501:8501 --env-file .env monday-bi-agent
```

---

## Deploy to Streamlit Cloud

1. Push this repo to GitHub (make sure `.env` is in `.gitignore` — it is by default).
2. Go to [share.streamlit.io](https://share.streamlit.io) and connect the repo.
3. Set secrets in **App settings → Secrets**:
   ```toml
   MONDAY_API_TOKEN = "your_token"
   GEMINI_API_KEY = "AIza..."
   WORK_ORDERS_BOARD_ID = "123456789"
   DEALS_BOARD_ID = "987654321"
   ```
4. The `packages.txt` file automatically installs Node.js on Streamlit Cloud — no manual setup needed there.

---

## Project Structure

```
├── app.py              # Streamlit chat UI (entry point)
├── agent.py            # AI agent with OpenAI function-calling loop
├── mcp_client.py       # MCP client connecting to official Monday.com MCP server
├── data_utils.py       # Data cleaning / normalisation utilities
├── config.py           # Environment & secrets management
├── requirements.txt    # Python dependencies
├── packages.txt        # System packages for Streamlit Cloud (nodejs, npm)
├── Dockerfile          # Docker deployment (Python + Node.js base image)
├── .env.example        # Template for environment variables
└── .streamlit/
    └── config.toml     # Streamlit dark theme configuration
```

---

## How It Works

1. **User asks a question** in the chat interface (e.g., "How's our pipeline in the energy sector?").
2. **The AI agent** interprets the question and decides which Monday.com MCP tools to call.
3. **MCP tools** make live GraphQL API calls to Monday.com — no cached data, every query hits the live API.
4. **Data normaliser** cleans messy responses (inconsistent dates, currencies, statuses, sectors, null values).
5. **The agent** analyses the cleaned data and produces a concise business insight.
6. **Action traces** are displayed in expandable sections showing every tool call, parameters, response, and timing.

---

## Troubleshooting

| Error | Fix |
|-------|-----|
| `Connection closed` when starting | Run `nvm use 20` before `streamlit run app.py` |
| `isolated-vm` build error during npm install | You are on Node v21+. Switch to v20: `nvm use 20` |
| `Missing required configuration: OPENAI_API_KEY` | Fill in your `.env` file — see Step 3 above |
| `mcp-server-monday-api: command not found` | Run `npm install -g @mondaydotcomorg/monday-api-mcp@latest` with Node v20 active |
| OpenAI `invalid_function_parameters` error | Restart the app (`Ctrl+C` then `streamlit run app.py`) to clear cached session state |

---

## Sample Questions

- "How's our pipeline looking for the energy sector this quarter?"
- "What is total revenue from completed work orders?"
- "Show me deal breakdown by stage."
- "Which sectors have the highest deal values?"
- "How many work orders are overdue?"

---

## Tech Stack Justification

| Choice | Reason |
|--------|--------|
| **Python + Streamlit** | Fastest path to a hosted conversational prototype |
| **Official Monday.com MCP** | Production-quality integration, earns MCP bonus points, no custom server to maintain |
| **Google Gemini 2.0 Flash** | Fast, free-tier available, strong function calling via the official `google-genai` SDK |
| **Data normalisation layer** | Handles intentionally messy data without modifying source boards |
| **Node.js v20 LTS** | Required by `isolated-vm` native dependency inside the MCP server package |
