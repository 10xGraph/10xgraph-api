"""User controls for PII in logs and Sentry: user_id_mode, LOG_REDACT_SECRETS, DEBUG names."""

# ruff: noqa: S101

import asyncio
import io
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tenxgraph.runtime.publisher.identity import hash_user_id, mask_user_id

from tenxgraph_api.src.app.core.config import sentry_config
from tenxgraph_api.src.app.core.config.observability import _setup_observability
from tenxgraph_api.src.app.core.config.settings import Settings
from tenxgraph_api.src.app.core.config.setup_logs import (
    JsonFormatter,
    RequestContextFilter,
    set_log_user_id_mode,
)
from tenxgraph_api.src.app.core.request_context import RequestContext, request_context_var
from tenxgraph_api.src.app.core.utils.log_sanitizer import SanitizingFormatter


USER = "alice@example.com"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.c2lnbmF0dXJlLXZhbHVl"
EXPECTED = {"raw": USER, "hash": hash_user_id(USER), "mask": mask_user_id(USER)}


@pytest.fixture(autouse=True)
def _raw_mode_after(monkeypatch):
    monkeypatch.delenv("TENXGRAPH_TRACE_USER_ID_KEY", raising=False)
    yield
    set_log_user_id_mode("raw")


# -- the mode is set once, from the observability block ----------------------


def test_setup_observability_sets_the_log_mode_and_unset_block_is_raw():
    cfg = SimpleNamespace(observability={"user_id_mode": "mask"})
    _setup_observability(None, cfg)
    assert sentry_config.log_user_id(USER) == EXPECTED["mask"]
    _setup_observability(None, SimpleNamespace(observability=None))
    assert sentry_config.log_user_id(USER) == USER
    _setup_observability(None, None)
    assert sentry_config.log_user_id(USER) == USER


def test_unknown_mode_refuses():
    with pytest.raises(ValueError, match="user_id_mode"):
        set_log_user_id_mode("omit")


# -- JSON log field ------------------------------------------------------------


def _json_line(redact_secrets: bool = True, message: str = "hello") -> dict:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SanitizingFormatter(JsonFormatter(), redact_secrets=redact_secrets))
    handler.addFilter(RequestContextFilter())
    log = logging.getLogger("test_pii_json")
    log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    token = request_context_var.set(
        RequestContext(request_id="r-1", transport="http", user_id=USER)
    )
    try:
        log.info(message)
    finally:
        request_context_var.reset(token)
    return json.loads(stream.getvalue())


@pytest.mark.parametrize("mode", ["raw", "hash", "mask"])
def test_json_log_user_id_follows_the_mode(mode):
    set_log_user_id_mode(mode)
    entry = _json_line()
    assert entry["user_id"] == EXPECTED[mode]
    assert entry["request_id"] == "r-1"


# -- permissions warnings ------------------------------------------------------


@pytest.mark.parametrize("mode", ["hash", "mask"])
def test_permission_denied_warning_follows_the_mode(mode):
    from fastapi import HTTPException
    from tenxgraph.core.authz import Identity

    from tenxgraph_api.src.app.core.auth import permissions

    set_log_user_id_mode(mode)
    auth = MagicMock()
    auth.authorize = AsyncMock(return_value=False)
    identity = Identity(user_id=USER)
    with (
        patch.object(permissions, "logger") as log,
        patch.object(permissions, "audit_enabled", return_value=False),
        patch.object(permissions, "_audit_access", AsyncMock()),
        pytest.raises(HTTPException),
    ):
        asyncio.run(permissions._authorize(auth, identity, "graph:invoke", None, None))
    args = log.warning.call_args.args
    assert args[1] == EXPECTED[mode]
    assert USER not in repr(args)


# -- LOG_REDACT_SECRETS: formatter ---------------------------------------------


def test_formatter_redacts_by_default_and_keeps_the_token_when_off():
    assert JWT not in json.dumps(_json_line(message=f"Bearer {JWT}"))
    assert JWT in _json_line(redact_secrets=False, message=f"Bearer {JWT}")["message"]


def test_formatter_off_still_escapes_newlines_in_args():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SanitizingFormatter(logging.Formatter("%(message)s"), False))
    log = logging.getLogger("test_pii_text")
    log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    log.info("value %s", f"{JWT}\nFORGED")
    out = stream.getvalue()
    assert JWT in out
    assert out.count("\n") == 1


# -- Sentry --------------------------------------------------------------------


def _sentry_event(monkeypatch, redact: bool = True) -> dict:
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.transport import Transport

    monkeypatch.setattr(sentry_config, "_redact_secrets", redact)
    sent = []

    class CaptureTransport(Transport):
        def capture_envelope(self, envelope):
            sent.append(envelope)

    log = logging.getLogger("test_pii_sentry")
    log.setLevel(logging.INFO)
    log.propagate = False
    context = {"user_id": USER, "request_id": "req-1"}
    with sentry_sdk.init(
        dsn="https://key@example.invalid/1",
        transport=CaptureTransport,
        default_integrations=False,
        integrations=[LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)],
        before_breadcrumb=sentry_config.scrub_breadcrumb,
        before_send=sentry_config.scrub_event,
        include_local_variables=False,
        include_source_context=False,
    ):
        sentry_sdk.get_isolation_scope().clear_breadcrumbs()  # crumbs of earlier tests
        log.info("crumb %s", f"Bearer {JWT}", extra=context)
        log.error("boom Bearer %s", JWT, extra=context)
        sentry_sdk.flush()
        sentry_sdk.get_isolation_scope().clear_breadcrumbs()  # keep them out of later tests
    (event,) = (item.payload.json for env in sent for item in env.items if item.type == "event")
    return event


@pytest.mark.parametrize("mode", ["raw", "hash", "mask"])
def test_sentry_user_id_follows_the_mode(monkeypatch, mode):
    set_log_user_id_mode(mode)
    event = _sentry_event(monkeypatch)
    assert event["extra"]["user_id"] == EXPECTED[mode]
    assert event["breadcrumbs"]["values"][0]["data"]["user_id"] == EXPECTED[mode]
    if mode != "raw":
        assert USER not in repr(event)


def test_sentry_redacts_by_default_and_keeps_the_token_when_off(monkeypatch):
    assert JWT not in repr(_sentry_event(monkeypatch, redact=True))
    event = _sentry_event(monkeypatch, redact=False)
    assert JWT in event["logentry"]["formatted"]
    assert JWT in event["breadcrumbs"]["values"][0]["message"]


# -- production warning ----------------------------------------------------------


def _settings(caplog, **overrides) -> str:
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        Settings(
            MODE=overrides.pop("MODE", "production"),
            ORIGINS="https://a.example",
            ALLOWED_HOST="a.example",
            _env_file=None,
            **overrides,
        )
    return " ".join(r.getMessage() for r in caplog.records)


def test_log_redact_secrets_off_warns_in_production_only(caplog):
    assert "LOG_REDACT_SECRETS=false" in _settings(caplog, LOG_REDACT_SECRETS=False)
    assert "LOG_REDACT_SECRETS" not in _settings(caplog)
    assert "LOG_REDACT_SECRETS" not in _settings(
        caplog, MODE="development", LOG_REDACT_SECRETS=False
    )


# -- thread name at DEBUG only ----------------------------------------------------


@pytest.mark.parametrize(("level", "shown"), [(logging.INFO, False), (logging.DEBUG, True)])
def test_thread_name_is_logged_at_debug_only(caplog, level, shown):
    from tenxgraph_api.src.app.routers.graph.services import naming

    service = naming.ThreadNamingMixin()
    service.thread_name_generator = MagicMock()
    service.thread_name_generator.generate_name = AsyncMock(return_value="My secret plan")
    service.checkpointer = MagicMock()
    service.checkpointer.aput_thread = AsyncMock(return_value=True)
    naming_logger = naming.logger
    with patch.object(naming_logger, "propagate", True), caplog.at_level(level, naming_logger.name):
        asyncio.run(service._save_thread_name({"thread_id": "7"}, 7, ["msg"]))
    text = caplog.text
    assert ("Thread 7 named" in text) is shown
    assert ("My secret plan" in text) is shown
