"""The upload route and the Agent must resolve graph://media from one store."""

from __future__ import annotations

import base64
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from injectq import InjectQ
from injectq.integrations.fastapi import setup_fastapi
from tenxgraph.core import CompiledGraph
from tenxgraph.core.graph import StateGraph
from tenxgraph.core.graph.agent_internal.execution import AgentExecutionMixin
from tenxgraph.core.graph.agent_internal.openai import AgentOpenAIMixin
from tenxgraph.core.state.message import ImageBlock, MediaRef, Message
from tenxgraph.storage.media.storage.base import BaseMediaStore
from tenxgraph.storage.media.storage.memory_store import InMemoryMediaStore

from tenxgraph_api.src.app.core.config.graph_config import GraphConfig
from tenxgraph_api.src.app.core.config.media_settings import MediaSettings, MediaStorageType
from tenxgraph_api.src.app.core.config.setup_middleware import setup_middleware
from tenxgraph_api.src.app.core.exceptions.handle_errors import init_errors_handler
from tenxgraph_api.src.app.core.lifecycle import build_container
from tenxgraph_api.src.app.loader import attach_all_modules
from tenxgraph_api.src.app.routers.graph.services.multimodal_preprocessor import (
    preprocess_multimodal_messages,
)
from tenxgraph_api.src.app.routers.media import MediaService
from tenxgraph_api.src.app.routers.media.router import router as media_router


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + b"x" * 40


class _ProviderAgent(AgentExecutionMixin, AgentOpenAIMixin):
    def __init__(self, client: MagicMock) -> None:
        self.client = client
        self.model = "gpt-4o"
        self.provider = "openai"
        self.output_type = "text"
        self.llm_kwargs = {}
        self.api_style = "chat"
        self.output_schema = None


def _config() -> MagicMock:
    config = MagicMock(spec=GraphConfig)
    config.graph_path = "mod:graph"
    config.injectq_path = None
    config.auth_config.return_value = None
    config.data = {}
    config.store_allow_tenant_mismatch = False
    config.thread_name_generator = "none"
    config.id_generator = None
    config.store_path = None
    config.cache_store = MagicMock(type="memory")
    config.remote_tools = []
    return config


def _memory_settings() -> MediaSettings:
    return MediaSettings(MEDIA_STORAGE_TYPE=MediaStorageType.MEMORY)  # type: ignore[call-arg]


@contextmanager
def _patched_loader(config: MagicMock, graph: object, settings: MediaSettings) -> Iterator[None]:
    with (
        patch("tenxgraph_api.src.app.loader.load_graph", return_value=graph),
        patch("tenxgraph_api.src.app.loader.load_thread_name_generator", return_value=None),
        patch("pathlib.Path.exists", return_value=False),
        patch(
            "tenxgraph_api.src.app.core.config.media_settings.get_media_settings",
            return_value=settings,
        ),
    ):
        yield


@pytest.mark.asyncio
async def test_graph_media_store_is_shared_by_the_worker_container(
    caplog: pytest.LogCaptureFixture,
):
    """Both processes call build_container + attach_all_modules, so both share the graph's store."""
    caplog.set_level(logging.INFO, logger="tenxgraph_api.loader")
    settings = _memory_settings()
    with InjectQ.test_mode() as current:
        builder = StateGraph(container=current)
        builder.add_node("a", lambda state, config: state)
        builder.set_entry_point("a")
        builder.add_edge("a", "__end__")
        store = InMemoryMediaStore()
        graph = builder.compile(checkpointer=None, media_store=store)

        config = _config()
        container = build_container(config)
        assert container is current
        with _patched_loader(config, graph, settings):
            await attach_all_modules(config, container)

        media_service = container.get(MediaService)
        assert media_service.store is store
        assert container.try_get(BaseMediaStore) is store
        assert container.try_get("media_store") is store
        assert container.try_get("BaseMediaStore") is store
        assert f"Media store: {type(store).__name__}" in caplog.text


@pytest.mark.asyncio
async def test_uploaded_file_reaches_the_provider_request():
    """An uploaded image referenced by file_id is sent to the provider as inline bytes."""
    settings = _memory_settings()
    with InjectQ.test_mode() as current:
        config = _config()
        container = build_container(config)
        graph = MagicMock(spec=CompiledGraph)
        graph._container = current
        graph._checkpointer = None
        with _patched_loader(config, graph, settings):
            await attach_all_modules(config, container)

        app = FastAPI()
        setup_middleware(app)
        init_errors_handler(app)
        setup_fastapi(container, app)
        app.include_router(media_router)
        client = TestClient(app, raise_server_exceptions=False)
        with patch(
            "tenxgraph_api.src.app.routers.media.router.get_media_settings",
            return_value=settings,
        ):
            upload = client.post("/v1/files/upload", files={"file": ("pic.png", PNG, "image/png")})
        assert upload.status_code == 200, upload.text
        file_id = upload.json()["data"]["file_id"]

        media_service = container.get(MediaService)
        assert container.try_get(BaseMediaStore) is media_service.store

        messages = await preprocess_multimodal_messages(
            [
                Message(
                    role="user",
                    content=[
                        ImageBlock(media=MediaRef(kind="url", url=f"graph://media/{file_id}"))
                    ],
                )
            ],
            media_service,
        )
        request_messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "describe this"},
                    *[
                        {"type": "image_url", "image_url": {"url": block.media.url}}
                        for block in messages[0].content
                        if isinstance(block, ImageBlock)
                    ],
                ],
            }
        ]

        calls: list[dict] = []

        async def create(**kwargs: object) -> MagicMock:
            calls.append(kwargs)
            return MagicMock()

        provider = MagicMock(
            chat=MagicMock(completions=MagicMock(create=AsyncMock(side_effect=create)))
        )
        agent = _ProviderAgent(provider)
        provider_messages = await agent._resolve_media_in_messages(request_messages)
        await agent._call_openai(provider_messages)

        assert calls
        url = calls[0]["messages"][0]["content"][1]["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")
        assert base64.b64decode(url.split(",", 1)[1]) == PNG
