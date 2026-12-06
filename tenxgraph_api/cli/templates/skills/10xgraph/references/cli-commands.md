# CLI Commands

Use this when changing `10xgraph-api` command behavior, generated files, or deployment scaffolding.

## Package

Install:

```bash
pip install 10xgraph-api
```

Entry point:

```text
10xgraph = tenxgraph_api.cli.main:main
agentflow = tenxgraph_api.cli.main:legacy_main   # deprecated alias, removed in 2.0
```

## Commands

`10xgraph init`

- Scaffolds a project. `--mode quick` (the default) writes `10xgraph.json`, `graph/agent.py`, `.env.example` and `requirements.txt`. `--mode full` (alias `--template production`) writes the production layout: `graph/` (agent, state, prompts, tools, validators), `pyproject.toml`, `.pre-commit-config.yaml`, and `auth/`, `worker/`, `tests/`, `evals/` only when that feature is on.
- Both modes write `AGENTS.md` with the 10xGraph rules block (between `<!-- 10xgraph:start -->` and `<!-- 10xgraph:end -->`) and `CLAUDE.md` with the single line `@AGENTS.md`. An existing `CLAUDE.md` is left untouched.
- Interactive: asks the mode, the agent name and the AI provider, and in full mode storage, auth and worker, then the coding assistant. Before writing it checks which files exist; at a terminal it asks before overwriting, without one it stops and names them, so pass `--force`.
- Full mode writes the recommended setup without asking: `"auth": {"method": "jwt"}`, `cache_store` with `rate_limit` (100 per 60 s, by user, `fail_open` false) and `token_revocation`, `audit` on, `thread_name_generator` `first_message`, and the `injectq` key. The cache store type follows `--storage` (redis for postgres, forced to redis when a worker is chosen).
- Options: `--path/-p`, `--force/-f`, `--name`, `--mode` (quick|full), `--template` (quick-start|production), `--provider` (google|openai|anthropic), `--websocket/--no-websocket` (default off), `--skills` (claude|codex|github|standard|none). Full mode only: `--auth` (none|jwt|custom), `--storage` (postgres|postgres-memory|sqlite|memory; the default is postgres, Postgres + Redis; `memory` opts out and loses threads on restart), `--cache-store` (memory|redis), `--rate-limit/--no-rate-limit`, `--token-revocation/--no-token-revocation`, `--evals/--no-evals`, `--tests/--no-tests`, `--ag-ui/--no-ag-ui`, `--otel/--no-otel`, `--worker` (none|redis|rabbitmq|kafka). Also `--yes/-y`, `--non-interactive`, `--dry-run`.
- `--skills` installs the 10xGraph skill for one assistant (`.claude/skills/10xgraph`, `.agents/skills/10xgraph` for codex or standard, or `.github/skills/10xgraph`) and puts the rules block in that assistant's instruction file. With `--non-interactive` the default is `none`, so coding agents should always pass it. `--dry-run` lists the files without writing.
- Typical agent command: `10xgraph init --mode full --name <name> --provider google --auth jwt --storage postgres --worker none --skills claude --yes --non-interactive`.

`10xgraph dev`

- Starts the local development server (reload on) for a compiled graph and opens the hosted playground when it is ready.
- Options include `--config/-c`, `--host/-H`, `--port/-p`, `--reload/--no-reload`, `--open/--no-open`, `--verbose/-v`, and `--quiet/-q`.
- Defaults are config `10xgraph.json`, host `127.0.0.1`, port `8000`, reload on, playground opened. `--no-open` serves only.
- There is no `10xgraph api` or `10xgraph play`; both were replaced by `dev`. Deploy with the image from `10xgraph build` (Gunicorn, or one Uvicorn process with `--k8s`); never run `uvicorn` yourself for the agent server.

`10xgraph build`

- Generates Docker deployment files.
- Asks up to four questions at a terminal (deploy target, worker, scheduler, overwrite), skipping any a flag answers.
- With a non-`memory` `worker` key in `10xgraph.json`, adds `worker` and `scheduler` services to `docker-compose.yml` or Deployments to `k8s.yaml`. The scheduler is included only with `--scheduler`. `--worker` without such a key is an error. Run exactly one scheduler.
- Options include `--output/-o`, `--force/-f`, `--python-version`, `--port/-p`, `--docker-compose/--no-docker-compose`, `--k8s/--no-k8s`, `--worker/--no-worker`, `--scheduler/--no-scheduler`, `--service-name`, `--verbose/-v`, and `--quiet/-q`.

`10xgraph skills`

- Installs the bundled 10xGraph skill (an Agent Skills spec folder: `SKILL.md` + `references/`) into an agent-specific project directory. Every agent gets the same folder; paths inside it are relative to the skill directory.
- Prompts for the target agent when `--agent` is omitted (`10xgraph init --skills` runs the same install):
  - `1` / `codex`: `.agents/skills/10xgraph`
  - `2` / `claude`: `.claude/skills/10xgraph`
  - `3` / `github`: `.github/instructions/10xgraph.instructions.md` and `.github/skills/10xgraph`
  - `4` / `standard`: the same files as `codex` (`.agents/skills/10xgraph` and `AGENTS.md`), for any agent that follows the open standard (Codex, Antigravity, Gemini CLI and others); `--all` installs it once, through `codex`
- Options include `--agent/-a`, `--path/-p`, `--force/-f`, `--all`, `--list/-l`, `--verbose/-v`, and `--quiet/-q`.
- `--validate PATH` (repeatable) checks a skill directory, or a folder of skill directories, against the Agent Skills specification (https://agentskills.io/specification) and exits non-zero on errors. Nothing is installed.
- The rules block goes into `CLAUDE.md` (or into `AGENTS.md` when `CLAUDE.md` is the line `@AGENTS.md`), `AGENTS.md` for Codex and standard, and `.github/instructions/10xgraph.instructions.md` for GitHub Copilot. Text outside the markers is kept.

`10xgraph eval [TARGET]`

- Runs agent evaluations: discovers `*_eval.py` and `eval_*.py` files in `TARGET` (default `evals/`) and runs their cases.
- Options include `--output/-o` (default `eval_reports`), `--no-report`, `--threshold/-t` (fail below this pass rate), `--parallel/-p`, `--max-concurrency/-c` (default 4), `--verbose/-v`, and `--quiet/-q`. Writes JSON and HTML reports and opens the HTML report in the browser at an interactive terminal; `--open/--no-open` (or `evaluation.open_report` in `10xgraph.json`) controls it.

`10xgraph test [PATH]`

- Runs the project tests with pytest and returns the pytest exit code. Arguments after `--` are forwarded to pytest.
- Options include `--coverage/-C`, `--html` (needs `--coverage`), `-k`, `--verbose/-v`, and `--quiet/-q`.

`10xgraph audit`

- Read-only environment check: Python version, installed packages, core evaluation API, `10xgraph.json` validity and whether the default port is free. Exits non-zero if a check fails, so it works as a CI gate.
- Options include `--config/-c`, `--verbose/-v`, and `--quiet/-q`.

`10xgraph config`

- Opens a browser UI to edit and validate `10xgraph.json` (created on first save). The one place for every server setting.
- Sidebar: Get running (Core); Before production: Authentication, Authorization, Cache store (rate limiting, token revocation), Observability; Runs and streaming: Runs, WebSocket, AG-UI, Remote tools, Media; Project wiring: Checkpointer, ID generation, Thread naming, Memory store, Dependency injection; Developer tools: Test, Evaluation.
- The Cache store page picks the store type (Memory, Redis with an optional URL, Custom `module:attr`), then has Rate limiting and Token revocation tabs with their on/off switches.
- Options include `--config/-c`, `--port/-p` (default: any free port), and `--open/--no-open`.

`10xgraph demo`

- Previews terminal animations without touching the project. Option: `--style` (`all`, `typing`, `network`, `init`, `build`, `eval`).

`10xgraph version`

- Prints CLI and library version information.

## Rules

- Use docs package names in user-facing text.
- Keep command options aligned with https://10xgraph.com/
- If command defaults change, update docs, templates, and tests together.
- Generated skill templates live under https://github.com/10xGraph/10xgraph-api/tree/main/tenxgraph_api/cli/templates/skills

## Source Map

- CLI main: https://github.com/10xGraph/10xgraph-api/blob/main/tenxgraph_api/cli/main.py
- Commands: https://github.com/10xGraph/10xgraph-api/tree/main/tenxgraph_api/cli/commands
- CLI config/output/validation: https://github.com/10xGraph/10xgraph-api/tree/main/tenxgraph_api/cli/core
- Templates: https://github.com/10xGraph/10xgraph-api/tree/main/tenxgraph_api/cli/templates
- Docs: https://10xgraph.com/
