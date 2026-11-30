"""Run-path log lines: run end at DEBUG with status and duration, a client refusal never at
ERROR, and no message text at INFO."""

# ruff: noqa: S101

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest
from tenxgraph.core.state import StreamChunk, StreamEvent

from tenxgraph_api.src.app.routers.graph import thread_lock
from tenxgraph_api.src.app.routers.graph.schemas.graph_schemas import GraphInputSchema

from .test_run_limits import ALICE, _service, _Slots  # (fresh_slots fixture below)


SECRET = "my very private sentence"


@pytest.fixture(autouse=True)
def _visible_logs(monkeypatch, caplog):
    """init_logger in another test can stop the app logger from reaching caplog."""
    from tenxgraph_api.src.app.core import logger

    monkeypatch.setattr(logger, "propagate", True)
    caplog.set_level(logging.DEBUG, logger=logger.name)


def _secret_input():
    return GraphInputSchema(
        messages=[{"role": "user", "content": [{"type": "text", "text": SECRET}]}],
        config={"thread_id": "t1"},
    )


def _invoking_service():
    graph = MagicMock()

    async def ainvoke(*args, **kwargs):
        return {"messages": []}

    graph.ainvoke = ainvoke
    return _service(graph, timeout=None)


def _streaming_service():
    graph = MagicMock()

    async def astream(*args, **kwargs):
        yield StreamChunk(event=StreamEvent.UPDATES, data={"status": "done"})

    graph.astream = astream
    return _service(graph, timeout=None)


@pytest.mark.asyncio
async def test_invoke_run_end_is_one_debug_line_with_status_and_duration(caplog):
    service = _invoking_service()
    with caplog.at_level(logging.DEBUG):
        await service.invoke_graph(_secret_input(), ALICE)

    ended = [r for r in caplog.records if "Invoke run ended" in r.getMessage()]
    assert len(ended) == 1
    assert ended[0].levelno == logging.DEBUG
    assert "status=completed" in ended[0].getMessage()
    assert "duration_ms=" in ended[0].getMessage()


@pytest.mark.asyncio
async def test_stream_run_end_is_one_debug_line_with_chunk_count(caplog):
    service = _streaming_service()
    with caplog.at_level(logging.DEBUG):
        _ = [c async for c in service.stream_chunks(_secret_input(), ALICE)]

    ended = [r for r in caplog.records if "Stream run ended" in r.getMessage()]
    assert len(ended) == 1
    assert ended[0].levelno == logging.DEBUG
    text = ended[0].getMessage()
    assert "status=done" in text
    assert "chunks=1" in text
    assert "duration_ms=" in text


@pytest.mark.asyncio
async def test_no_message_text_at_info_and_no_run_line_above_debug(caplog):
    service = _invoking_service()
    with caplog.at_level(logging.INFO):
        await service.invoke_graph(_secret_input(), ALICE)
        _ = [c async for c in _streaming_service().stream_chunks(_secret_input(), ALICE)]

    assert SECRET not in caplog.text
    assert "run ended" not in caplog.text


@pytest.mark.asyncio
async def test_busy_thread_refusal_is_not_an_error(caplog, monkeypatch):
    slots = _Slots()
    monkeypatch.setattr(thread_lock, "lease_manager", lambda: slots)
    held = await thread_lock.acquire_thread_lock("t1")
    try:
        with caplog.at_level(logging.DEBUG), pytest.raises(thread_lock.ThreadBusyError):
            await thread_lock.acquire_thread_lock("t1", wait_seconds=0)
    finally:
        held.release()

    refused = [r for r in caplog.records if "still busy" in r.getMessage()]
    assert refused
    assert all(r.levelno == logging.INFO for r in refused)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
