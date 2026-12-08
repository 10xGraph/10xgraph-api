# 10xgraph-api 1.1.0rc3

The third release candidate of `10xgraph-api` 1.1, the API server and CLI of 10xGraph. It turns a
10xGraph graph into a production FastAPI service. Install it with `--pre`; a plain
`pip install 10xgraph-api` keeps 1.0.x.

```bash
pip install --pre "10xgraph==1.1.0rc2" "10xgraph-api==1.1.0rc3"
```

Requires `10xgraph>=1.1.0rc2,<2.0`. Python 3.12 to 3.15. The 1.1 highlights and the upgrade
warnings are in the 1.1.0rc1 release notes. The full list of changes is in
[CHANGELOG.md](https://github.com/10xGraph/10xgraph-api/blob/main/CHANGELOG.md), and the upgrade
steps are in the [upgrade guide](https://10xgraph.com/docs/project/upgrade-to-1.1).

## Changes since 1.1.0rc1

### In 1.1.0rc2

- `10xgraph init --skills claude|codex|github|standard|none` installs the 10xGraph skill during
  init, and `10xgraph skills --agent standard` installs it for agents that follow the open
  standard (Codex, Antigravity, Gemini CLI and others).
- `10xgraph init` writes `AGENTS.md` with the full rules block and `CLAUDE.md` with the line
  `@AGENTS.md`. The rules block and `SKILL.md` are rewritten, and there is a new
  `performance-and-tuning` reference.
- Production template: prompts in `graph/prompts.py`, an explicit `pool_config` and
  `WEB_CONCURRENCY`, and `validators/lifecyle.py` renamed to `lifecycle.py`.

### In 1.1.0rc3

- `GET /v1/graph` keeps conditional edges in a new `conditional_edges` list. This needs
  `10xgraph>=1.1.0rc2`.
- `10xgraph init --mode full` defaults storage to Postgres + Redis. Pass `--storage memory` for
  the old default.
- `10xgraph build` and `10xgraph config` warn when the audit log is off.
- The 10xGraph skill documents the storage options and the list form of `preload_from`.

## Verify this release

The wheel and sdist are published from GitHub Actions with PyPI trusted publishing and carry
attestations. An SPDX SBOM is attached to this GitHub release.

```bash
gh attestation verify 10xgraph_api-1.1.0rc3-py3-none-any.whl --repo 10xGraph/10xgraph-api
```

Please report problems at https://github.com/10xGraph/10xgraph-api/issues before the 1.1.0 release.
