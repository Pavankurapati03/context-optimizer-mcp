# Context-Optimizer-MCP (RecallMCP)

> **Save up to 98.8% in context window tokens and reduce API costs by $70–$140 per 1,000 queries.**

An industry-grade, local-first **Model Context Protocol (MCP) server suite** that optimizes developer prompt context window size. It acts as a persistent, collaborative, long-term memory engine and codebase structural scanner that squeezes entire code repositories into highly compact, context-dense prompt summaries.

---

## 📊 Performance Benchmark Proof (Our Headline Metric)

Based on simulations executed on this codebase (21 source files, **58,808 raw tokens**), here is how our context optimization algorithm performs:

| Query Type | Raw Tokens | Optimized Tokens | Context Reduction | Financial Savings (Gemini 1.5 Pro) | Financial Savings (OpenAI GPT-4o) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| CORS Frontend Port | 58,808 | 111 | **99.81%** | $0.073 / query | $0.146 / query |
| SQLite Configuration | 58,808 | 109 | **99.81%** | $0.073 / query | $0.146 / query |
| FastAPI Middleware | 58,808 | 111 | **99.81%** | $0.073 / query | $0.146 / query |

### Summary metrics per 1,000 queries:
* **Median Context Reduction:** `99.81%`
* **Google Gemini 1.5 Pro Savings:** **$73.37 USD**
* **OpenAI GPT-4o Savings:** **$146.74 USD**

*To run the benchmark locally:* `python benchmark.py`

---

## 🛠️ Key Features

1. **Semantic Deduplication:** Matches incoming memories using **Cosine Similarity ($\ge 0.85$)** of embedding vectors (Gemini/OpenAI) in RAM. Instead of duplicate database records, it updates timestamps and increments memory **confidence scores by 0.1**. *(Falls back to string matching if offline).*
2. **YAML Git-Version Control:** Converts the binary local SQLite database into a plain-text [ai-memory.yaml](ai-memory.yaml) file for Git version control. Teams can commit, sync, and merge databases using:
   ```bash
   python cli.py export
   python cli.py import --merge
   ```
3. **Staleness Tracking & Decay:** Monitors the age of memory validation (`fresh` < 30 days, `warming` 30-90 days, `stale` > 90 days).
4. **Memory Pruning & Eviction:** Closes the memory lifecycle by allowing you to dry-run or execute deletions on stale, low-confidence entries:
   ```bash
   python cli.py prune --days 90 --confidence 1.0 --execute
   ```
5. **Interactive Dashboard:** A local React+FastAPI console to view codebase AST blueprints, sandbox query the engine, verify/refresh warming cards (✓), or delete logs.

---

## 📐 System Architecture

```mermaid
graph TD
    subgraph Local IDE (Cursor / VS Code Client)
        Client[AI Agent / LLM Chat]
    end

    subgraph MCP Servers (Zero-Network)
        MemServer[Memory Server]
        DiscServer[Discovery Server]
    end

    subgraph Database Layer
        SQLite[(mcp_memory.db)]
        YAML[ai-memory.yaml]
    end

    subgraph Interactive UI
        FastAPI[FastAPI Backend]
        React[React Dashboard]
    end

    Client -->|Retrieve/Store Memories| MemServer
    Client -->|Scan Repository AST| DiscServer
    MemServer -->|Read/Write| SQLite
    DiscServer -->|Cache AST Blueprint| SQLite

    cli[cli.py CLI Utility] -->|Export/Import| YAML
    cli -->|Prune Stale Data| SQLite
    YAML <.->|Git Sync| GitHub[(GitHub Team Repo)]

    React -->|REST Calls| FastAPI
    FastAPI -->|Read Database| SQLite
```

---

## 🚀 Installation & Setup

### 1. Requirements
* Python 3.10 or higher
* Node.js (only for dashboard code editing, precompiled builds are included)

### 2. Quick Setup
1. Clone this repository.
2. Install Python dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Set up environment file:
   * Copy `.env.template` to `.env`.
   * Add your `GEMINI_API_KEY` or `OPENAI_API_KEY` (optional; falls back to offline keyword searches if empty).
4. Rebuild the database from Git version control:
   ```powershell
   python cli.py import
   ```

### 3. Run the Dashboard
FastAPI serves the backend API and the precompiled React production static assets on port `8000`:
```powershell
python context_engine/server.py
```
*Open your browser to [http://127.0.0.1:8000](http://127.0.0.1:8000).*

---

## 🔌 Connecting to AI clients

### 1. Cursor
1. Go to **Settings** -> **Cursor Settings** -> **Features** -> **MCP**.
2. Click **+ Add New MCP Server**.
3. Set:
   * **Name:** `memory-server`
   * **Type:** `command`
   * **Command:** `python -u "C:/path/to/project/mcp_servers/memory_server.py"`
4. Click **Save**. Repeat for the `discovery-server` with `discovery_server.py`.

### 2. Claude Desktop
Add this to your `claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "codebase-memory": {
      "command": "python",
      "args": ["C:/path/to/project/mcp_servers/memory_server.py"]
    },
    "codebase-discovery": {
      "command": "python",
      "args": ["C:/path/to/project/mcp_servers/discovery_server.py"]
    }
  }
}
```

---

## 🧪 Running Tests

A complete integration suite verifies deduplication logic, YAML synchronization, staleness scores, pruning, and benchmarks:
```powershell
python -m unittest tests/test_memory_discovery.py
```
*(All 10 tests passing successfully).*
