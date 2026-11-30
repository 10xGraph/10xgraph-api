"""An input validator rejection is the client's mistake: 422 on invoke, an error chunk with
code VALIDATION_ERROR on stream (and so on the WebSocket, which shares the stream), logged at
INFO."""

# ruff: noqa: S101

from __future__ import annotations

import logging
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from injectq import InjectQ
from injectq.integrations.fastapi import setup_fastapi
from tenxgraph.core.state import StreamEvent
from tenxgraph.utils.validators import ValidationError as InputValidationError

from tenxgraph_api.src.app.core.exceptions.handle_errors import init_errors_handler
from tenxgraph_api.src.app.routers.graph.schemas.graph_schemas import GraphInputSchema

from .test_run_limits import ALICE, _input, _service


def _rejecting_service():
    graph = MagicMock()
    error = InputValidationError("Validation violation: injection_pattern", "injection_pattern")

    async def fail(*args, **kwargs):
        raise error

    async def fail_stream(*args, **kwargs):
        raise error
        yield  # pragma: no cover - makes this an async generator

    graph.ainvoke = fail
    graph.astream = fail_stream
    return _service(graph, timeout=None)


def _graph_input():
    return GraphInputSchema(messages=_input().messages, config={"thread_id": "t1"})


def test_invoke_answers_422_not_500(caplog):
    service = _rejecting_service()
    app = FastAPI()
    init_errors_handler(app)
    setup_fastapi(InjectQ(), app)  # the request context every real app has

    @app.post("/invoke")
    async def invoke():
        return await service.invoke_graph(_graph_input(), ALICE)

    with caplog.at_level(logging.WARNING), TestClient(app, raise_server_exceptions=False) as c:
        response = c.post("/invoke")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_stream_sends_a_validation_error_chunk_and_logs_one_info_line(caplog):
    service = _rejecting_service()
    app = FastAPI()
    init_errors_handler(app)
    setup_fastapi(InjectQ(), app)
    chunks = []

    @app.post("/stream")
    async def stream():
        chunks.extend([c async for c in service.stream_chunks(_graph_input(), ALICE)])
        return {"ok": True}

    with caplog.at_level(logging.INFO), TestClient(app, raise_server_exceptions=False) as c:
        assert c.post("/stream").status_code == 200

    assert chunks[-1].event == StreamEvent.ERROR
    assert chunks[-1].data["code"] == "VALIDATION_ERROR"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    # The client's input was refused and the server is fine: INFO, not WARNING or ERROR.
    rejected = [r for r in caplog.records if "rejected by an input validator" in r.getMessage()]
    assert rejected
    assert all(r.levelno == logging.INFO for r in rejected)
