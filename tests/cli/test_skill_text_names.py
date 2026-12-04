"""Every command, flag and import named in the rules block and SKILL.md must exist."""

from __future__ import annotations

import importlib
import importlib.util
import re
from pathlib import Path

import pytest
from rich.text import Text
from typer.testing import CliRunner

from tenxgraph_api.cli.commands.skills import block_body
from tenxgraph_api.cli.main import app


_SKILL = (
    Path(__file__).resolve().parents[2] / "tenxgraph_api/cli/templates/skills/10xgraph/SKILL.md"
)
_LOCAL_PREFIXES = ("graph", "auth", "worker", "evals", "tests")
_runner = CliRunner(env={"COLUMNS": "200", "NO_COLOR": "1"})


def _texts() -> dict[str, str]:
    return {"block": block_body(), "SKILL.md": _SKILL.read_text(encoding="utf-8")}


def _help(*args: str) -> str:
    result = _runner.invoke(app, [*args, "--help"])
    assert result.exit_code == 0, f"`10xgraph {' '.join(args)} --help` failed"
    # Typer can force terminal styling in CI even when NO_COLOR is set.
    return Text.from_ansi(result.output).plain


def _joined(text: str) -> str:
    return text.replace("\\\n", " ")


def test_named_commands_exist() -> None:
    top = _help()
    missing = []
    for source, text in _texts().items():
        for command in set(re.findall(r"`?10xgraph ([a-z][a-z-]*)", text)):
            if not re.search(rf"^\W*{command}\s", top, re.MULTILINE):
                missing.append(f"{source}: 10xgraph {command}")
    assert not missing, f"not in `10xgraph --help`: {sorted(missing)}"


@pytest.mark.parametrize("command", ["init", "build", "skills"])
def test_named_flags_exist(command: str) -> None:
    help_text = _help(command)
    missing = []
    for source, text in _texts().items():
        # each line that runs the command, with its backslash continuations
        for line in _joined(text).splitlines():
            if f"10xgraph {command}" not in line:
                continue
            tail = line.split(f"10xgraph {command}", 1)[1]
            tail = re.split(r"[`)]", tail, maxsplit=1)[0] if "`" in line else tail
            for flag in re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", tail):
                if flag not in help_text:
                    missing.append(f"{source}: 10xgraph {command} {flag}")
    assert not missing, f"not in `10xgraph {command} --help`: {sorted(set(missing))}"


def _python_import_lines() -> list[str]:
    text = _SKILL.read_text(encoding="utf-8")
    lines: list[str] = []
    for fence in re.findall(r"```python\n(.*?)```", text, re.DOTALL):
        joined = re.sub(r"\(\s*([^)]*?)\s*\)", lambda m: " ".join(m.group(1).split()), fence)
        lines += [ln.strip() for ln in joined.splitlines() if re.match(r"\s*(from|import) ", ln)]
    return lines


def _check_import(line: str) -> str | None:
    from_match = re.match(r"from\s+([\w.]+)\s+import\s+(.+)", line)
    import_match = re.match(r"import\s+([\w.]+)", line)
    module = (from_match or import_match).group(1)  # type: ignore[union-attr]
    root = module.split(".")[0]
    if root in _LOCAL_PREFIXES:
        return None
    try:
        found = importlib.util.find_spec(root)
    except (ImportError, ValueError):
        found = None
    if found is None:
        if root in ("tenxgraph", "tenxgraph_api"):
            return f"{line}: {root} is not importable"
        pytest.skip(f"{root} is not installed ({line})")
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        return f"{line}: {exc}"
    if from_match:
        names = [n.split(" as ")[0].strip() for n in from_match.group(2).split("#")[0].split(",")]
        missing = [n for n in names if n and not hasattr(mod, n)]
        if missing:
            return f"{line}: {module} has no {missing}"
    return None


def test_skill_python_imports_resolve() -> None:
    lines = _python_import_lines()
    assert lines, "no import lines found in SKILL.md"
    problems = []
    skipped = []
    for line in lines:
        try:
            problem = _check_import(line)
        except pytest.skip.Exception as exc:
            skipped.append(str(exc))
            continue
        if problem:
            problems.append(problem)
    assert not problems, f"bad imports in SKILL.md: {problems}"
