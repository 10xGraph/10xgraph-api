# Performance and Tuning

Use this when you change pools, workers, replicas, the server process, context size or anything that affects latency or the Postgres connection count. The defaults are tuned; change one only for a reason you can state. Pages: https://10xgraph.com/docs/production/scaling.md, https://10xgraph.com/docs/production/where-the-time-goes.md, https://10xgraph.com/docs/integrations/postgres-and-redis.md.

## Postgres pools

- Pass `postgres_dsn` to `PgCheckpointer` and `dsn` to `PgVectorStore`. 10xGraph builds the pool with `command_timeout` 60 s (per query), `timeout` 30 s (per new connection) and no reset query on release.
- asyncpg by default sends `SELECT pg_advisory_unlock_all(); CLOSE ALL; UNLISTEN *; RESET ALL;` when a connection goes back to the pool: one extra round trip per release. A pool you pass in (`pg_pool=` for `PgCheckpointer`, `pool=` for `PgVectorStore`) keeps that reset.
- If you must share a pool, build it with a reset function that sends nothing (asyncpg 0.30.0 or later):

```python
async def keep_session(conn):
    """Send nothing when a connection goes back to the pool."""

pool = await asyncpg.create_pool(dsn, reset=keep_session)
checkpointer = PgCheckpointer(pg_pool=pool, redis_url=redis_url)
```

- If your own code uses the same pool and leaves session state behind (session-level `SET`, `LISTEN`, session advisory locks, open cursors), keep the full reset on a pool 10xGraph builds with `pool_config={"reset": None}`.
- Measured effect: with the reset skipped and one duplicate state read removed, Postgres transactions per run dropped from about 27 to 13. On a 1 CPU pod throughput did not change (CPU was the limit), but a Postgres shared by many replicas sees less load.
- `pool_config` keys go to `asyncpg.create_pool` (`min_size`, `max_size`, and so on), merged over the defaults.

## Connection math

Total connections = (checkpointer pool + store pool) x `WEB_CONCURRENCY` x replicas, plus worker pools and headroom. It must stay under Postgres `max_connections`.

- asyncpg's default when `min_size` and `max_size` are omitted is 10 and 10 per pool. With two pools, 2 Gunicorn workers and 2 replicas that can reach 80 connections before background workers, migrations and admin sessions.
- On Kubernetes with `--k8s` each replica runs one process, so the factor is replicas, not `WEB_CONCURRENCY x replicas`.
- The project template sets explicit `pool_config` sizes and `WEB_CONCURRENCY` in `.env.example`, with the math in a comment in `graph/agent.py`. Keep those numbers. When you raise workers or replicas, lower `max_size`, raise `max_connections`, or put a pooler (PgBouncer) in front, and tell the user.

## Redis pool and breaker

- `PgCheckpointer` requires Redis; Postgres is the source of truth and Redis caches the latest state per thread.
- The Redis pool built from `redis_url` is bounded: `max_connections` 50, a caller past the cap waits `timeout` 5 s for a free connection, `socket_connect_timeout` 5 s, `socket_timeout` 10 s, `health_check_interval` 30. Override keys with `redis_pool_config`.
- `redis_breaker_cooldown` (default 5.0 s): after a Redis connection failure every Redis call is skipped for that time and falls back to Postgres at once. `0` disables it.
- `cache_ttl` (default 86400 s) is the Redis cache lifetime. `state_history_limit` (default 20) is the number of state snapshots kept per thread, pruned on each durable write; messages are not pruned.

## Workers, replicas and the process model

- `WEB_CONCURRENCY` is the Gunicorn worker count. It is unset by default, which means one worker; the generated Dockerfile sets `2`. Override at deploy time (`-e WEB_CONCURRENCY=8`). It does not apply to the `--k8s` image.
- VM, Docker, Docker Compose: `10xgraph build` generates Gunicorn with `TenxGraphUvicornWorker`, a 600 s graceful timeout and a 660 s worker timeout (agent runs can last minutes).
- Kubernetes: `10xgraph build --k8s` runs one Uvicorn process per pod through `python -m tenxgraph_api.src.app.serve`, with the same SIGTERM drain as the Gunicorn image. Scale with replicas, not workers. Do not start the server with plain `uvicorn ...:app`: readiness turns 503 late and cut streams get no final chunk. Use `10xgraph dev` locally and the generated image to deploy.
- `TENXGRAPH_GRACEFUL_SHUTDOWN_SECONDS` (default 540) is the drain deadline; keep it below the Gunicorn graceful timeout.
- Measured on a 1 CPU, 2 GB pod: about 100 concurrent runs per CPU, one Gunicorn worker per CPU; throughput stopped at about 40 requests per second from about 300 users because the CPU was full. Gunicorn, Uvicorn, Granian and Hypercorn gave the same throughput within noise; Granian and Hypercorn are not recommended (more memory, no drain). Add replicas for more users and autoscale on concurrent runs or latency, not CPU alone. Load-test your own graph.
- Without a shared cache store (Redis) the run locks, per-user run caps, rate limits and token revocation are per process. Set `cache_store.type` to `redis` for any multi-worker deployment.

## Event loop and HTTP parser

`10xgraph-api` installs `uvloop` and `httptools`; the `auto` settings use them. On the 1 CPU pod they raised peak throughput from about 36 to 41 requests per second and cut the added time at 100 users from about 1.0 s to 0.2 s. Opt out with `TENXGRAPH_LOOP=asyncio` and `TENXGRAPH_HTTP=h11`; values are `auto`, `asyncio`, `uvloop` and `auto`, `h11`, `httptools`, case-insensitive. Any other value refuses to start. This applies to `10xgraph dev`, the Gunicorn image and the `--k8s` image. uvloop is skipped on Windows, Cygwin and PyPy.

## Agent-level latency

- **Context manager.** Keep `MessageContextManager(max_messages=20, remove_tool_msgs=True)` (or another) on every agent. Without one, every message is sent every turn and latency and cost grow with the thread.
- **Compile once** at import in `graph/agent.py`. The server loads the graph once; never build or compile inside a request, a tool or a task.
- **Parallel tools.** When the model asks for several tools in one turn they run in parallel, up to `runs.max_parallel_tool_calls` (10 by default). Do not tell the model to call one tool at a time unless the tools depend on each other.
- **Streaming.** Use `client.stream()` (or `wsStream`) for long answers so the user sees tokens as they arrive. Invoke waits for the whole run.
- **`recursion_limit`** is 25 by default and is the only per-run cap. Keep it unless the normal path needs more. The server caps what a request may send with `runs.max_recursion_limit` (default 100).
- **Publishers.** For broker publishers, raise `queue_size` (and `batch_size`) so events are not dropped under load.

## Measured numbers and their setup

From https://10xgraph.com/docs/production/where-the-time-goes.md. Overhead is request latency minus the nominal floor.

- **Setup:** a mock model (two calls of 2.0 s per request) and one tool call of 0.3 s, so the floor is 4.30 s. One Uvicorn process limited to 1 CPU and 2 GiB, `MODE=production`, JWT auth with a tenant claim and roles, `PgCheckpointer` with Redis, a Redis cache store with rate limit and token revocation, one `RabbitMQPublisher`, the audit log and Prometheus metrics on. Closed loop, a new thread per request, `/v1/graph/invoke` only. Postgres 16, Redis 7.4, RabbitMQ and the load generator ran on the same host as the API. 30 s per load level, 2026-11-28, on a code state before the 1.1 version bump.
- **Result:** the median overhead is 96 ms at 10 users and 188 ms at 100 users (178 ms and 1,387 ms at p99). Medians are noisy up to 150 users; read them as a range. From 200 users the single CPU is the limit and overhead climbs (1,117 ms median at 200 users).
- **Biggest stage:** saving checkpoints to Postgres, 4 saves per request, 35 ms of the 96 ms median at 10 users. Auth and the rate limit are about 2 ms and 1 ms.
- **Limits:** a mock model (no provider latency, no token streaming), one machine, invoke only, one graph with two model calls and one tool call (more steps pay the per-step costs more often), a new thread per request. Load-test your own graph, model and infrastructure before you size anything.
