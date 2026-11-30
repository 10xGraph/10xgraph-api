"""Tests for Sentry configuration initialization."""

import logging
from unittest.mock import Mock, patch

from tenxgraph_api.src.app.core.config.sentry_config import (
    init_sentry,
    scrub_breadcrumb,
    scrub_event,
)


class TestInitSentry:
    """Tests for init_sentry function."""

    def test_init_sentry_no_dsn(self):
        """Test Sentry init when DSN is not configured."""
        mock_settings = Mock()
        mock_settings.SENTRY_DSN = None
        mock_settings.MODE = "DEVELOPMENT"

        with patch("tenxgraph_api.src.app.core.config.sentry_config.logger") as mock_logger:
            init_sentry(mock_settings)
            mock_logger.warning.assert_called_once()

    def test_init_sentry_empty_dsn(self):
        """Test Sentry init when DSN is empty string."""
        mock_settings = Mock()
        mock_settings.SENTRY_DSN = ""
        mock_settings.MODE = "DEVELOPMENT"

        with patch("tenxgraph_api.src.app.core.config.sentry_config.logger") as mock_logger:
            init_sentry(mock_settings)
            mock_logger.warning.assert_called_once()

    def test_init_sentry_invalid_environment(self):
        """Test Sentry init with invalid environment."""
        mock_settings = Mock()
        mock_settings.SENTRY_DSN = "https://example@sentry.io/12345"
        mock_settings.MODE = "INVALID"

        with patch("tenxgraph_api.src.app.core.config.sentry_config.logger") as mock_logger:
            init_sentry(mock_settings)
            # Should warn about invalid environment
            mock_logger.warning.assert_called()

    def test_init_sentry_import_error(self):
        """Test Sentry init handles ImportError gracefully."""
        mock_settings = Mock()
        mock_settings.SENTRY_DSN = "https://example@sentry.io/12345"
        mock_settings.MODE = "production"

        with patch("tenxgraph_api.src.app.core.config.sentry_config.logger") as mock_logger:
            with patch("builtins.__import__", side_effect=ImportError("sentry_sdk not found")):
                init_sentry(mock_settings)
                # Should log warning about missing sentry_sdk
                mock_logger.warning.assert_called()

    def test_init_sentry_none_mode(self):
        """Test Sentry init when MODE is None."""
        mock_settings = Mock()
        mock_settings.SENTRY_DSN = "https://example@sentry.io/12345"
        mock_settings.MODE = None

        with patch("tenxgraph_api.src.app.core.config.sentry_config.logger") as mock_logger:
            init_sentry(mock_settings)
            # Should warn about invalid environment
            mock_logger.warning.assert_called()


def test_only_server_errors_are_reported_and_sampling_is_configurable():
    """L9: a 403 is not a Sentry event, and tracing is not forced to 100%."""
    from types import ModuleType

    from tenxgraph_api.src.app.core.config.settings import Settings

    captured = {}
    sdk = ModuleType("sentry_sdk")
    sdk.init = lambda **kwargs: captured.update(kwargs)
    modules = {"sentry_sdk": sdk}
    for name, cls in (("fastapi", "FastApiIntegration"), ("starlette", "StarletteIntegration")):
        module = ModuleType(f"sentry_sdk.integrations.{name}")
        setattr(module, cls, lambda **kwargs: kwargs)
        modules[f"sentry_sdk.integrations.{name}"] = module
    logging_module = ModuleType("sentry_sdk.integrations.logging")
    logging_module.LoggingIntegration = lambda **kwargs: {"logging": kwargs}
    modules["sentry_sdk.integrations.logging"] = logging_module
    modules["sentry_sdk.integrations"] = ModuleType("sentry_sdk.integrations")

    settings = Settings(
        SENTRY_DSN="https://example@sentry.io/1",
        MODE="production",
        ALLOWED_HOST="api.example.com",
        ORIGINS="https://app.example.com",
        SENTRY_TRACES_SAMPLE_RATE=0.25,
        _env_file=None,
    )
    with patch.dict("sys.modules", modules):
        init_sentry(settings)

    web = [i for i in captured["integrations"] if "failed_request_status_codes" in i]
    logging_kwargs = next(i["logging"] for i in captured["integrations"] if "logging" in i)
    assert logging_kwargs == {"level": logging.INFO, "event_level": logging.ERROR}
    assert captured["max_request_body_size"] == "never"
    assert captured["include_local_variables"] is False
    assert captured["send_default_pii"] is False
    assert captured["before_breadcrumb"] is scrub_breadcrumb
    assert captured["before_send"] is scrub_event
    for integration in web:
        codes = integration["failed_request_status_codes"]
        assert 403 not in codes
        assert {500, 502, 599} <= codes
    assert captured["traces_sample_rate"] == 0.25
    assert captured["profiles_sample_rate"] == 0.0


JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.c2lnbmF0dXJlLXZhbHVl"


def test_sentry_copy_of_logs_is_redacted_and_keeps_the_raw_user_id_by_default():
    """M1: breadcrumbs and events go through the redaction; user_id_mode raw keeps the id."""
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.transport import Transport

    sent = []

    class CaptureTransport(Transport):
        def capture_envelope(self, envelope):
            sent.append(envelope)

    # Outside the app loggers: their RequestContextFilter would reset the extras below.
    log = logging.getLogger("sentry_scrub_test")
    log.setLevel(logging.INFO)
    log.propagate = False
    context = {"user_id": "alice@example.com", "request_id": "req-1", "transport": "http"}
    with sentry_sdk.init(
        dsn="https://key@example.invalid/1",
        transport=CaptureTransport,
        default_integrations=False,
        integrations=[LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)],
        before_breadcrumb=scrub_breadcrumb,
        before_send=scrub_event,
        include_local_variables=False,  # as init_sentry sets it
        include_source_context=False,  # this file's source lines quote the secrets
    ):
        sentry_sdk.get_isolation_scope().clear_breadcrumbs()  # crumbs of earlier tests
        log.info("Thread name: %s", f"token {JWT}", extra=context)
        try:
            raise RuntimeError("connect redis://:S3cretPw@redis:6379/0 failed")
        except RuntimeError:
            log.exception(f"boom Bearer {JWT} password=hunter2hunter2", extra=context)
        sentry_sdk.flush()

    events = [item.payload.json for env in sent for item in env.items if item.type == "event"]
    assert len(events) == 1
    event = events[0]
    text = repr(event)
    for secret in (JWT, "hunter2hunter2", "S3cretPw"):
        assert secret not in text
    assert event["extra"]["user_id"] == "alice@example.com"
    assert event["extra"]["request_id"] == "req-1"
    assert event["extra"]["transport"] == "http"
    assert "password=***REDACTED***" in event["logentry"]["formatted"]
    assert "REDACTED" in event["exception"]["values"][0]["value"]
    crumb = event["breadcrumbs"]["values"][0]
    assert crumb["message"] == "Thread name: token ***JWT_TOKEN***"
    assert crumb["data"]["user_id"] == "alice@example.com"
    assert crumb["data"]["request_id"] == "req-1"
