# Talk2SQL

**Talk2SQL** is a full-stack, multi-agent text-to-SQL analytics platform powered by **LangGraph**, **FastAPI**, **React (Vite)**, **SQLGlot**, and **TiDB Cloud (MySQL)**. It converts natural-language questions into validated, read-only SQL queries, executes them safely with bounded row limits, and returns structured results with query history across multiple datasets.

- **Live Demo (Frontend):** [talk2-sql.vercel.app](https://talk2-sql.vercel.app)
- **Backend API:** [talk2sql-98jc.onrender.com](https://talk2sql-98jc.onrender.com)

---

## Key Features

- **Multi-Agent LangGraph Workflow:** Orchestrates schema retrieval, query planning, SQL generation, validation, bounded execution, retry feedback, and reporting (`backend/graphs/main_graph.py`).
- **Multi-Dataset Support:** Threaded query history and schema-aware execution across `ipl`, `flight`, and `amazon_store` datasets hosted on **TiDB Cloud MySQL**.
- **Fault-Tolerant LLM Provider Manager:** Rotates across multiple **Gemini** API key slots (`gemini-3.5-flash-lite`) with structured error classification (rate limits, authentication, availability) and fallback support for local **Ollama** (`qwen2.5-coder:7b`).
- **SQL Safety & AST Validation:**
  - `SQLParser` (`sqlglot`) unwraps markdown fences and JSON payloads, normalizes escape sequences, and extracts AST metadata (statement type, tables, columns, CTEs, joins, aggregations, and limits).
  - `SQLSecurityChecker` enforces read-only execution (`SELECT` / `WITH` only).
  - `SQLValidator` checks table/view existence, column qualifiers, aliases, and multi-hop join paths using schema and relationship analysis.
- **Bounded Safe Execution:** `SQLExecutor` applies row caps (default `500` rows), handles `WITH` / `SELECT` limits, normalizes database types (`Decimal`, `datetime`, `bytes`), and tracks execution time and truncation.
- **Name-Matching & Aggregation Guards:** Prompt rules encourage case-insensitive `LIKE` matching for abbreviated names (e.g., `'V Kohli'` vs `'Virat Kohli'`) and `COALESCE(..., 0)` around numeric aggregations to avoid unexpected `NULL` results.

---

## Architecture & Pipeline

```text
User Question (React / Vite on Vercel)
        │
        ▼
FastAPI Backend (Render) — POST /api/query
        │
        ▼
LangGraph Pipeline
  ├── retrieve_schema_node     → Fetch schema & relationships
  ├── plan_query_node          → QueryPlanner (intent & table context)
  ├── generate_sql_node        → SQLGenerator (Gemini / Ollama via ProviderManager)
  ├── validate_sql_node        → SQLParser + SQLSecurityChecker + SQLValidator
  │       └── on error         → Retry loop with error feedback
  └── execute_sql_node         → SQLExecutor (TiDB Cloud MySQL, row-limited)
```

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React, Vite, deployed on Vercel |
| **Backend** | Python 3.14, FastAPI, Pydantic, SQLAlchemy |
| **Orchestration & LLMs** | LangGraph, LangChain, Gemini (`gemini-3.5-flash-lite`), Ollama (`qwen2.5-coder:7b`) |
| **SQL Parsing & Safety** | SQLGlot (`mysql` dialect), custom AST validator & read-only security checker |
| **Database** | TiDB Cloud (MySQL-compatible) |
| **Hosting** | Render (Backend API), Vercel (Frontend) |

---

## Project Structure

```text
Talk2SQL/
├── amazon_store.sql
├── flight.sql
├── ipl.sql
├── main.py
├── README.md
├── requirements.txt
├── backend/
│   ├── __init__.py
│   ├── config.py
│   ├── agents/
│   │   ├── __init__.py
│   │   ├── query_planner.py
│   │   ├── result_analyzer.py
│   │   ├── sql_explainer.py
│   │   ├── sql_generator.py
│   │   └── visualization_agent.py
│   ├── api/
│   │   └── __init__.py
│   ├── core/
│   │   ├── __init__.py
│   │   └── logging_config.py
│   ├── database/
│   │   ├── __init__.py
│   │   ├── database_inspector.py
│   │   ├── engine.py
│   │   ├── metadata_manager.py
│   │   ├── relationship_analyzer.py
│   │   ├── schema_cache.py
│   │   └── schema_extractor.py
│   ├── exceptions/
│   │   ├── __init__.py
│   │   └── custom_exceptions.py
│   ├── graphs/
│   │   ├── __init__.py
│   │   └── main_graph.py
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── gemini_provider.py
│   │   ├── ollama_provider.py
│   │   └── provider_manager.py
│   ├── sql/
│   │   ├── __init__.py
│   │   ├── sql_executor.py
│   │   ├── sql_parser.py
│   │   ├── sql_security.py
│   │   └── sql_validator.py
│   ├── state/
│   │   ├── __init__.py
│   │   └── graph_state.py
│   ├── tools/
│   │   └── __init__.py
│   └── vectorstore/
│       ├── __init__.py
│       ├── query_history_store.py
│       └── schema_vector_store.py
├── data/
│   ├── chroma_query_history/
│   ├── chroma_schema/
│   └── query_history/
├── frontend/
└── logs/
```

---

## API Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Service health check |
| `POST` | `/api/query` | Run a natural-language query through the LangGraph SQL pipeline |
| `GET` | `/api/history?dataset=<name>` | Fetch query history for a dataset thread |
| `DELETE` | `/api/history?dataset=<name>` | Clear query history for a dataset thread |

---

## Environment Variables

Configure these in your `.env` file (locally) or Render dashboard (production):

```env
# Gemini LLM Configuration
GEMINI_MODEL=gemini-3.5-flash-lite
# Configure your Gemini API key slots as expected by ProviderManager

# Database (TiDB Cloud MySQL)
# Configure your MySQL connection string / credentials

# Optional Local Fallback
# Ollama model used by default in local setups: qwen2.5-coder:7b
```

---

## Local Development

### 1. Backend
```bash
# Install dependencies (using your Python virtual environment)
pip install -r requirements.txt

# Run FastAPI server
uvicorn backend.main:app --reload --port 8000
```

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

---

## Deployment

- **Backend (Render):** Deploy the FastAPI service with `GEMINI_MODEL=gemini-3.5-flash-lite` and your TiDB Cloud MySQL credentials configured in **Environment**. Verify via `GET /health`.
- **Frontend (Vercel):** Deploy the Vite/React app pointing to the Render backend URL (`https://talk2sql-98jc.onrender.com`).

---

## Known Considerations

- **Entity Name Formatting:** Datasets like `ipl` store abbreviated player names (e.g., `'V Kohli'` instead of `'Virat Kohli'`). `SQLGenerator` prompts use `LIKE` wildcards and `COALESCE` to reduce `NULL` results on name filters.
- **Text-Encoded Flags:** Some columns (e.g., `is_wicket` in `ball_by_ball_data`) are stored as `TEXT`. Always verify distinct column values when evaluating aggregations.
- **Local Ollama in Cloud:** Render containers do not run a local Ollama daemon; if all Gemini API keys fail in production, Ollama fallback will fail with `Connection refused`.

---

## Author

**Ashutosh Pal** — [GitHub](https://github.com/ashu123243) · [LinkedIn](https://www.linkedin.com/in/ashutosh-pal007/)