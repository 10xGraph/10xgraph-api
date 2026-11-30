import logging
import os
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings


LOGGER_NAME = os.getenv("LOGGER_NAME", "10xgraph-api")

logger = logging.getLogger(LOGGER_NAME)

# Accepted spellings of MODE (after strip and lowercase) mapped to the canonical value that
# the rest of the package compares against.
MODE_ALIASES = {
    "production": "production",
    "prod": "production",
    "development": "development",
    "dev": "development",
    "local": "development",
}


def normalize_mode_value(value: str | None) -> str:
    """Return the canonical MODE for ``value``; unset or blank means ``development``.

    Raises:
        ValueError: If the value is not one of the accepted spellings.
    """
    text = (value or "").strip().lower()
    if not text:
        return "development"
    try:
        return MODE_ALIASES[text]
    except KeyError:
        accepted = ", ".join(sorted(MODE_ALIASES))
        raise ValueError(
            f"Invalid MODE {value!r}. Accepted values (case-insensitive): {accepted}. "
            "Refusing to start: an unknown MODE would silently run with the development "
            "security posture."
        ) from None


def _csv_tokens(value: str) -> list[str]:
    """Split a comma-separated setting into stripped, non-empty tokens."""
    return [token.strip() for token in value.split(",") if token.strip()]


class JwtVerificationKey(BaseModel):
    """One JWT verification key, optionally named by the ``kid`` its tokens carry."""

    kid: str | None = None
    key: str = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _from_plain_string(cls, value):
        return {"key": value} if isinstance(value, str) else value


class Settings(BaseSettings):
    """
    This class defines the configuration settings for the application.

    Attributes:
        APP_NAME (str): The name of the application.
        APP_VERSION (str): The version of the application.
        MODE (str): The mode in which the application is running (e.g., development, production).
        LOG_LEVEL (int): The logging level for the application.
        SUMMARY (str): A brief summary of the application. Default is "Backend Base".

        ORIGINS (str): CORS allowed origins.
        ALLOWED_HOST (str): CORS allowed hosts.

        SENTRY_DSN (str): The DSN for Sentry error tracking.

    Config:
        extra (str): Configuration for handling extra fields. Default is "allow".
    """

    APP_NAME: str = "MyApp"
    APP_VERSION: str = "0.1.0"
    MODE: str = "development"
    # CRITICAL = 50
    # FATAL = CRITICAL
    # ERROR = 40
    # WARNING = 30
    # WARN = WARNING
    # INFO = 20
    # DEBUG = 10
    # NOTSET = 0
    LOG_LEVEL: str = "INFO"
    # "text" (one readable line) or "json" (one JSON object per line, for log pipelines).
    LOG_FORMAT: str = "text"
    # False keeps tokens, passwords, signed URLs and DSN passwords in the console logs and in
    # Sentry, for local debugging. Keep it true anywhere real credentials pass through.
    LOG_REDACT_SECRETS: bool = True
    # When true, MODE=production refuses to start on the settings it otherwise only warns
    # about: wildcard ALLOWED_HOST, wildcard ORIGINS, and enabled API docs. Unset means on in
    # production and off in development; STRICT_PRODUCTION_CHECKS=false opts out.
    STRICT_PRODUCTION_CHECKS: bool | None = None

    #################################
    ###### Request Limits ###########
    #################################
    MAX_REQUEST_SIZE: int = 10 * 1024 * 1024  # 10MB default
    # Deepest nesting of dicts and lists in client messages (metadata, raw, content blocks),
    # ``initial_state``, ``config``, ``resume`` and ``filters``. Deeper input is refused with 422
    # before the graph runs. Raise it only if your clients legitimately send deeper values.
    MAX_NESTING_DEPTH: int = Field(default=64, ge=1, le=900)

    #################################
    ###### Security Headers #########
    #################################
    SECURITY_HEADERS_ENABLED: bool = True
    HSTS_ENABLED: bool = True
    HSTS_MAX_AGE: int = 31536000  # 1 year in seconds
    HSTS_INCLUDE_SUBDOMAINS: bool = True
    HSTS_PRELOAD: bool = False
    FRAME_OPTIONS: str = "DENY"  # DENY, SAMEORIGIN, or ALLOW-FROM
    CONTENT_TYPE_OPTIONS: str = "nosniff"
    XSS_PROTECTION: str = "1; mode=block"
    REFERRER_POLICY: str = "strict-origin-when-cross-origin"
    PERMISSIONS_POLICY: str | None = None  # Uses default if None
    CSP_POLICY: str | None = None  # Uses default if None

    SUMMARY: str = "10xGraph Backend"

    #################################
    ###### CORS Config ##############
    #################################
    ORIGINS: str = "*"
    ALLOWED_HOST: str = "*"
    # Whether cross-origin requests may carry credentials (cookies / auth headers).
    #
    # Combined with ORIGINS="*" this is the dangerous case: Starlette reflects the
    # request's Origin back with Access-Control-Allow-Credentials: true, which
    # effectively makes EVERY origin a trusted, credentialed origin. In production
    # that combination is refused at startup (see setup_middleware); set explicit
    # ORIGINS, or set CORS_ALLOW_CREDENTIALS=false to serve a public,
    # non-credentialed API from any origin.
    CORS_ALLOW_CREDENTIALS: bool = True

    #################################
    ###### Paths ####################
    #################################
    ROOT_PATH: str = "/"
    DOCS_PATH: str = "/docs"
    REDOCS_PATH: str = "/redocs"

    #################################
    ###### REDIS Config ##########
    #################################
    # The API's cache store (run locks and caps, idempotency, rate limit, token revocation)
    # comes from `cache_store` in 10xgraph.json; a Redis one names its URL
    # there (`"url": "${REDIS_URL}"`). Limits for the Redis client of a RedisCacheStore
    # follow. Without them a Redis that stops answering (not refusing) would hang each
    # request that touches it. Seconds; 0 turns the
    # timeout off. REDIS_MAX_CONNECTIONS bounds each client's pool; a request waits up to
    # REDIS_POOL_TIMEOUT for a free connection. 0 means no bound.
    REDIS_SOCKET_TIMEOUT: float = Field(default=5.0, ge=0.0)
    REDIS_CONNECT_TIMEOUT: float = Field(default=5.0, ge=0.0)
    REDIS_MAX_CONNECTIONS: int = Field(default=50, ge=0)
    REDIS_POOL_TIMEOUT: float = Field(default=5.0, ge=0.0)
    REDIS_HEALTH_CHECK_INTERVAL: float = Field(default=30.0, ge=0.0)
    # Put in front of every key a RedisCacheStore writes (run locks and caps, idempotency,
    # rate limit, token revocation), so two deployments that share one Redis
    # cannot read each other's entries. Empty means no prefix. Give the core checkpointer the
    # same value through its ``redis_key_prefix`` option so its cache keys are separated too.
    REDIS_KEY_PREFIX: str = ""

    #################################
    ###### Startup checks ###########
    #################################
    # At startup, before serving, call aping() on the checkpointer, the store and the cache
    # store, and refuse to start when one stays unreachable. The cache store counts only when
    # a fail-closed feature uses it (token_revocation, or rate_limit with fail_open false);
    # otherwise an unreachable one is one warning. Applies in development and production, so
    # a wrong connection string fails the boot (and the deploy) instead of the first request.
    # False skips it.
    STARTUP_CHECKS: bool = True
    # How long, in seconds, startup keeps retrying a failing backend (with a short backoff)
    # before it gives up, so services started together (docker compose) can come up in any
    # order. Each attempt is bounded by the readiness probe's own per-check timeout.
    STARTUP_CHECK_TIMEOUT_SECONDS: float = Field(default=30.0, ge=0.0)

    #################################
    ###### Shutdown #################
    #################################
    # Passed to ``graph.aclose()`` when the app stops (after uvicorn has finished or cut open
    # responses). GRACE: seconds runs still going get to finish on their own. STOP: seconds
    # after the stop flag, while each run saves its thread INTERRUPTED. TIMEOUT: seconds for the
    # hard cancel and the background-task drain. Their sum must stay under the margin between
    # uvicorn's graceful shutdown and gunicorn's --graceful-timeout (60 s in the generated
    # image), or the worker is killed mid-close.
    SHUTDOWN_GRACE_SECONDS: float = Field(default=10.0, ge=0.0)
    SHUTDOWN_STOP_SECONDS: float = Field(default=10.0, ge=0.0)
    SHUTDOWN_TIMEOUT_SECONDS: float = Field(default=30.0, ge=0.0)

    #################################
    ###### sentry Config ############
    #################################
    SENTRY_DSN: str | None = None
    # Share of requests traced / profiled. 1.0 sends every request, which is costly and
    # rarely wanted in production.
    SENTRY_TRACES_SAMPLE_RATE: float = Field(default=0.1, ge=0.0, le=1.0)
    SENTRY_PROFILES_SAMPLE_RATE: float = Field(default=0.0, ge=0.0, le=1.0)

    #################################
    ###### Auth ############
    #################################
    SNOWFLAKE_EPOCH: int = 1609459200000
    SNOWFLAKE_NODE_ID: int = 1
    SNOWFLAKE_WORKER_ID: int = 2
    SNOWFLAKE_TIME_BITS: int = 39
    SNOWFLAKE_NODE_BITS: int = 5
    SNOWFLAKE_WORKER_BITS: int = 8

    #################################
    ###### JWT Config ###############
    #################################
    JWT_SECRET_KEY: str | None = None
    JWT_ALGORITHM: str = "HS256"
    # When set, tokens must carry a matching ``iss`` / ``aud`` claim, so a token minted for
    # another service that shares the signing key is not accepted here.
    JWT_ISSUER: str | None = None
    JWT_AUDIENCE: str | None = None
    # Extra verification keys for key rotation (JSON in the environment), e.g.
    # ``[{"kid": "2026-10", "key": "..."}, {"key": "old-secret-without-kid"}]``. They are tried
    # beside ``JWT_SECRET_KEY``, which keeps working unchanged. A token whose header names a
    # ``kid`` is checked against the keys with that ``kid`` (then the keys without one); a token
    # without ``kid`` is tried against every key. Off by default.
    JWT_SECRET_KEYS: list[JwtVerificationKey] | None = None
    # When set, a token older than this many seconds (by its ``iat`` claim) is refused, and a
    # token without ``iat`` is refused too. Off by default.
    JWT_MAX_TOKEN_AGE_SECONDS: int | None = Field(default=None, gt=0)

    #################################
    ###### Idempotency ##############
    #################################
    # How long a finished run is remembered under its ``Idempotency-Key``. The header is opt-in:
    # a request without it behaves as before.
    IDEMPOTENCY_TTL_SECONDS: int = Field(default=86400, gt=0)

    #################################
    ###### OTEL Config ##############
    #################################
    OTEL_ENABLED: bool = False
    OTEL_SERVICE_NAME: str = "10xgraph-api"
    OTEL_EXPORTER_OTLP_ENDPOINT: str | None = None
    OTEL_LEVEL: str = "full"  # spans | standard | full

    @field_validator("LOG_FORMAT", mode="before")
    @classmethod
    def check_log_format(cls, v: str | None) -> str:
        """LOG_FORMAT is ``text`` or ``json``; reject anything else."""
        value = str(v or "text").strip().lower()
        if value not in ("text", "json"):
            raise ValueError(f"LOG_FORMAT must be 'text' or 'json', got {v!r}")
        return value

    @field_validator("MODE", mode="before")
    @classmethod
    def normalize_mode(cls, v: str | None) -> str:
        """Normalize MODE to ``production`` or ``development``; reject anything else."""
        return normalize_mode_value(v)

    @field_validator("ORIGINS")
    @classmethod
    def warn_cors_wildcard(cls, v: str) -> str:
        """Warn if CORS is set to wildcard in production."""
        try:
            mode = normalize_mode_value(os.environ.get("MODE"))
        except ValueError:
            # The MODE field itself reports the invalid value.
            return v
        if v == "*" and mode == "production":
            logger.warning(
                "⚠️  SECURITY WARNING: CORS ORIGINS='*' in production.\n"
                "   This allows any website to make requests to your API.\n"
                "   Set ORIGINS to specific domains (e.g., https://yourdomain.com)"
            )
        return v

    @model_validator(mode="after")
    def check_production_security(self):
        """Check for insecure configurations in production mode."""
        if self.STRICT_PRODUCTION_CHECKS is None:
            self.STRICT_PRODUCTION_CHECKS = self.MODE == "production"
        # IS_DEBUG used to switch debug on or off; debug now follows MODE. Never fail on it.
        if any(key.upper() == "IS_DEBUG" for key in (*os.environ, *(self.model_extra or {}))):
            logger.warning(
                "IS_DEBUG is no longer read; debug follows MODE "
                "(on in development, off in production)."
            )
        if self.MODE == "production":
            # Docs (and the OpenAPI schema behind them) are off in production unless a path
            # was set explicitly.
            for field in ("DOCS_PATH", "REDOCS_PATH"):
                if field not in self.model_fields_set:
                    setattr(self, field, "")

            warnings = []

            if self.DOCS_PATH or self.REDOCS_PATH:
                warnings.append(
                    "⚠️  API documentation endpoints are enabled in production. "
                    "Consider disabling DOCS_PATH and REDOCS_PATH."
                )

            if "*" in _csv_tokens(self.ALLOWED_HOST):
                warnings.append(
                    "⚠️  ALLOWED_HOST='*' in production. "
                    "Set to specific hostnames for better security."
                )

            if self.STRICT_PRODUCTION_CHECKS and "*" in _csv_tokens(self.ORIGINS):
                warnings.append("⚠️  ORIGINS='*' in production. Set the exact allowed origins.")

            if warnings and self.STRICT_PRODUCTION_CHECKS:
                raise ValueError(
                    "\n".join(
                        [
                            "Refusing to start: MODE=production with insecure settings "
                            "(STRICT_PRODUCTION_CHECKS is on by default in production):",
                            *warnings,
                            "Fix these settings, or set STRICT_PRODUCTION_CHECKS=false to "
                            "start anyway with only warnings.",
                        ]
                    )
                )
            if warnings:
                logger.warning("\n".join(["\n🔒 PRODUCTION SECURITY WARNINGS:", *warnings]))

            # Not a security hole, but it leaks request content into the logs.
            if (self.LOG_LEVEL or "").upper() in ("DEBUG", "NOTSET"):
                logger.warning(
                    "LOG_LEVEL=%s in production writes request and run details to the logs. "
                    "Use INFO or WARNING.",
                    self.LOG_LEVEL,
                )
            if not self.LOG_REDACT_SECRETS:
                logger.warning(
                    "LOG_REDACT_SECRETS=false in production writes tokens and passwords to the "
                    "logs and Sentry. Set it to true."
                )

        return self

    model_config = ConfigDict(extra="allow")


@lru_cache
def get_settings() -> Settings:
    """
    Retrieve and return the application settings.
    If not in production, load settings from a specific environment file.
    Returns:
        Settings: An instance of the Settings class containing
        application configurations.
    """
    logger.debug("Loading settings from environment variables and .env if present")
    return Settings()  # type: ignore


def is_production() -> bool:
    """True when ``MODE`` is production: client-facing errors hide internal details."""
    return get_settings().MODE == "production"
