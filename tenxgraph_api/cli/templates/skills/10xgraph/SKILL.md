---
name: 10xgraph
description: >-
  The 10xGraph playbook. Load it for ANY task in a project built on 10xGraph (10xgraph,
  10xgraph-api, 10xgraph-client): a project with `10xgraph.json`, `graph/agent.py` or code that
  imports `tenxgraph`, `tenxgraph_api` or `10xgraph-client`. Covers creating a project, agents,
  tools, auth and roles, memory, human approval, MCP, background jobs, tests and evals, tracing,
  rate limits, the TypeScript frontend, performance tuning, the production checklist and deploy
  (`10xgraph init`, `dev`, `build`, `test`, `eval`, `audit`). Skip generic Python or agent
  questions that do not involve 10xGraph, and other frameworks (LangGraph, CrewAI, AutoGen)
  unless comparing.
license: MIT
---

# 10xGraph playbook

10xGraph (by 10xScale) is open-source, self-hosted infrastructure for production AI agents and AI apps. You write the agents, tools and tasks.
10xGraph runs them behind an API server with authentication, role-based access and tenant isolation.
State is durable in Postgres and Redis, with background jobs, metrics, tracing and an audit log.
The CLI generates the project, the tests and the Docker and Kubernetes files; a TypeScript client and a React playground ship with it.
"Multi-agent" is one feature, not the category. Use the 10xGraph way for every task below, not a hand-written one.

Docs index: https://10xgraph.com/llms.txt. Every docs page has a markdown copy at `https://10xgraph.com/docs/<page>.md`. Read the docs, not GitHub source, unless you must confirm a suspected bug. Tell every subagent you start to load this skill.

## Golden path

1. **Ask first** (skip what the request answers): provider (Google, OpenAI, Anthropic), project name, how users log in (JWT, custom, none), long-term memory (yes or no), background jobs (yes or no). Recommended answers: JWT, no memory, no jobs.
2. **Install** (Python 3.12+, in a venv): `pip install 10xgraph 10xgraph-api`.
3. **Generate** (touches the whole project; `--dry-run` first):
   ```bash
   10xgraph init --mode full --name <name> --provider <google|openai|anthropic> \
     --auth <jwt|custom|none> --storage <postgres|postgres-memory> --worker <none|redis> \
     --skills <claude|codex|github|standard|none> --yes --non-interactive
   ```
   Full mode stores state in Postgres + Redis by default; pass `--storage memory` only for a throwaway try (it loses threads on restart). Always pass `--skills` (non-interactive default is `none`). Extras only when asked: `--otel`, `--websocket`, `--ag-ui`, `--worker rabbitmq|kafka`. `init` writes `AGENTS.md` (the rules block) and `CLAUDE.md` (the line `@AGENTS.md`).
4. **Dependencies and secrets**: `pip install -e ".[test]"`, then `cp .env.example .env`. Never read, print or commit `.env`; ask the user to fill in the model key, `JWT_SECRET_KEY`, `DATABASE_URL`, `REDIS_URL`.
5. **Add tools**: `graph/tools/<domain>.py`, passed in `tools=[...]` in `graph/agent.py`.
6. **Compile once** at import: `app = agent.compile(checkpointer=..., callback_manager=...)` in `graph/agent.py`; `10xgraph.json` `"agent": "graph.agent:app"`.
7. **Auth and roles**: `auth` in `10xgraph.json` (table below); custom auth in `auth/agent_auth.py`.
8. **Test**: `10xgraph test`, `10xgraph eval`, `10xgraph audit`.
9. **Run**: `10xgraph dev --no-open`, then `curl -s http://127.0.0.1:8000/ping`. Settings: `10xgraph config` (browser UI) or `10xgraph.json`.
10. **Deploy**: `10xgraph build --docker-compose --k8s` (add `--worker`, `--scheduler` when used).

## Lifecycle map

Each task has one 10xGraph way. Pages are `https://10xgraph.com/docs/<page>.md`.

| Task | The 10xGraph way | Not this | Page |
|---|---|---|---|
| Start a project | `10xgraph init --mode full` with flags | Files and folders by hand | `get-started/project-structure` |
| Add an agent | A prebuilt agent in `graph/agent.py` | A hand-written loop | `guides/prebuilt-agents` |
| Add a tool | Typed function with a docstring in `graph/tools/<domain>.py` | Tools in `agent.py`, classes wrapping `ToolNode` | `guides/use-tool-decorator` |
| Data access, logic | In the tool module; shared clients bound in InjectQ | Module globals, a `services/` package | `guides/use-dependency-injection` |
| Settings | `10xgraph config` or `10xgraph.json` | Hard-coded settings, a second config file | `server/configure` |
| Run locally | `10xgraph dev` | `uvicorn`, a hand-written FastAPI app | `server/run-the-server` |
| Call the agent | `TenxGraphClient` or the documented REST and WebSocket routes | Raw `fetch` to guessed URLs | `client/create-client` |
| Endpoint the server lacks | Tell the user custom endpoints are not supported; use an existing route (a tool, `/v1/tasks`, the store or file routes) if one fits | Mounting routes, a second FastAPI app | `server/index` |
| Authentication | `"auth": "jwt"` | Custom `BaseAuth` for normal JWT | `server/auth` |
| Roles and access | `roles`, `default_role`, `roles_claim`, `tenant_claims` | Checks in routes, `user_id` arguments on tools | `guides/authorization-scopes` |
| Tools that act | `ToolGuard` (1.1 release candidate) | `if role == "admin"` in the tool | `security/zero-trust-agents` |
| Conversation state | `PgCheckpointer` in `compile(checkpointer=...)` | A `checkpointer` key in `10xgraph.json` (refuses to boot), in-memory in production | `guides/set-up-checkpointing` |
| Long-term memory | `MemoryConfig` with `PgVectorStore` or `QdrantStore` | Own vector code | `guides/use-pgvector-store` |
| Files and media | The media store and `/v1/files` | Own file storage | `guides/send-media` |
| Human approval | `interrupt()` and resume, or `ToolGuard(approval=...)` | A hand-written approval loop | `guides/add-human-approval` |
| MCP tools | `ToolNode(client=...)`, `mcp_auth=` per user | Own MCP client, user arguments on MCP tools | `guides/use-mcp` |
| Several models | `model_registry` and `config={"model": name}` | Several graphs, `if` on the model name | `reference/python/agent` |
| Background jobs | `broker` in `worker/tasks.py`; `10xgraph worker`, `scheduler` | Celery, cron, `asyncio.create_task` | `guides/run-background-tasks` |
| Unit tests | `TestAgent`, `QuickTest`, `MockToolRegistry`; `10xgraph test` | Tests that call the real model | `testing/unit-tests` |
| Evaluation | `10xgraph eval`, `*_eval.py` in `evals/` | Own scoring scripts | `testing/run-evals` |
| Environment check | `10xgraph audit` | Guessing versions | `reference/api-cli/commands` |
| Logs | `LOG_LEVEL` | `print`, own logging setup | `server/observability` |
| Traces, metrics | `observability` block, Prometheus metrics, audit log | Hand-wired OpenTelemetry | `guides/send-traces` |
| Rate limits | `cache_store.rate_limit` | Custom middleware | `server/rate-limiting` |
| Injection checks | Validators in `graph/validators/` on the `CallbackManager` | String checks in tools | `guides/protect-against-prompt-injection` |
| Deploy | `10xgraph build` | Hand-written Dockerfile or manifests | `server/deploy` |

### Agent with tools and durable state

```python
# graph/agent.py (wiring only)
import os
from injectq import InjectQ
from tenxgraph.core.state import MessageContextManager
from tenxgraph.prebuilt.agent import ReactAgent
from tenxgraph.storage.checkpointer import PgCheckpointer
from graph.prompts import SYSTEM_PROMPT
from graph.tools.orders import get_order, list_orders
from graph.validators.manager import callback_manager

checkpointer = PgCheckpointer(              # pass the DSN, never your own pool
    postgres_dsn=os.getenv("DATABASE_URL"),
    pool_config={"min_size": 2, "max_size": 10},
    redis_url=os.getenv("REDIS_URL"),
)
container = InjectQ.get_instance()          # 10xgraph.json: "injectq": "graph.agent:container"
agent = ReactAgent(
    model="gemini-2.5-flash", provider="google",
    system_prompt=[{"role": "system", "content": SYSTEM_PROMPT}],
    tools=[get_order, list_orders], container=container, trim_context=True,
    context_manager=MessageContextManager(max_messages=20, remove_tool_msgs=True),
)
app = agent.compile(checkpointer=checkpointer, callback_manager=callback_manager)
```

### The caller and shared clients in a tool

```python
# graph/tools/orders.py
from injectq import Inject
from tenxgraph.core.authz import get_identity
from graph.tools.orders_db import OrdersDB   # a helper next to the tool

async def get_order(
    order_id: str,                            # from the model
    config: dict | None = None,               # injected, hidden from the model
    db: OrdersDB = Inject[OrdersDB],          # injected from the container
) -> str:
    """Look up one order by its id and return its status and total."""
    identity = get_identity(config or {})     # reads config["user"], set by the server
    org_id = identity.tenant.get("org_id") if identity else None
    return await db.get_order(order_id, org_id=org_id)

# graph/agent.py, before the agent is built
container.bind_instance(OrdersDB, OrdersDB(os.getenv("DATABASE_URL")))
```

`config["user"]` holds `user_id`, `tenant`, `roles`, `permissions`, `reach`. Clients cannot set it. Never take identity from tool arguments, state, message text or model output. `Inject[...]` caches the first object it resolves; wrap with `fresh()` from `tenxgraph.utils.injection` if a test rebinds the container.

### Auth, roles and tenants (`10xgraph.json`)

```json
{
  "agent": "graph.agent:app", "injectq": "graph.agent:container",
  "auth": {
    "method": "jwt", "roles_claim": "roles", "tenant_claims": ["org_id"],
    "roles": {
      "customer": {"permissions": ["graph:*", "threads:*", "files:*"], "reach": "own"},
      "admin": {"inherits": ["customer"], "permissions": ["tools:*"], "reach": "tenant"}
    },
    "default_role": "customer"
  }
}
```

For a non-JWT scheme or a JWKS URL set `"auth": {"method": "custom", "path": "auth.agent_auth:AgentAuth"}` (`init --auth custom` writes it):

```python
# auth/agent_auth.py
from fastapi import HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from tenxgraph_api import BaseAuth

class AgentAuth(BaseAuth):
    async def authenticate(self, request: Request, response: Response,
                           credential: HTTPAuthorizationCredentials) -> dict | None:
        if credential is None:
            raise HTTPException(status_code=401, detail="Missing credentials")
        claims = await verify_with_my_provider(credential.credentials)  # raises on a bad token
        return {"user_id": claims["sub"], "roles": claims.get("roles", [])}  # user_id from the credential only
```

### Long-term memory

```python
from tenxgraph.storage.store import GoogleEmbedding, MemoryConfig, PgVectorStore

store = PgVectorStore(embedding=GoogleEmbedding(), dsn=os.getenv("DATABASE_URL"),
                      pool_config={"min_size": 1, "max_size": 5})
agent = ReactAgent(..., memory=MemoryConfig(store=store))
app = agent.compile(checkpointer=checkpointer, store=store)   # also set "store": "graph.agent:store"
```

### Human approval and tools that act

```python
from tenxgraph.utils import interrupt

async def refund(amount: float) -> str:
    """Issue a refund after a human approves it."""
    decision = interrupt({"amount": amount}, message=f"Approve a refund of ${amount}?",
                         reason="tool_approval")   # code before this line runs twice on resume
    if not decision or not decision.get("approved"):
        return "Refund declined."
    return await issue_refund(amount)              # side effects only after the pause
```

Resume the same `thread_id` with `await app.ainvoke({"resume": {"approved": True}}, config={"thread_id": tid})`. Over the API send `resume` instead of `messages` to `/v1/graph/invoke`. Only the thread owner can resume.

`ToolGuard` (10xGraph 1.1, release candidate: `pip install --pre 10xgraph 10xgraph-api`; do not switch versions on your own, tell the user it exists) checks every tool call against the caller's permissions:

```python
# graph/validators/manager.py
from tenxgraph.core.graph import ToolGuard
ToolGuard(permissions={"refund": "tools:refund"}, approval={"refund"}, strict=True
          ).register(callback_manager)   # grant tools:<name> through roles in 10xgraph.json
```

Tools may run more than once after a crash or retry: give every tool that changes data an idempotency key.

### MCP and several models

```python
from fastmcp import Client
from tenxgraph.core.graph.tool_node import MCPAuthContext

async def my_auth(ctx: MCPAuthContext) -> dict[str, str]:     # runs before every MCP call
    return {"Authorization": f"Bearer {await token_for(ctx.identity)}"}

ReactAgent(model="openai", client=Client("https://tools.internal/mcp"), mcp_auth=my_auth,
           model_registry={"openai": {"model": "gpt-5-mini"},
                           "gemini": {"model": "gemini-2.5-flash"}})   # run with config={"model": "gemini"}
```

`pass_user_info_to_mcp=True` sends unsigned metadata the server cannot verify; use it only for a trusted internal server. Never add user or tenant arguments to MCP tools. The registry is the allowlist; an unknown name is a 422.

### Background jobs (`worker/tasks.py`)

```python
from typing import Annotated
from injectq.integrations.taskiq import InjectTaskiq
from taskiq import TaskiqDepends
from tenxgraph.core.graph import CompiledGraph
from tenxgraph.core.state import Message
from tenxgraph_api.jobs import TaskContext, broker

@broker.task(task_name="summarize_thread", http=True)   # POST /v1/tasks/summarize_thread
async def summarize_thread(
    thread_id: str,                                      # set by the caller
    config: dict,                                        # filled by the server: user_id, user, task_id
    ctx: Annotated[TaskContext, TaskiqDepends()],
    graph: Annotated[CompiledGraph, InjectTaskiq(CompiledGraph)],
) -> dict:
    if await ctx.cancelled():                            # a running task stops only if it checks
        return {"cancelled": True}
    await graph.ainvoke({"messages": [Message.text_message("Summarize this thread.")]},
                        config={**config, "thread_id": thread_id})
    return {"task_id": ctx.task_id}

@broker.task(schedule=[{"cron": "0 2 * * *"}])          # sent by `10xgraph scheduler`: run exactly one
async def nightly_cleanup() -> None: ...
```

### Tests, evals and the frontend call

```python
# tests/test_graph_flow.py (no real model calls)
import pytest
from tenxgraph.qa.testing import QuickTest

@pytest.mark.asyncio
async def test_order_lookup():
    result = await QuickTest.with_tools(query="Where is order 1042?", response="It shipped.",
                                        tools=["get_order"], tool_responses={"get_order": "shipped"})
    result.assert_tool_called("get_order")
    result.assert_contains("shipped")
```

```python
# evals/orders_eval.py (found by `10xgraph eval`: *_eval.py or eval_*.py)
from tenxgraph.qa.evaluation import EvalSet, EvalSetBuilder
from tenxgraph.qa.evaluation.config.presets import EvalPresets

def get_eval_config(): return EvalPresets.tool_usage(threshold=0.6)
def get_eval_set() -> EvalSet:
    return (EvalSetBuilder(name="orders")
            .add_tool_test(query="Where is order 1042?", tool_name="get_order",
                           tool_args={"order_id": "1042"}, expected_response="It shipped.",
                           case_id="order_1042").build())
```

```ts
import { Message, TenxGraphClient } from '10xgraph-client';
const client = new TenxGraphClient({ baseUrl: 'http://localhost:8000', auth: { type: 'bearer', token: userToken } });
const result = await client.invoke([Message.text_message('Where is order 1042?')]);
```

The server accepts only `user` messages from a client; the system prompt lives in the agent. Keep `result.thread_id` and send it back in `config` to continue.

### Observability, rate limits and deploy (`10xgraph.json`)

```json
{
  "observability": {"level": "standard", "user_id_mode": "hash",
                    "phoenix": {"enabled": true, "project": "my-agent"},
                    "otlp": {"enabled": true, "endpoint": "http://collector:4318"}},
  "cache_store": {"type": "redis",
                  "rate_limit": {"enabled": true, "requests": 100, "window": 60, "by": "user", "fail_open": false},
                  "token_revocation": true}
}
```

Backend keys (`LOGFIRE_TOKEN`, `LANGSMITH_API_KEY`, `PHOENIX_API_KEY`, OTLP headers) stay in `.env`. Deploy: `10xgraph build --docker-compose --k8s [--worker] [--scheduler]`.

## Layout contract

```
<project>/  10xgraph.json  .env.example  .env  pyproject.toml  AGENTS.md  CLAUDE.md
  graph/  agent.py  state.py  prompts.py  tools/<domain>.py  agents/  validators/ (validators.py lifecycle.py manager.py)
  auth/agent_auth.py (only --auth custom)   worker/tasks.py (only --worker)
  tests/ (only --tests)   evals/ (only --evals)
```

1. `graph/agent.py` is wiring only. Reason: a short file is read on every change; tools, prompts, state and validators change at different speeds.
2. No user, tenant or org id in a tool signature. Reason: the model fills every visible argument, so it could ask for another user's data. Read the caller from `config`.
3. No `services/` folder. Data access lives in the tool module or a helper beside it. Shared clients are created once in `graph/agent.py`, bound in InjectQ and injected. Reason: a module global cannot be replaced in tests and is built at import in every process.
4. Optional folders exist only when the feature is on; `init` creates them. To add one later, run the matching `init` option in a scratch folder and copy the shape. Reason: one shape makes every project maintainable.
5. One graph per server process (`agent` points to one `app`). Several agents go inside one graph (`graph/agents/` plus a multi-agent class). Reason: the server loads one graph and one container.
6. No new top-level folders, no `src/`, `app/`, `api/`, `core/`, `services/` unless the user asks.
7. Config in `10xgraph.json` and `.env`; every new env var goes into `.env.example` in the same change. Secrets never in `10xgraph.json` or code.
8. Keep the generated file names (imports depend on them). Generated deploy files come from `10xgraph build`; re-run it with flags instead of editing them.
9. Tests mirror source: `graph/tools/orders.py` is tested in `tests/test_tools_orders.py`.

## Decision tables

**Agent** (all in `tenxgraph.prebuilt.agent`; do not add routers, handoffs or guard nodes nobody asked for):

| The user wants | Use | Why |
|---|---|---|
| Tool-calling assistant (default) | `ReactAgent` | Smallest graph that works |
| Fixed JSON output | `StructuredOutputAgent` | Pydantic schema is enforced |
| Answers from documents | `RAGAgent` + `PgVectorStore` or `QdrantStore` | Retrieval built in |
| Long task that needs a plan | `PlanActReflectAgent` | Only when a plan helps |
| Specialists with one in charge | `SupervisorTeamAgent` | Only if asked |
| Agents hand over the chat | `SwarmAgent` | Only if asked |
| Voice in and out | `AudioAgent` | Realtime |
| Nothing fits | `StateGraph` with `Agent`, `ToolNode`, `AgentState` | Say why before you write it |

**Auth:** tokens your app issues: `"auth": "jwt"` with `JWT_SECRET_KEY` (32+ chars, HS256). Identity provider with a known public key (RS, ES, PS): `"jwt"` with `JWT_ALGORITHM` and the key in `JWT_SECRET_KEY` (`JWT_SECRET_KEYS` and `kid` to rotate; `JWT_ISSUER`, `JWT_AUDIENCE`). JWKS URL (not built in) or non-JWT (API keys, session cookie, proxy headers): custom `BaseAuth`. Local demo: `"auth": null`, never exposed. Always: `user_id` comes from the verified token, roles from `roles_claim` and `default_role`, tenancy from `tenant_claims`.

**Storage:** production state `PgCheckpointer(postgres_dsn=..., redis_url=...)`; one local process `SqliteCheckpointer`; quick try `InMemoryCheckpointer` (lost on restart, never in production). Long-term memory `MemoryConfig` + `PgVectorStore` (same Postgres) or `QdrantStore`. Rate limits, run locks and token revocation across replicas: `"cache_store": {"type": "redis"}`.

## Connect the frontend

Ask once, after the backend works: how will the frontend talk to the agent?

| Choice | When |
|---|---|
| `10xgraph-client` REST and stream (`invoke`, `stream`), the default | Turn-based chat in a web, Node or mobile app; works through every proxy |
| `10xgraph-client` WebSocket (`wsStream`) | Remote tools (location, clipboard, local files), one connection for many runs, or realtime voice (`/v1/graph/live`) |
| An AG-UI SDK such as `@ag-ui/client` | The frontend is already built on AG-UI |
| Another backend service | `10xgraph-client` from Node, or the REST routes |

Setup: `npm install 10xgraph-client`; the user's bearer token from your app's login, never a server secret. WebSocket: add the `websocket` extra to `10xgraph-api` in `pyproject.toml`, reinstall, set `"websocket": {"enabled": true}`; the browser sends the token in the `10xgraph-bearer` subprotocol, never in the URL. Remote tools: declare them in `remote_tools` in `10xgraph.json`, register handlers with `registerToolHandler`, validate arguments (they are model output), keep business data in server tools. AG-UI: add the `ag-ui` extra, set `"ag_ui": {"enabled": true}`, endpoint `POST /v1/ag-ui`; keep `allow_client_tools` false unless needed. Always set `ORIGINS` to the frontend origin (never `*`) and add it to `.env.example`. Do not write your own `fetch` wrapper, SSE parser or socket protocol. Pages: `client/create-client`, `client/stream-responses`, `client/remote-tools`, `client/secure-your-frontend`, `server/websockets`, `server/ag-ui`.

## Production checklist

Walk it with the user (`server/production-checklist`):
- auth on; `JWT_SECRET_KEY` 32+ characters; `MODE=production`
- `PgCheckpointer` and Redis; `REDIS_URL` set before more than one worker
- `ORIGINS` and `ALLOWED_HOST` set (never `*`); docs paths off
- rate limit on; token revocation where needed
- `ToolGuard` on every tool that acts; idempotency keys on tools with side effects
- prompt-injection validators registered
- `LOG_LEVEL=INFO`; a tracing backend in `observability`
- `10xgraph audit` passes; deploy files from `10xgraph build`; exactly one scheduler

What the framework enforces versus what the app owns: `production/shared-responsibility`.

## Tuned defaults: keep them

Measured overhead is 96 to 188 ms per request at the median (10 to 100 users, a ReAct agent with two AI calls and one tool call). That holds only with the defaults. Details: `references/performance-and-tuning.md`.

| # | Rule | Reason |
|---|---|---|
| 1 | Pass `postgres_dsn` (or `dsn` to `PgVectorStore`); never your own pool | A pool you build keeps asyncpg's full reset, one extra round trip per release |
| 2 | Keep the template `pool_config` and `WEB_CONCURRENCY`; after raising workers or replicas redo `(checkpointer pool + store pool) x WEB_CONCURRENCY x replicas` under Postgres `max_connections` | Exhausting Postgres takes every worker down |
| 3 | No in-memory or SQLite state with several workers | State is per process |
| 4 | Never weaken a safety setting to silence an error: `STRICT_PRODUCTION_CHECKS=false`, `ORIGINS="*"`, docs paths on, `fail_open: true`, `enforce_user_isolation=False`, `LOG_REDACT_SECRETS=false`, `LOG_LEVEL=DEBUG` in production | Fix the cause, tell the user |
| 5 | A context manager on every agent | Without one every message is sent every turn; latency and cost grow |
| 6 | Compile once at import, never in a request, tool or task | Compiling is slow and per call |
| 7 | Leave parallel tool calls on (`runs.max_parallel_tool_calls`, 10) | Do not tell the model to call one tool at a time unless tools depend on each other |
| 8 | `recursion_limit` stays 25 unless the normal path needs more | It is the only per-run cap; no token or cost budgets |

## Logging and latency

INFO writes about two lines per run (`Graph run started`, `Graph run ended`) plus startup. DEBUG shows every step, including message text and tool arguments: treat DEBUG logs as personal data and never use DEBUG in production. `LOG_REDACT_SECRETS` stays true. `observability.user_id_mode` (`raw`, `hash`, `mask`) controls the user id in traces. Loggers are `tenxgraph.*` and `tenxgraph_api.*`. For latency: compile once, keep tools parallel, stream long answers, bound the context. Where the time goes: `production/where-the-time-goes`; scaling: `production/scaling`.

## Testing

No real model calls in unit tests: `TestAgent`, `QuickTest`, `MockToolRegistry`, `MockMCPClient` from `tenxgraph.qa.testing`. `10xgraph test` runs pytest and reads `test` in `10xgraph.json`; `10xgraph eval` reads `evaluation` and writes JSON and HTML reports. `tests/conftest.py` sets env defaults so the graph imports without real services.

## When something is missing

1. Look in https://10xgraph.com/llms.txt for the 10xGraph way. 2. If there is none, tell the user before you write anything. 3. Write the simplest code inside the layout. Never patch the framework from the app, subclass `ToolNode` or override private methods; report a bug with a minimal repro (https://github.com/10xGraph/10xGraph/issues for core, https://github.com/10xGraph/10xgraph-api/issues for the server and CLI). Never write promises in code or docs.

## Local conventions

- Every persisted interaction carries `config.thread_id`. Tools need docstrings and type annotations; injectable parameters (`state`, `config`, `tool_call_id`) are hidden from the model.
- Add audit or side effects with a `GraphLifecycleHook` on the `CallbackManager`, not by wrapping `ainvoke()` or `astream()`.
- Provider is detected from the model name; `base_url` for OpenAI-compatible APIs. Provider keywords go to `Agent(...)` as SDK names (details in `references/providers-and-adapters.md`).
- Use the published names `10xgraph`, `10xgraph-api`, `10xgraph-client` in user-facing text.

## Reference index

Paths are relative to this skill's directory. Open the file before you change that area.

- `references/architecture.md`: package flow and design rules
- `references/agents-and-tools.md`: `Agent` options, reasoning, retry, fallback, `model_registry`, `output_schema`
- `references/prebuilt-agents-and-tools.md`: prebuilt agents, tools, MCP and `mcp_auth`
- `references/state-graph.md`: custom `StateGraph`, nodes, edges, compile, interrupts
- `references/state-and-messages.md`: state, messages, content blocks
- `references/checkpointing-and-threads.md`: checkpointers, threads, tool ledger
- `references/dependency-injection.md`: InjectQ, `Inject[...]`, `10xgraph.json` wiring
- `references/media-and-files.md`: multimodal input and media stores
- `references/memory-and-store.md`: `MemoryConfig`, `PgVectorStore`, `QdrantStore`, tenant columns
- `references/streaming.md`: `StreamChunk`, SSE, granularity
- `references/stream-emitter.md`: tool progress updates
- `references/callbacks-and-command.md`: hooks, validators, runtime jumps
- `references/security-and-validators.md`: prompt-injection validators
- `references/publishers-and-runtime-protocols.md`: event publishers, adapters
- `references/context-id-background.md`: context managers, ID generation, background tasks
- `references/providers-and-adapters.md`: provider settings, Anthropic caching
- `references/realtime.md`: `AudioAgent`, voice, WebSocket bridge
- `references/cli-commands.md`: every CLI command, `init` flags, generated files
- `references/api-configuration.md`: every `10xgraph.json` key
- `references/auth-and-authorization.md`: auth, roles, reach, custom `BaseAuth`
- `references/api-settings-and-middleware.md`: env vars, CORS, limits, headers
- `references/rate-limiting.md`: backends, headers, custom backend
- `references/rest-api-and-errors.md`: routes and error behavior
- `references/id-and-thread-name-generators.md`: Snowflake IDs, thread names
- `references/production-runtime.md`: serving, workers, Docker, environment
- `references/performance-and-tuning.md`: pools, connection math, workers, event loop, measured numbers
- `references/api-client.md`: TypeScript client surface
- `references/remote-tools.md`: browser and device tools
- `references/client-auth-and-errors.md`: client auth helpers, errors
- `references/client-messages-invoke-stream.md`: messages, `invoke`, `stream`
- `references/client-threads-memory-files.md`: client thread, memory, file APIs
- `references/unit-testing.md`: `TestAgent`, `QuickTest`, `MockToolRegistry`
- `references/evaluation.md`: `EvalSet`, criteria, `AgentEvaluator`, simulators
- `references/testing-and-evaluation.md`: testing helpers overview
