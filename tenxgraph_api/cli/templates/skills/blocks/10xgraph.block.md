## 10xGraph

This project is built on 10xGraph (`10xgraph`, `10xgraph-api`). Use the 10xGraph way for every task below, not a hand-written one. When unsure, load the 10xGraph skill ({skill_path}) or read https://10xgraph.com/llms.txt. Tell every subagent you start the same.

Project-specific choices go in a "Project setup" section after the end marker of this block, never inside the markers: `10xgraph skills` replaces what is between them.

What the framework enforces and what this app must handle (auth on, secrets, CORS, TLS, tool policy, idempotency): https://10xgraph.com/docs/production/shared-responsibility.md

### The 10xGraph way (task: way, not: what to avoid)

- Start a project: `10xgraph init --mode full` with flags (not: files by hand)
- Add an agent: a prebuilt agent in `graph/agent.py`; `ReactAgent` unless the request needs another (not: a hand-written loop)
- Add a tool: a typed function with a docstring in `graph/tools/<domain>.py` (not: tools in `agent.py`, classes wrapping `ToolNode`)
- Data access and business logic: in the tool module; shared clients bound in InjectQ and injected (not: module globals, a `services/` package)
- Settings: `10xgraph config` or `10xgraph.json` (not: values hard-coded in Python)
- Run locally: `10xgraph dev` (not: `uvicorn`, a hand-written FastAPI app)
- Call the agent: `10xgraph-client` (`TenxGraphClient`) or the documented routes (not: raw `fetch` to guessed URLs)
- An endpoint the server lacks: tell the user custom endpoints are not supported; use an existing route if one fits (not: mounting routes, a second FastAPI app)
- Authentication: `"auth": "jwt"` (not: a custom `BaseAuth` for normal JWT)
- Roles and access: `roles`, `default_role`, `tenant_claims` in `10xgraph.json` (not: checks in routes, `user_id` arguments on tools)
- Tools that act (refund, delete, pay): `ToolGuard` (not: `if role == "admin"` in the tool)
- Conversation state: `PgCheckpointer` passed to `compile(checkpointer=...)` (not: a `checkpointer` key in `10xgraph.json`, `InMemoryCheckpointer` in production)
- Long-term memory: `MemoryConfig` with `PgVectorStore` or `QdrantStore` (not: own vector code)
- Human approval: `interrupt()` and resume (not: a hand-written approval loop)
- MCP tools: `ToolNode(client=...)`, `mcp_auth=` for per-user servers (not: user or tenant arguments on MCP tools)
- Background work: `from tenxgraph_api.jobs import broker`, `10xgraph worker`, `10xgraph scheduler` (not: Celery, cron, `asyncio.create_task`)
- Unit tests: `TestAgent`, `QuickTest`, `MockToolRegistry`; `10xgraph test` (not: tests that call the real model)
- Evaluation: `10xgraph eval` with `*_eval.py` files in `evals/` (not: own scoring scripts)
- Logs, traces, metrics: `LOG_LEVEL`, the `observability` block in `10xgraph.json` (not: `print`, hand-wired OpenTelemetry)
- Rate limits: `cache_store.rate_limit` in `10xgraph.json` (not: custom middleware)
- Deploy: `10xgraph build --docker-compose --k8s` (not: a hand-written Dockerfile or manifests)

A task not in this list: look in https://10xgraph.com/llms.txt, and if there is no 10xGraph way, tell the user before you write code.

### Layout

```
graph/
  agent.py
  state.py
  prompts.py
  tools/<domain>.py
  agents/
  validators/
auth/
worker/tasks.py
tests/
evals/
10xgraph.json
.env.example
```

- `graph/agent.py` is wiring only: checkpointer, store, container, agent, `app = agent.compile(...)`. Tools, prompts, state and validators live in their own files.
- Tool signatures never carry a user, tenant or org id. A tool reads the verified caller from the injected `config` (`config["user"]`).
- `auth/`, `worker/`, `tests/` and `evals/` exist only when the feature is on; `init` creates them. `graph/agents/` is only for several agents.
- One graph per server process. No new top-level folders and no `src/`, `app/`, `api/`, `core/` or `services/`.
- Keep the file names `init` generated. Every new env var goes into `.env.example` in the same change. Tests mirror the source: `graph/tools/orders.py` is tested in `tests/test_tools_orders.py`.

### Decisions

- Agent: `ReactAgent`; `StructuredOutputAgent` for a fixed JSON shape; `RAGAgent` for documents; `SupervisorTeamAgent` or `SwarmAgent` only when the user asks for several agents.
- Auth: `"auth": "jwt"` with `JWT_SECRET_KEY` for tokens your app issues; a custom `BaseAuth` for API keys or a JWKS URL; `"auth": null` only for a local demo.
- Storage: `PgCheckpointer` and Redis in production; `SqliteCheckpointer` for one local process; `InMemoryCheckpointer` only for a quick try.

### Tuned defaults

- Pass `postgres_dsn` and let 10xGraph build the pool. Do not hand it a pool of your own.
- Keep the template `pool_config` and `WEB_CONCURRENCY`. When you raise workers or replicas, redo the connection math in `graph/agent.py` and tell the user.
- Keep a context manager (`MessageContextManager`) on every agent. Compile the graph once at import, never inside a request.
- Leave parallel tool calls on. Keep `recursion_limit` at 25 unless the normal path needs more.
- Never weaken a safety setting to silence an error (`ORIGINS="*"`, `LOG_LEVEL=DEBUG` in production, `fail_open`, strict checks off). Fix the cause and tell the user.

### Never

- Custom routes in the server, `uvicorn`, a hand-written Dockerfile or manifests.
- A `checkpointer` key in `10xgraph.json`; module globals for clients; `user_id` arguments on tools.
- Subclassing `ToolNode` or overriding private methods. Report a 10xGraph bug with a minimal repro instead of working around it.
- Reading, printing or committing `.env`. Secrets go in `.env`, never in `10xgraph.json` or code.
- Promises in comments or docs ("coming soon").

### Before you finish

Run `10xgraph test`, `10xgraph audit`, and `10xgraph dev` with a smoke check (a request to `/ping`). Update `.env.example` for every env var you added.

### Sources

Read the docs markdown, not GitHub source, unless you need to confirm a bug: `https://10xgraph.com/docs/<page>.md`. Index: https://10xgraph.com/llms.txt.
