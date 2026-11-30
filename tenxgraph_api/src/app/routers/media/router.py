"""File upload, retrieval, and multimodal config endpoints."""

from __future__ import annotations

import mimetypes
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.logger import logger
from fastapi.responses import FileResponse, Response
from injectq.integrations.fastapi import InjectFastAPI
from starlette.datastructures import UploadFile as StarletteUploadFile
from tenxgraph.core.authz import Identity
from tenxgraph.storage.media.security import sanitize_filename, validate_magic_bytes

from tenxgraph_api.src.app.core.audit import audit_event
from tenxgraph_api.src.app.core.auth.permissions import RequirePermission
from tenxgraph_api.src.app.core.config.media_settings import get_media_settings
from tenxgraph_api.src.app.core.utils.log_sanitizer import log_safe
from tenxgraph_api.src.app.core.validation.request_config import client_error_detail
from tenxgraph_api.src.app.routers.media import MediaService, MissingTenantError
from tenxgraph_api.src.app.routers.media.schemas import (
    FileAccessUrlResponse,
    FileDeleteResponse,
    FileInfoResponse,
    FileListItem,
    FileListResponse,
    FileUploadResponse,
    MultimodalConfigResponse,
)
from tenxgraph_api.src.app.utils import success_response


router = APIRouter(tags=["Files"])

# Uploads without a known size are read in 1 MiB chunks, so a size-cap breach is caught
# before the whole body is buffered in memory.
_UPLOAD_CHUNK_BYTES = 1024 * 1024

# Stored types come from the uploader. Only types a browser displays without running
# script are served inline; the rest are downloads.
_INLINE_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/avif",
        "image/bmp",
        "application/pdf",
        "text/plain",
    }
)
MAX_FILE_LIST_LIMIT = 200
_INLINE_PREFIXES = ("audio/", "video/")


def _is_active_type(mime: str) -> bool:
    """Whether a browser would run this type as a page or script, even from a blob: URL.

    Such files are served as opaque bytes, so neither a navigation nor ``response.blob()``
    keeps the active type.
    """
    subtype = mime.partition("/")[2]
    return (
        subtype in {"html", "xml", "xhtml+xml", "svg+xml"}
        or subtype.endswith("+xml")
        or "javascript" in subtype
        or "ecmascript" in subtype
    )


async def _read_upload(file: UploadFile, max_bytes: int, max_mb: float) -> bytes:
    """Read an upload into memory once, refusing it past ``max_bytes``.

    Starlette has already spooled the part (to disk past 1 MiB) and knows its size, so a
    known size is checked up front and the file read in one piece: one copy in memory, not
    a chunk list plus the joined result. Without a size, read in chunks with a running cap
    so an oversized body is refused before it is all in memory.
    """
    too_large = HTTPException(status_code=413, detail=f"File exceeds maximum {max_mb}MB")
    size = getattr(file, "size", None)
    if isinstance(size, int):
        if size > max_bytes:
            raise too_large
        data = await file.read()
        if len(data) > max_bytes:  # the part was larger than declared
            raise too_large
        return data

    buffer = bytearray()
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            return bytes(buffer)
        buffer += chunk
        if len(buffer) > max_bytes:
            raise too_large


def _download_headers(file_id: str, mime_type: str | None) -> tuple[str, dict[str, str]]:
    """The served media type and headers, so an uploaded HTML or SVG file cannot run script."""
    mime = (mime_type or "").split(";", 1)[0].strip().lower()
    if mime in _INLINE_TYPES or mime.startswith(_INLINE_PREFIXES):
        disposition = "inline"
    else:
        disposition = f'attachment; filename="{file_id}"'
        if not mime or _is_active_type(mime):
            mime = "application/octet-stream"
    headers = {"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"}
    if mime != "application/pdf":  # browsers will not render a PDF under a sandbox CSP
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return mime or "application/octet-stream", headers


def _download_response(file_id: str, data: bytes, mime_type: str | None) -> Response:
    """Serve stored bytes so an uploaded HTML or SVG file cannot run script on this origin."""
    mime, headers = _download_headers(file_id, mime_type)
    return Response(content=data, media_type=mime, headers=headers)


def _file_download_response(file_id: str, path: Any, mime_type: str | None) -> Response:
    """Stream a stored file from disk in chunks, with the same headers as the bytes path.

    ``FileResponse`` reads in small chunks on a worker thread, so a large file neither sits in
    memory whole nor blocks the event loop while it is read.
    """
    mime, headers = _download_headers(file_id, mime_type)
    # No filename is passed, so FileResponse adds no Content-Disposition of its own.
    return FileResponse(path, media_type=mime, headers=headers)


def _user_id(identity: Identity | None) -> str | None:
    return identity.user_id if identity is not None else None


# One instance, so FastAPI resolves the permission check once per request and the file
# dependency below runs only after it passed.
_UPLOAD_PERMISSION = RequirePermission("files", "upload")


async def _uploaded_file(
    request: Request, _identity: Identity | None = Depends(_UPLOAD_PERMISSION)
) -> UploadFile:
    """The multipart ``file`` part, parsed only once the caller is authorized.

    A ``file: UploadFile`` parameter would make FastAPI parse (and spool) the body before any
    dependency runs, so an unauthenticated caller could force that work.
    """
    form = await request.form()
    parts = form.getlist("file")
    if len(parts) > 1:
        raise HTTPException(status_code=422, detail="Send exactly one file part")
    file = parts[0] if parts else None
    if not isinstance(file, StarletteUploadFile):
        raise HTTPException(status_code=422, detail="multipart field 'file' is required")
    return file  # type: ignore[return-value]


# ------------------------------------------------------------------
# 4.1  POST /v1/files/upload
# ------------------------------------------------------------------
@router.post(
    "/v1/files/upload",
    summary="Upload a file (image, audio, document)",
    response_model=FileUploadResponse,
    description=(
        "Accepts a multipart file upload.  Stores binary in the configured "
        "MediaStore and optionally extracts text for documents."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload_file(
    request: Request,
    file: UploadFile = Depends(_uploaded_file),
    service: MediaService = InjectFastAPI(MediaService),
    identity: Identity | None = Depends(_UPLOAD_PERMISSION),
):
    if file.filename is None:
        raise HTTPException(status_code=400, detail="filename is required")

    filename = sanitize_filename(file.filename)
    media_settings = get_media_settings()
    mime = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"

    if not media_settings.is_content_type_allowed(mime):
        raise HTTPException(status_code=415, detail=f"Content type not allowed: {mime}")

    # Read with a running size cap instead of ``await file.read()``. A chunked upload
    # (no Content-Length) slips past RequestSizeLimitMiddleware, so a naive full read
    # would let a multi-GB body OOM-kill the worker. Stop as soon as we exceed the
    # limit and reject, never materializing more than max_size + one chunk.
    max_bytes = int(media_settings.MEDIA_MAX_SIZE_MB * 1024 * 1024)
    data = await _read_upload(file, max_bytes, media_settings.MEDIA_MAX_SIZE_MB)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    if not validate_magic_bytes(data, mime):
        # The upload is refused (415): the client's file, not a server fault.
        logger.info("Rejected upload: content does not match %s", log_safe(mime))
        logger.debug("Rejected upload name: %s", log_safe(filename))
        raise HTTPException(
            status_code=415, detail=f"file content does not match {mime.split(';', 1)[0].strip()}"
        )

    # The file name is user text: only DEBUG logs it, through log_safe.
    logger.debug("File upload: %s, %d bytes", log_safe(mime), len(data))
    logger.debug("File upload name: %s", log_safe(filename))
    started = time.monotonic()

    try:
        # Record the uploader as the owner, so the file cannot later be read by a
        # different user who knows the id.
        result = await service.upload_file(
            data, filename, mime, user_id=_user_id(identity), user=identity
        )
    except MissingTenantError:
        # Tenant columns are declared but the identity carries no value: the file could not
        # be scoped to a tenant, so it is refused rather than stored unscoped.
        raise HTTPException(
            status_code=403, detail="The authenticated user has no tenant value for files"
        )
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=client_error_detail(exc))

    logger.debug(
        "File stored: id=%s duration_ms=%d",
        result.get("file_id"),
        (time.monotonic() - started) * 1000,
    )
    await audit_event(
        "change",
        "success",
        action="files:upload",
        resource=f"file/{result.get('file_id')}",
        identity=identity,
    )
    return success_response(FileUploadResponse(**result), request)


# ------------------------------------------------------------------
# GET /v1/files  — the files in the caller's reach, paged (declared before /{file_id})
# ------------------------------------------------------------------
@router.get(
    "/v1/files",
    summary="List the caller's files",
    response_model=FileListResponse,
    description=(
        "Lists the files the authenticated user uploaded (files without a recorded owner are "
        "not listed), newest first. Reach `tenant` adds the files of every user in the same "
        "tenant, reach `all` every file. With authentication off there is no user, so, like the "
        "download route, every file is listed. Returns 501 when the configured media store cannot "
        "enumerate its files."
    ),
)
async def list_files(
    request: Request,
    limit: int = Query(50, ge=1, le=MAX_FILE_LIST_LIMIT),
    offset: int = Query(0, ge=0),
    service: MediaService = InjectFastAPI(MediaService),
    identity: Identity | None = Depends(RequirePermission("files", "read")),
):
    try:
        items, has_more = await service.list_files(_user_id(identity), offset, limit, user=identity)
    except NotImplementedError:
        raise HTTPException(status_code=501, detail="The configured media store cannot list files")
    logger.debug(
        "List files: count=%d offset=%d limit=%d has_more=%s", len(items), offset, limit, has_more
    )
    payload = FileListResponse(
        files=[FileListItem(**item) for item in items],
        has_more=has_more,
        offset=offset,
        limit=limit,
    )
    return success_response(payload, request)


# ------------------------------------------------------------------
# 4.2  GET /v1/files/{file_id}  — raw binary download
# ------------------------------------------------------------------
@router.get(
    "/v1/files/{file_id}",
    summary="Retrieve file binary",
    description="Returns the raw binary with the correct Content-Type.",
)
async def get_file(
    file_id: str,
    service: MediaService = InjectFastAPI(MediaService),
    identity: Identity | None = Depends(RequirePermission("files", "read")),
):
    try:
        # Authentication alone is not enough: without this, ANY authenticated user
        # who knew a file_id could download another user's file.
        await service.ensure_can_access(file_id, _user_id(identity), identity, follow_reach=True)
        local = await service.local_file(file_id)
        if local is not None:  # stream from disk instead of loading the whole file
            path, mime_type = local
            return _file_download_response(file_id, path, mime_type)
        data, mime_type = await service.get_file(file_id)
    except (KeyError, PermissionError) as exc:
        # 404, not 403: do not confirm that someone else's file_id exists.
        logger.debug("Download refused: file=%s reason=%s", log_safe(file_id), type(exc).__name__)
        raise HTTPException(status_code=404, detail="File not found")

    logger.debug("File download: id=%s bytes=%d", log_safe(file_id), len(data))
    return _download_response(file_id, data, mime_type)


# ------------------------------------------------------------------
# 4.2  GET /v1/files/{file_id}/info  — metadata only
# ------------------------------------------------------------------
@router.get(
    "/v1/files/{file_id}/info",
    summary="Retrieve file metadata",
    response_model=FileInfoResponse,
)
async def get_file_info(
    request: Request,
    file_id: str,
    service: MediaService = InjectFastAPI(MediaService),
    identity: Identity | None = Depends(RequirePermission("files", "read")),
):
    try:
        await service.ensure_can_access(file_id, _user_id(identity), identity, follow_reach=True)
        info = await service.get_file_info(file_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="File not found")
    except PermissionError:
        raise HTTPException(status_code=404, detail="File not found")

    return success_response(FileInfoResponse(**info), request)


@router.get(
    "/v1/files/{file_id}/url",
    summary="Retrieve direct access URL",
    response_model=FileAccessUrlResponse,
)
async def get_file_access_url(
    request: Request,
    file_id: str,
    service: MediaService = InjectFastAPI(MediaService),
    identity: Identity | None = Depends(RequirePermission("files", "read")),
):
    try:
        # Especially important here: this hands out a *signed direct URL*, which
        # bypasses the API entirely. Handing one to a non-owner would leak the file
        # even after this check was added elsewhere.
        await service.ensure_can_access(file_id, _user_id(identity), identity, follow_reach=True)
        info = await service.get_file_info(file_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="File not found")
    except PermissionError:
        raise HTTPException(status_code=404, detail="File not found")

    payload = FileAccessUrlResponse(
        file_id=file_id,
        url=info["direct_url"] or f"/v1/files/{file_id}",
        expires_at=info.get("direct_url_expires_at"),
        mime_type=info["mime_type"],
    )
    return success_response(payload, request)


# ------------------------------------------------------------------
# DELETE /v1/files/{file_id}  — manual cleanup, follows the caller's reach
# ------------------------------------------------------------------
@router.delete(
    "/v1/files/{file_id}",
    summary="Delete a file",
    description=(
        "Deletes the stored file and its metadata. The uploader may delete it, and so may a "
        "caller whose reach (`tenant` or `all`) covers it; a file that is missing or outside "
        "the caller's reach gives 404."
    ),
    response_model=FileDeleteResponse,
)
async def delete_file(
    request: Request,
    file_id: str,
    service: MediaService = InjectFastAPI(MediaService),
    identity: Identity | None = Depends(RequirePermission("files", "delete")),
):
    try:
        await service.ensure_can_access(file_id, _user_id(identity), identity, follow_reach=True)
        deleted = await service.delete_file(file_id)
    except (KeyError, PermissionError, ValueError) as exc:
        # 404, not 403: do not confirm that someone else's file_id exists.
        logger.debug("Delete refused: file=%s reason=%s", log_safe(file_id), type(exc).__name__)
        raise HTTPException(status_code=404, detail="File not found")
    if not deleted:
        raise HTTPException(status_code=404, detail="File not found")
    logger.debug("File deleted: id=%s", log_safe(file_id))

    await audit_event(
        "change", "success", action="files:delete", resource=f"file/{file_id}", identity=identity
    )
    return success_response(FileDeleteResponse(file_id=file_id, deleted=True), request)


# ------------------------------------------------------------------
# 4.4  GET /v1/config/multimodal  — read current multimodal config
# ------------------------------------------------------------------
@router.get(
    "/v1/config/multimodal",
    summary="Get multimodal configuration",
    response_model=MultimodalConfigResponse,
)
async def get_multimodal_config(
    request: Request,
    identity: Identity | None = Depends(RequirePermission("config", "read")),
):
    settings = get_media_settings()
    return success_response(
        MultimodalConfigResponse(
            media_storage_type=settings.MEDIA_STORAGE_TYPE.value,
            media_max_size_mb=settings.MEDIA_MAX_SIZE_MB,
            document_handling=settings.DOCUMENT_HANDLING,
        ),
        request,
    )
