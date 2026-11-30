import logging
from typing import TYPE_CHECKING, Any, cast

from fastapi import Depends

from tenxgraph_api.src.app.core import Settings, get_settings, logger
from tenxgraph_api.src.app.core.config.setup_logs import log_user_id
from tenxgraph_api.src.app.core.utils.log_sanitizer import redact_text


if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint


# Sentry's default logging integration turns every ERROR log into an event. Handled client
# errors (4xx) are logged at WARNING, so only server faults reach this level. Warnings and
# above stay as breadcrumbs.
SENTRY_BREADCRUMB_LEVEL = logging.INFO
SENTRY_EVENT_LEVEL = logging.ERROR

# Only server faults are Sentry events. A 403 is authorization doing its job; reporting
# every one lets any client flood the project and bury real errors.
SENTRY_FAILED_STATUS_CODES = frozenset(range(500, 600))


# LOG_REDACT_SECRETS, read once by ``init_sentry``. The hooks must not call ``get_settings``:
# a log line written while the settings are built would build them a second time.
_redact_secrets = True


def _redact(value: Any) -> Any:
    # LOG_REDACT_SECRETS=false keeps secrets in Sentry too, as on stdout (local debugging).
    if isinstance(value, str) and _redact_secrets:
        return redact_text(value)
    return value


def _redact_keys(mapping: Any, *keys: str) -> None:
    if isinstance(mapping, dict):
        for key in keys:
            if key in mapping:
                mapping[key] = _redact(mapping[key])


def _scrub_context(context: Any) -> None:
    """Apply ``user_id_mode`` to the record's user id and redact the other attributes' text."""
    if isinstance(context, dict):
        _redact_keys(context, *(key for key in context if key != "user_id"))
        if context.get("user_id") is not None:
            context["user_id"] = log_user_id(context["user_id"])


def scrub_breadcrumb(crumb: dict[str, Any], hint: Any) -> dict[str, Any]:
    """``before_breadcrumb``: the stdout redaction, applied to the copy Sentry keeps.

    The logging integration reads the raw record (``record.message`` and every extra
    attribute), so the sanitizing formatter on the console handler does not cover it.
    """
    _redact_keys(crumb, "message")
    _scrub_context(crumb.get("data"))
    return crumb


def scrub_event(event: "Event", hint: "Hint") -> "Event":
    """``before_send``: redact log text and exception values, apply ``user_id_mode``."""
    data = cast(dict[str, Any], event)
    _redact_keys(data, "message")
    logentry = data.get("logentry")
    _redact_keys(logentry, "message", "formatted")
    if isinstance(logentry, dict):
        params = logentry.get("params")
        if isinstance(params, list | tuple):
            logentry["params"] = [_redact(param) for param in params]
        elif isinstance(params, dict):
            logentry["params"] = {key: _redact(value) for key, value in params.items()}
    for exception in (data.get("exception") or {}).get("values") or []:
        _redact_keys(exception, "value")
    _redact_keys(data.get("request"), "url", "query_string")
    _scrub_context(data.get("extra"))
    return event


def init_sentry(settings: Settings = Depends(get_settings)) -> None:
    """Initialize Sentry for error tracking and performance monitoring.

    The initialization is best-effort: if ``sentry_sdk`` isn't installed or any
    unexpected error occurs, the application continues to run and a warning is
    logged instead of failing hard.
    """
    global _redact_secrets  # noqa: PLW0603
    _redact_secrets = settings.LOG_REDACT_SECRETS
    environment = settings.MODE.upper() if settings.MODE else ""

    if not settings.SENTRY_DSN:
        logger.warning(
            "Sentry is not configured. Sentry DSN is not set or running in local environment."
        )
        return

    allowed_environments = ["PRODUCTION", "STAGING", "DEVELOPMENT"]
    if environment not in allowed_environments:
        logger.warning(
            f"Sentry is not configured for this environment: {environment}. "
            f"Allowed environments are: {allowed_environments}"
        )
        return

    logger.info(f"Sentry is configured for environment: {environment}")

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration

        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            integrations=[
                LoggingIntegration(level=SENTRY_BREADCRUMB_LEVEL, event_level=SENTRY_EVENT_LEVEL),
                FastApiIntegration(
                    transaction_style="endpoint",
                    failed_request_status_codes=SENTRY_FAILED_STATUS_CODES,
                ),
                StarletteIntegration(
                    transaction_style="endpoint",
                    failed_request_status_codes=SENTRY_FAILED_STATUS_CODES,
                ),
            ],
            traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
            profiles_sample_rate=settings.SENTRY_PROFILES_SAMPLE_RATE,
            # Request bodies hold prompts and user data, and local variables hold the same.
            max_request_body_size="never",
            include_local_variables=False,
            send_default_pii=False,
            before_breadcrumb=scrub_breadcrumb,
            before_send=scrub_event,
        )
        logger.debug("Sentry initialized")
    except ImportError:
        logger.warning("sentry_sdk not installed; install '10xgraph-api[sentry]' to enable Sentry")
    except Exception as exc:  # intentionally broad: init must not crash app
        logger.warning("Error initializing Sentry: %s", exc)
