from __future__ import annotations

import time
from typing import Any

from fastapi import HTTPException
from injectq import inject, singleton
from tenxgraph.core.authz import Identity
from tenxgraph.core.state import Message
from tenxgraph.storage.store import BaseStore
from tenxgraph.storage.store.store_schema import MemoryOrigin

from tenxgraph_api.src.app.core import logger
from tenxgraph_api.src.app.core.threads import set_user
from tenxgraph_api.src.app.core.utils.log_sanitizer import log_safe
from tenxgraph_api.src.app.core.validation.client_filters import (
    check_store_filters,
    filter_errors_as_client_errors,
)
from tenxgraph_api.src.app.core.validation.request_config import client_config
from tenxgraph_api.src.app.routers.store.schemas.store_schemas import (
    ForgetMemorySchema,
    MemoryCreateResponseSchema,
    MemoryItemResponseSchema,
    MemoryListResponseSchema,
    MemoryOperationResponseSchema,
    MemorySearchResponseSchema,
    SearchMemorySchema,
    StoreMemorySchema,
    UpdateMemorySchema,
)


class StoreUnavailableError(HTTPException, ValueError):
    """Raised when the store service has not been configured."""

    def __init__(self) -> None:
        detail = "Store is not configured"
        HTTPException.__init__(self, status_code=503, detail=detail)
        ValueError.__init__(self, detail)


# Memory fields the store owns. Client metadata is kept, but these keys are dropped from it:
# user_id and thread_id decide who sees a memory, memory_id is the memory's own id, and origin
# and expires_at are real fields (origin is set by the server, expires_at by its own field).
SYSTEM_METADATA_KEYS = frozenset(
    {
        "content",
        "user_id",
        "thread_id",
        "memory_type",
        "category",
        "timestamp",
        "memory_id",
        "origin",
        "expires_at",
    }
)

# Store keyword options a client may set (``replace_metadata`` is read by QdrantStore.aupdate).
# Anything else is dropped so a client cannot pass arbitrary keyword arguments to the store;
# ``memory_id`` is never allowed because ``astore`` upserts, so a client-chosen id could replace
# an existing memory.
CLIENT_OPTION_KEYS = frozenset({"infer", "replace_metadata"})


def _client_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    if metadata is None:
        return None
    return {k: v for k, v in metadata.items() if k not in SYSTEM_METADATA_KEYS}


# Keys that choose whose memories a store call touches. The server sets them from the
# authenticated user, so a client ``filters`` dict may never carry them (J-4).
RESERVED_FILTER_KEYS = frozenset({"user_id", "agent_id", "app_id", "run_id"})
_LOGICAL_KEYS = frozenset({"AND", "OR", "NOT"})


def _client_filters(filters: Any) -> Any:
    """Copy of ``filters`` without reserved owner keys, also inside AND / OR / NOT groups."""
    if not isinstance(filters, dict):
        return filters
    clean: dict[str, Any] = {}
    for key, value in filters.items():
        if key in RESERVED_FILTER_KEYS:
            continue
        if key in _LOGICAL_KEYS and isinstance(value, list):
            groups = [g for g in (_client_filters(v) for v in value) if g not in ({}, None)]
            if groups:
                clean[key] = groups
            continue
        clean[key] = value
    return clean


def _expiry(expires_at: Any) -> dict[str, Any]:
    return {} if expires_at is None else {"expires_at": expires_at}


def _origins(origins: Any) -> dict[str, Any]:
    return {} if origins is None else {"origins": origins}


def _client_options(options: dict[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (options or {}).items() if k in CLIENT_OPTION_KEYS}


def _memory_not_found() -> HTTPException:
    # One answer for a missing memory and one outside the caller's reach.
    return HTTPException(status_code=404, detail="Memory not found")


def _is_not_found(exc: Exception) -> bool:
    """Whether a store error means "no such memory in your reach".

    ``PgVectorStore`` and ``QdrantStore`` raise ``ValueError("Memory <id> not found")`` for a
    missing or foreign memory, and Qdrant ``PermissionError`` for another user's.
    """
    return isinstance(exc, PermissionError) or (
        isinstance(exc, ValueError) and str(exc).endswith("not found")
    )


@singleton
class StoreService:
    """Service layer wrapping interactions with the configured BaseStore.

    The store scopes every call by the identity in ``config["user"]``: reads, searches, lists
    and deletes follow its reach, writes stay the caller's own. A memory id outside that scope
    answers 404, the same as a missing one.
    """

    @inject
    def __init__(self, store: BaseStore | None):
        self.store = store

    def _get_store(self) -> BaseStore:
        if not self.store:
            raise StoreUnavailableError()
        return self.store

    def _config(self, config: dict[str, Any] | None, identity: Identity | None) -> dict[str, Any]:
        # Client keys pass through; server-owned keys (user, collection, internals) never do.
        # The Identity in ``config["user"]`` is what the store scopes by.
        cfg: dict[str, Any] = client_config(config)
        set_user(cfg, identity)
        return cfg

    async def store_memory(
        self,
        payload: StoreMemorySchema,
        identity: Identity | None,
    ) -> MemoryCreateResponseSchema:
        store = self._get_store()
        cfg = self._config(payload.config, identity)
        options = _client_options(payload.options)

        if isinstance(payload.content, Message):
            content: str | Message = payload.content
        else:
            content = payload.content

        memory_id = await store.astore(
            cfg,
            content,
            memory_type=payload.memory_type,
            category=payload.category,
            metadata=_client_metadata(payload.metadata),
            origin=MemoryOrigin.USER,
            **_expiry(payload.expires_at),
            **options,
        )
        logger.debug("Stored memory with id %s", memory_id)
        return MemoryCreateResponseSchema(memory_id=memory_id)

    async def search_memories(
        self,
        payload: SearchMemorySchema,
        identity: Identity | None,
    ) -> MemorySearchResponseSchema:
        store = self._get_store()
        cfg = self._config(payload.config, identity)
        options = _client_options(payload.options)
        # Validated before anything runs (no embedding call for a bad filter); 422 when bad.
        check_store_filters(store, payload.filters)

        started = time.monotonic()
        with filter_errors_as_client_errors():
            results = await store.asearch(
                cfg,
                payload.query,
                memory_type=payload.memory_type,
                category=payload.category,
                limit=payload.limit,
                score_threshold=payload.score_threshold,
                filters=_client_filters(payload.filters),
                retrieval_strategy=payload.retrieval_strategy,
                distance_metric=payload.distance_metric,
                max_tokens=payload.max_tokens,
                **_origins(payload.origins),
                **options,
            )
        logger.debug(
            "Store search: strategy=%s limit=%s hits=%d duration_ms=%d",
            payload.retrieval_strategy,
            payload.limit,
            len(results),
            (time.monotonic() - started) * 1000,
        )
        return MemorySearchResponseSchema(results=results)

    async def get_memory(
        self,
        memory_id: str,
        config: dict[str, Any] | None,
        identity: Identity | None,
        options: dict[str, Any] | None = None,
    ) -> MemoryItemResponseSchema:
        store = self._get_store()
        cfg = self._config(config, identity)
        result = await store.aget(cfg, memory_id, **_client_options(options))
        if result is None:
            logger.debug("Memory %s not found for this caller", log_safe(memory_id))
            raise _memory_not_found()
        logger.debug("Get memory: id=%s", log_safe(memory_id))
        return MemoryItemResponseSchema(memory=result)

    async def list_memories(
        self,
        config: dict[str, Any] | None,
        identity: Identity | None,
        limit: int = 100,
        options: dict[str, Any] | None = None,
        offset: int = 0,
        filters: dict[str, Any] | None = None,
        origins: list[MemoryOrigin | None] | None = None,
    ) -> MemoryListResponseSchema:
        """One page of memories. The store has no offset, so it is asked for ``offset + limit
        + 1`` rows and the page is cut from those; the extra row only tells ``has_more``."""
        store = self._get_store()
        cfg = self._config(config, identity)
        check_store_filters(store, filters)
        list_kwargs: dict[str, Any] = {}
        client_filters = _client_filters(filters)
        if client_filters:
            list_kwargs["filters"] = client_filters
        list_kwargs.update(_origins(origins))
        started = time.monotonic()
        with filter_errors_as_client_errors():
            rows = await store.aget_all(
                cfg, limit=offset + limit + 1, **list_kwargs, **_client_options(options)
            )
        page = list(rows[offset : offset + limit])
        has_more = len(rows) > offset + limit
        logger.debug(
            "List memories: count=%d offset=%d limit=%d has_more=%s duration_ms=%d",
            len(page),
            offset,
            limit,
            has_more,
            (time.monotonic() - started) * 1000,
        )
        return MemoryListResponseSchema(
            memories=page,
            has_more=has_more,
            next_offset=offset + limit if has_more else None,
        )

    async def update_memory(
        self,
        memory_id: str,
        payload: UpdateMemorySchema,
        identity: Identity | None,
    ) -> MemoryOperationResponseSchema:
        store = self._get_store()
        cfg = self._config(payload.config, identity)
        options = _client_options(payload.options)

        try:
            result = await store.aupdate(
                cfg,
                memory_id,
                payload.content,
                metadata=_client_metadata(payload.metadata),
                origin=MemoryOrigin.USER,
                **_expiry(payload.expires_at),
                **options,
            )
        except (ValueError, PermissionError) as exc:
            if _is_not_found(exc):
                logger.debug("Update: memory %s not found", log_safe(memory_id))
                raise _memory_not_found() from exc
            raise
        logger.debug("Updated memory: id=%s", log_safe(memory_id))
        return MemoryOperationResponseSchema(success=True, data=result)

    async def delete_memory(
        self,
        memory_id: str,
        config: dict[str, Any] | None,
        identity: Identity | None,
        options: dict[str, Any] | None = None,
    ) -> MemoryOperationResponseSchema:
        store = self._get_store()
        cfg = self._config(config, identity)
        options = _client_options(options)
        # Read first under the same scope: a store that deletes silently would otherwise
        # answer 200 for a memory the caller cannot see.
        if await store.aget(cfg, memory_id, **options) is None:
            logger.debug("Delete: memory %s not found", log_safe(memory_id))
            raise _memory_not_found()
        try:
            result = await store.adelete(cfg, memory_id, **options)
        except (ValueError, PermissionError) as exc:
            if _is_not_found(exc):
                raise _memory_not_found() from exc
            raise
        logger.debug("Deleted memory: id=%s", log_safe(memory_id))
        return MemoryOperationResponseSchema(success=True, data=result)

    async def forget_memory(
        self,
        payload: ForgetMemorySchema,
        identity: Identity | None,
    ) -> MemoryOperationResponseSchema:
        store = self._get_store()
        cfg = self._config(payload.config, identity)
        options = _client_options(payload.options)
        check_store_filters(store, payload.filters)
        forget_kwargs: dict[str, Any] = {
            "memory_type": payload.memory_type,
            "category": payload.category,
            "filters": _client_filters(payload.filters),
        }
        # Remove None values before forwarding to the store
        forget_kwargs = {k: v for k, v in forget_kwargs.items() if v is not None}
        forget_kwargs.update(options)
        with filter_errors_as_client_errors():
            result = await store.aforget_memory(cfg, **forget_kwargs)
        logger.debug("Forget memories: filters=%d", len(payload.filters or {}))
        return MemoryOperationResponseSchema(success=True, data=result)
