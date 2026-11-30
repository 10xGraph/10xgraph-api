"""Log levels: startup summary at INFO, refusals and job lines at DEBUG."""

# ruff: noqa: S101, SLF001, S105

import json
import logging

import pytest
from fastapi import HTTPException
from injectq import InjectQ
from taskiq import TaskiqMessage, TaskiqResult
from tenxgraph.core.authz import Identity, Reach

from tenxgraph_api.jobs.monitoring import MonitoringMiddleware
from tenxgraph_api.src.app import main as app_main
from tenxgraph_api.src.app.core.auth import permissions
from tenxgraph_api.src.app.core.config.graph_config import GraphConfig


SECRET = "s3cr3t-value-123"


def test_startup_summary_is_one_info_line_without_secrets(tmp_path, monkeypatch, caplog):
    path = tmp_path / "10xgraph.json"
    path.write_text(
        json.dumps(
            {
                "agent": "graph.react:app",
                "auth": {
                    "method": "jwt",
                    "roles": {"viewer": {"permissions": ["graph:read"], "reach": "own"}},
                    "default_role": "viewer",
                },
                "cache_store": {
                    "type": "redis",
                    "url": f"redis://user:{SECRET}@localhost:6379/0",
                    "rate_limit": {"requests": 50, "window": 30, "by": "ip"},
                },
            }
        )
    )
    monkeypatch.setattr(app_main, "graph_config", GraphConfig(str(path)))
    monkeypatch.setattr(app_main, "container", InjectQ())

    with caplog.at_level(logging.DEBUG, logger="tenxgraph_api"):
        app_main._log_startup_summary(None)

    records = [r for r in caplog.records if r.getMessage().startswith("Started:")]
    assert len(records) == 1
    record = records[0]
    assert record.levelno == logging.INFO
    text = record.getMessage()
    assert "auth=jwt" in text
    assert "roles=1" in text
    assert "default_role=viewer" in text
    assert "cache_store=redis" in text
    assert "rate_limit=50/30s by ip" in text
    assert SECRET not in text
    assert "redis://" not in text


class _Refusing:
    async def authorize(self, identity, permission, resource_id):
        return False


@pytest.mark.asyncio
async def test_rbac_refusal_warns_while_the_audit_log_is_off(caplog):
    """With the audit log off, the log is the only record of a refusal: it stays WARNING."""
    identity = Identity(user_id="u1", permissions=frozenset({"graph:read"}), reach=Reach.OWN)

    with caplog.at_level(logging.DEBUG, logger="10xgraph-api"), pytest.raises(HTTPException):
        await permissions._authorize(_Refusing(), identity, "graph:invoke", None, None)

    refused = [r for r in caplog.records if "lacks permission" in r.getMessage()]
    assert len(refused) == 1
    assert refused[0].levelno == logging.WARNING


def test_job_start_and_end_are_debug(caplog):
    middleware = MonitoringMiddleware()
    message = TaskiqMessage(
        task_id="t1", task_name="demo", labels={}, labels_types=None, args=[], kwargs={}
    )
    result = TaskiqResult(is_err=False, return_value=1, execution_time=0.5, log=None)

    with caplog.at_level(logging.DEBUG, logger="tenxgraph_api.jobs"):
        middleware.pre_execute(message)
        middleware.post_execute(message, result)

    lines = [r for r in caplog.records if r.name == "tenxgraph_api.jobs"]
    assert any("started" in r.getMessage() for r in lines)
    assert any("finished in" in r.getMessage() for r in lines)
    assert all(r.levelno == logging.DEBUG for r in lines)
