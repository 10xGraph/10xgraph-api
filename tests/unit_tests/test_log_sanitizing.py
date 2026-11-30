"""Logs must not carry tokens or raw request bodies (M7)."""

# ruff: noqa: S101

import io
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from tenxgraph_api.src.app.core.config import setup_logs
from tenxgraph_api.src.app.core.exceptions.handle_errors import init_errors_handler
from tenxgraph_api.src.app.core.utils.log_sanitizer import SanitizingFormatter, redact_text


JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.c2lnbmF0dXJlLXZhbHVl"


def test_tokens_inside_a_message_are_redacted():
    text = redact_text(f"auth header was Bearer {JWT} and raw {JWT}")
    assert JWT not in text
    assert "Bearer ***REDACTED***" in text


def test_formatter_redacts_f_string_messages():
    formatter = SanitizingFormatter(logging.Formatter("%(message)s"))
    record = logging.LogRecord("x", logging.INFO, __file__, 1, f"token {JWT}", None, None)
    assert JWT not in formatter.format(record)


def test_app_loggers_go_through_the_sanitizing_handler():
    setup_logs.init_logger(logging.INFO)
    setup_logs.init_logger(logging.INFO)  # idempotent: one handler, not two
    for name in ("10xgraph-api", "tenxgraph_api", "tenxgraph_api"):
        logger = logging.getLogger(name)
        sanitizing = [h for h in logger.handlers if isinstance(h.formatter, SanitizingFormatter)]
        assert len(sanitizing) == 1
        assert logger.propagate is False


class _Body(BaseModel):
    items: list[int]


@pytest.fixture
def captured():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("10xgraph-api")
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)  # a refused request is a DEBUG line
    yield stream
    logger.setLevel(previous)
    logger.removeHandler(handler)


def test_validation_errors_do_not_log_the_body(captured):
    app = FastAPI()
    init_errors_handler(app)

    @app.middleware("http")
    async def _request_id(request, call_next):
        request.state.request_id = "r1"
        request.state.timestamp = "t"
        return await call_next(request)

    @app.post("/x")
    async def _x(body: _Body):
        return {}

    response = TestClient(app).post("/x", json={"items": ["secret-value-123"]})
    assert response.status_code == 422
    logged = captured.getvalue()
    assert "body.items.0" in logged
    assert "secret-value-123" not in logged


# M4: the API redaction also covers core mask_secrets' formats and DSN passwords.
LEAKS = [
    (
        "https://b.s3.amazonaws.com/k?X-Amz-Credential=AK&X-Amz-Signature=abcdef0123456789",
        "abcdef0123456789",
    ),
    ("https://storage.googleapis.com/b/o?X-Goog-Signature=goog0123456789", "goog0123456789"),
    ("https://acct.blob.core.windows.net/c/b?sv=2020-08-04&sig=azSig0123%3D", "azSig0123"),
    ("connect failed password=hunter2hunter2", "hunter2hunter2"),
    ('payload {"api_key": "abcd1234efgh"}', "abcd1234efgh"),
    ("postgresql://app:S3cretPw@db/app", "S3cretPw"),
    ("redis://:S3cretPw@redis:6379/0", "S3cretPw"),
]


@pytest.mark.parametrize(("text", "secret"), LEAKS)
def test_formatter_redacts_signed_urls_passwords_and_dsns(text, secret):
    formatter = SanitizingFormatter(logging.Formatter("%(message)s"))
    as_arg = logging.LogRecord("x", logging.INFO, __file__, 1, "failed: %s", (text,), None)
    as_text = logging.LogRecord("x", logging.INFO, __file__, 1, f"failed: {text}", None, None)
    for record in (as_arg, as_text):
        line = formatter.format(record)
        assert secret not in line
        assert "REDACTED" in line


def test_dsn_keeps_user_and_host():
    assert (
        redact_text("postgresql://app:S3cretPw@db/app") == "postgresql://app:***REDACTED***@db/app"
    )
    assert redact_text("http://host:8080/path@x") == "http://host:8080/path@x"


def test_formatter_redacts_traceback_text():
    formatter = SanitizingFormatter(logging.Formatter("%(message)s"))
    try:
        raise RuntimeError(f"connect redis://:S3cretPw@redis:6379/0 with Bearer {JWT}")
    except RuntimeError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "boom", None, sys.exc_info())
    line = formatter.format(record)
    assert "Traceback" in line
    assert "S3cretPw" not in line
    assert JWT not in line
