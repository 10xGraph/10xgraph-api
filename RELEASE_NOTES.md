# 10xgraph-api 1.1.0rc1

The first release candidate of `10xgraph-api` 1.1, the API server and CLI of 10xGraph. It turns a
10xGraph graph into a production FastAPI service. Install it with `--pre`; a plain
`pip install 10xgraph-api` keeps 1.0.x.

```bash
pip install --pre "10xgraph==1.1.0rc1" "10xgraph-api==1.1.0rc1"
```

Requires `10xgraph>=1.1.0rc1,<2.0`. Python 3.12 to 3.15. The full list of changes is in
[CHANGELOG.md](https://github.com/10xGraph/10xgraph-api/blob/main/CHANGELOG.md), and the upgrade
steps are in the [upgrade guide](https://10xgraph.com/docs/project/upgrade-to-1.1).

## Highlights

- **Background jobs you can run in production.** One scheduler at a time (a Redis lease), stricter
  schedules, `worker.retries` that means retries, capped redeliveries, a Redis stream worker that
  survives a Redis restart, the jobs worker writing the audit log, and visible runs of HTTP
  schedules.
- **Faster server.** uvloop and httptools by default (`TENXGRAPH_LOOP` and `TENXGRAPH_HTTP` to opt
  out), and `10xgraph build --k8s` runs one uvicorn process per pod.
- **Tool permissions.** A `tools` resource in roles and tokens for core's `ToolGuard`, and tool
  calls in the audit log.
- **Memory provenance in the store API.** The server sets `origin` on memories written through
  `/v1/store`, and `memory_cleanup` removes expired memories.
- **Personal data controls.** `observability.user_id_mode` also covers logs and Sentry, message
  text is logged only at `DEBUG`, `LOG_REDACT_SECRETS` masks secrets in every log line, and Sentry
  gets the same redaction.
- **Logging you can follow.** One `Started:` line with the settings in force, one run-end line
  with status and duration; DEBUG shows each request's path through the server.

## Before you upgrade

- **Removed:** the `10xgraph revoke` command, and the `checkpointer` key in `10xgraph.json` (a
  config that still has it refuses to boot; pass the checkpointer to `compile(checkpointer=...)`).
- **Auth method `jwt` without a verification key refuses to boot.** Set `JWT_SECRET_KEY` or
  `JWT_SECRET_KEYS`.
- **Behaviour changes** are marked in the CHANGELOG. The main ones: the scheduler no longer runs
  schedules at start, stricter schedule validation and at most 100 schedules per user, a task call
  that does not fit the task's signature answers 422, a result that cannot be saved fails the task,
  jobs keys carry `REDIS_KEY_PREFIX`, and the logging levels.
- Requires `injectq>=0.7.0,<0.8`.

## Verify this release

The wheel and sdist are published from GitHub Actions with PyPI trusted publishing and carry
attestations. An SPDX SBOM is attached to this GitHub release.

```bash
gh attestation verify 10xgraph_api-1.1.0rc1-py3-none-any.whl --repo 10xGraph/10xgraph-api
```

Please report problems at https://github.com/10xGraph/10xgraph-api/issues before the 1.1.0 release.
