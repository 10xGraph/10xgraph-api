"""The rules block and the docs build starter (/prompt.md) must name the same things."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tenxgraph_api.cli.commands.skills import block_body


_REPO_ROOT = Path(__file__).resolve().parents[2]
_PROMPT_TS = _REPO_ROOT.parent / "agentflow-docs" / "src" / "pages" / "prompt.md.ts"


def _way_tokens() -> list[str]:
    text = block_body()
    section = text.split("### The 10xGraph way", 1)[1].split("\n### ", 1)[0]
    return sorted(set(re.findall(r"`([^`]+)`", section)))


def test_way_section_has_tokens() -> None:
    assert len(_way_tokens()) > 20


def test_block_way_tokens_appear_in_the_docs_build_starter() -> None:
    if not _PROMPT_TS.exists():
        pytest.skip(f"docs repo not found at {_PROMPT_TS}")
    starter = _PROMPT_TS.read_text(encoding="utf-8")
    missing = [token for token in _way_tokens() if token not in starter]
    assert not missing, f"in the block but not in prompt.md.ts: {missing}"
